"""Artifact preflight is offline and must never trust archive paths or signatures."""
import base64
import importlib.util
import io
import json
import plistlib
import struct
import tarfile
import tempfile
import unittest
from pathlib import Path


SPEC = importlib.util.spec_from_file_location("update_artifacts", Path(__file__).resolve().parents[1] / "scripts/update_artifacts.py")
updates = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(updates)


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.archive = self.directory / "MakeProject.app.tar.gz"
        self.version = "0.5.0"
        self.target = "darwin-aarch64"
        self.root = updates.APP_NAME

    def build(self, *, identifier=updates.BUNDLE_ID, version="0.5.0", cpu=0x0100000C,
              worker=True, extra=(), executable_mode=0o755):
        plist = {"CFBundleIdentifier": identifier, "CFBundleShortVersionString": version,
                 "CFBundleExecutable": "makeproject"}
        header = struct.pack("<II", 0xFEEDFACF, cpu) + b"\0" * 24
        entries = [(f"{self.root}/Contents/Info.plist", plistlib.dumps(plist), 0o644),
                   (f"{self.root}/Contents/MacOS/makeproject", header, executable_mode)]
        if worker:
            entries.append((f"{self.root}/{updates.WORKER}", header, 0o755))
        with tarfile.open(self.archive, "w:gz") as archive:
            for name, data, mode in entries:
                member = tarfile.TarInfo(name)
                member.size = len(data)
                member.mode = mode
                archive.addfile(member, io.BytesIO(data))
            for member in extra:
                archive.addfile(member)

    def link(self, name, target, *, hard=False):
        member = tarfile.TarInfo(f"{self.root}/{name}")
        member.type = tarfile.LNKTYPE if hard else tarfile.SYMTYPE
        member.linkname = target
        return member

    def check(self, **kwargs):
        return updates.preflight(self.archive, self.version, self.target, **kwargs)

    def signature(self):
        # Intentionally fake: a valid envelope must still never imply a valid signature.
        value = base64.b64encode(b"untrusted comment: fixture\nfake\ntrusted comment: fixture\nfake\n").decode()
        path = self.directory / "MakeProject.app.tar.gz.sig"
        path.write_text(value + "\n")
        return path, value

    def test_valid_local_archive_is_not_claimed_signed_or_ready_for_publication(self):
        self.build()
        result = self.check()
        self.assertTrue(result["structural_checks_passed"], result)
        self.assertFalse(result["signature_cryptographically_verified"])
        self.assertFalse(result["apple_signature_and_notarization_verified"])
        self.assertFalse(result["signature_metadata_present"])
        self.assertGreater(len(result["requirements"]), 3)
        self.assertEqual(result["archive"]["architectures"][updates.WORKER], ["arm64"])

    def test_rejects_path_traversal_absolute_and_extra_bundle_members(self):
        for name in ("../escape", "/tmp/escape", f"{self.root}/Contents/../../escape", "MakeProject Lab.app/Contents/Info.plist"):
            with self.subTest(name=name):
                self.build(extra=[tarfile.TarInfo(name)])
                self.assertFalse(self.check()["structural_checks_passed"])

    def test_rejects_symlink_escape_and_hardlink_escape(self):
        for link in (self.link("Contents/escape", "../../outside"),
                     self.link("Contents/escape", "/tmp/outside"),
                     self.link("Contents/escape", "../outside", hard=True)):
            with self.subTest(target=link.linkname):
                self.build(extra=[link])
                self.assertFalse(self.check()["structural_checks_passed"])

    def test_rejects_entries_under_symlink_and_link_cycles(self):
        fixtures = [
            [self.link("Alias", "Contents"), tarfile.TarInfo(f"{self.root}/Alias/extra")],
            [self.link("One", "Two"), self.link("Two", "One")],
        ]
        for extra in fixtures:
            with self.subTest(extra=extra):
                self.build(extra=extra)
                self.assertFalse(self.check()["structural_checks_passed"])

    def test_parent_traversal_after_following_internal_alias_is_rejected(self):
        # Lexically this second target normalizes to App/escape, but following
        # Contents/Root first means the two parent traversals leave the app.
        self.build(extra=[self.link("Contents/Root", ".."),
                          self.link("Bad", "Contents/Root/../../escape")])
        result = self.check()
        self.assertFalse(result["structural_checks_passed"])
        self.assertIn("after resolving aliases", result["errors"][0])

    def test_internal_symlink_and_hardlink_are_allowed(self):
        self.build(extra=[self.link("Alias", "Contents"),
                          self.link("Contents/Metadata.plist", f"{self.root}/Contents/Info.plist", hard=True)])
        self.assertTrue(self.check()["structural_checks_passed"])

    def test_identity_version_worker_architecture_and_permissions_are_required(self):
        for options in ({"identifier": "com.makeproject.stable"}, {"version": "0.4.0"},
                        {"worker": False}, {"cpu": 0x01000007}, {"executable_mode": 0o644}):
            with self.subTest(options=options):
                self.build(**options)
                self.assertFalse(self.check()["structural_checks_passed"])

    def test_duplicate_and_special_archive_entries_are_rejected(self):
        device = tarfile.TarInfo(f"{self.root}/device")
        device.type = tarfile.CHRTYPE
        for member in (device, tarfile.TarInfo(f"{self.root}/Contents/Info.plist")):
            self.build(extra=[member])
            self.assertFalse(self.check()["structural_checks_passed"])

    def test_production_manifest_matches_signature_without_claiming_verification(self):
        self.build()
        signature, contents = self.signature()
        manifest = self.directory / "lab.json"
        manifest.write_text(json.dumps({"version": self.version, "platforms": {
            self.target: {"signature": contents, "url": "https://github.com/otanan/makeproject/releases/download/v0.5.0/MakeProject.app.tar.gz"}}}))
        result = self.check(signature=signature, manifest=manifest, endpoint="https://github.com/otanan/makeproject/releases/latest/download/latest.json")
        self.assertTrue(result["structural_checks_passed"], result)
        self.assertTrue(result["manifest_checked"])
        self.assertTrue(result["signature_metadata_present"])
        self.assertFalse(result["signature_cryptographically_verified"])

    def test_signature_paths_and_mismatched_manifest_are_rejected(self):
        self.build()
        signature, contents = self.signature()
        manifest = self.directory / "lab.json"
        manifest.write_text(json.dumps({"version": self.version, "platforms": {
            self.target: {"signature": "some-other-signature", "url": "https://github.com/otanan/makeproject/releases/download/v0.5.0/MakeProject.app.tar.gz"}}}))
        self.assertFalse(self.check(signature=signature, manifest=manifest)["structural_checks_passed"])
        for value in ("./archive.sig", "https://example.test/archive.sig", "", "garbage"):
            signature.write_text(value)
            self.assertFalse(self.check(signature=signature)["structural_checks_passed"])

    def test_unofficial_and_insecure_channels_and_legacy_asset_are_rejected(self):
        for value in ("https://api.github.com/repos/otanan/makeproject/releases/latest",
                      "https://github.com/otanan/makeproject/releases/latest/download/lab.json",
                      "https://example.test/lab/MakeProject.zip",
                      "https://example.test/stable/latest.json",
                      "http://example.test/lab/latest.json",
                      "https://user:secret@example.test/lab/latest.json"):
            with self.subTest(value=value):
                with self.assertRaises(updates.InvalidArtifact):
                    updates.update_url(value)
        updates.update_url("https://github.com/otanan/makeproject/releases/latest/download/latest.json")
        updates.update_url("https://github.com/otanan/makeproject/releases/download/v3.0.0/MakeProject.app.tar.gz", asset=True)

    def test_universal_header_and_truncated_executable(self):
        header = struct.pack(">II", 0xCAFEBABE, 2)
        header += struct.pack(">IIIII", 0x0100000C, 0, 0, 0, 0)
        header += struct.pack(">IIIII", 0x01000007, 0, 0, 0, 0)
        self.assertEqual(updates.macho_architectures(header), {"arm64", "x86_64"})
        with self.assertRaises(updates.InvalidArtifact):
            updates.macho_architectures(header[:9])

    def test_malformed_release_versions_are_rejected(self):
        self.build()
        for version in ("0.5.0-01", "0.5.0-", "0.5.0-alpha..1", "0.5.0+build..1", "v0.5.0"):
            self.assertFalse(updates.preflight(self.archive, version, self.target)["structural_checks_passed"])


if __name__ == "__main__":
    unittest.main()
