"""Offline signed fixtures using temporary keys; never launches an app or server.

Build scripts/update-verifier and install the locked Tauri CLI before running.
Missing prerequisites fail explicitly rather than silently skipping crypto tests.
"""
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import release_prepare as release
import update_artifacts as updates


class ReleasePreparationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cli = ROOT / "node_modules/@tauri-apps/cli/tauri.js"
        if not release.DEFAULT_VERIFIER.is_file() or not cls.cli.is_file() or not shutil.which("node"):
            raise RuntimeError("Build the offline verifier and install the locked Tauri CLI before these tests.")
        cls.keys = tempfile.TemporaryDirectory(prefix="makeproject-ephemeral-signing-test-")
        cls.addClassCleanup(cls.keys.cleanup)
        cls.environment = {key: value for key, value in os.environ.items()
                           if not key.startswith("TAURI_SIGNING_")}
        cls.environment["CI"] = "true"
        cls.private_key = Path(cls.keys.name) / "fixture.key"
        cls.other_key = Path(cls.keys.name) / "other.key"
        for key in (cls.private_key, cls.other_key):
            cls.run_signer("generate", "--ci", "--password", "", "--write-keys", str(key))

    @classmethod
    def run_signer(cls, *arguments):
        result = subprocess.run(["node", str(cls.cli), "signer", *arguments],
                                capture_output=True, text=True, check=False,
                                env=cls.environment, timeout=60)
        if result.returncode:
            # Do not echo signer output: key generation prints private material.
            raise RuntimeError("Tauri CLI fixture signing failed; signer output was withheld to protect temporary keys.")

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="makeproject-release-test-")
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.archive = self.directory / "MakeProject.app.tar.gz"
        self.signature = self.directory / (self.archive.name + ".sig")
        self.notes = self.directory / "notes.md"
        self.notes.write_text("## 0.6.0 — December 3, 2026\n\n- Test fixture release.\n")
        self.output = self.directory / "review"
        self.build()
        self.sign()

    def build(self, *, version="0.6.0", identifier=updates.BUNDLE_ID, cpu=0x0100000C, extra=()):
        info = {"CFBundleIdentifier": identifier, "CFBundleShortVersionString": version,
                "CFBundleExecutable": "makeproject"}
        macho = struct.pack("<II", 0xFEEDFACF, cpu) + b"\0" * 24
        members = [("Contents/Info.plist", plistlib.dumps(info), 0o644),
                   ("Contents/MacOS/makeproject", macho, 0o755),
                   (updates.WORKER, macho, 0o755)]
        with tarfile.open(self.archive, "w:gz") as archive:
            for name, data, mode in members:
                member = tarfile.TarInfo(f"{updates.APP_NAME}/{name}")
                member.size, member.mode = len(data), mode
                archive.addfile(member, io.BytesIO(data))
            for member in extra:
                archive.addfile(member)

    def sign(self, version="0.6.0"):
        if self.signature.exists():
            self.signature.unlink()
        options = ["--private-key-path", str(self.private_key), "--password", ""]
        if version is not None:
            options.extend(["--app-version", version])
        self.run_signer("sign", *options, str(self.archive))

    def prepare(self, **overrides):
        arguments = {
            "archive": self.archive, "signature": self.signature,
            "public_key": self.private_key.with_suffix(".key.pub"),
            "version": "0.6.0", "target": "darwin-aarch64",
            "asset_url": "https://github.com/otanan/makeproject/releases/download/v0.6.0/MakeProject.app.tar.gz",
            "endpoint": "https://github.com/otanan/makeproject/releases/latest/download/latest.json", "notes": self.notes,
            "pub_date": "2026-12-03T10:00:00-08:00", "output": self.output,
        }
        arguments.update(overrides)
        return release.prepare(**arguments)

    def reject(self, message, **overrides):
        with self.assertRaisesRegex(updates.InvalidArtifact, message):
            self.prepare(**overrides)
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.directory.glob(".makeproject-release-*")), [])

    def test_valid_signed_archive_produces_review_package_with_honest_readiness(self):
        result = self.prepare()
        self.assertTrue(result["signature_cryptographically_verified"])
        self.assertTrue(result["signed_version_verified"])
        self.assertFalse(result["publication_ready"])
        self.assertFalse(result["apple_signature_and_notarization_verified"])
        self.assertFalse(result["endpoint_contacted"])
        manifest = json.loads((self.output / "latest.json").read_text())
        self.assertEqual(manifest["version"], "0.6.0")
        self.assertEqual(manifest["platforms"]["darwin-aarch64"]["signature"], self.signature.read_text().strip())
        self.assertEqual((self.output / self.archive.name).read_bytes(), self.archive.read_bytes())
        checksums = (self.output / "SHA256SUMS").read_text().splitlines()
        self.assertEqual(len(checksums), 6)
        for line in checksums:
            digest, name = line.split("  ", 1)
            self.assertEqual(hashlib.sha256((self.output / name).read_bytes()).hexdigest(), digest)
        self.assertNotIn("fixture.key", {path.name for path in self.output.iterdir()})

    def test_rejects_archive_tampering_even_when_tar_is_still_readable(self):
        with self.archive.open("ab") as stream:
            stream.write(b"changed after signing")
        self.reject("Cryptographic signature verification failed")

    def test_rejects_wrong_public_key(self):
        self.reject("Cryptographic signature verification failed",
                    public_key=self.other_key.with_suffix(".key.pub"))

    def test_rejects_trusted_comment_tampering_before_reading_version(self):
        decoded = base64.b64decode(self.signature.read_text()).decode()
        self.assertIn("version:0.6.0", decoded)
        self.signature.write_text(base64.b64encode(decoded.replace("version:0.6.0", "version:9.9.9").encode()).decode())
        self.reject("Cryptographic signature verification failed")

    def test_rejects_signature_for_another_version(self):
        self.sign("0.5.0")
        self.reject("Authenticated app version does not match")

    def test_rejects_legacy_signature_without_authenticated_version(self):
        self.sign(None)
        self.reject("exactly one app version")

    def test_signed_structure_still_requires_production_identity_version_architecture_and_safe_paths(self):
        link = tarfile.TarInfo("MakeProject.app/Contents/Alias")
        link.type, link.linkname = tarfile.SYMTYPE, "MacOS"
        for changes, error in [
            ({"identifier": "MakeProject"}, "Bundle identifier"),
            ({"version": "0.5.0"}, "Bundle version"),
            ({"cpu": 0x01000007}, "Architecture mismatch"),
            ({"extra": [tarfile.TarInfo("../escape")]}, "Unsafe archive member"),
            ({"extra": [link]}, "archive links are unsupported"),
        ]:
            with self.subTest(changes=changes):
                self.build(**changes)
                self.sign()
                self.reject(error)

    def test_rejects_existing_output_without_touching_it(self):
        self.output.mkdir()
        marker = self.output / "keep"
        marker.write_text("existing review")
        with self.assertRaisesRegex(updates.InvalidArtifact, "Output already exists"):
            self.prepare()
        self.assertEqual(marker.read_text(), "existing review")

    def test_channel_guards_reject_stable_feed_legacy_zip_and_unsafe_urls(self):
        for overrides in [
            {"endpoint": "https://api.github.com/repos/otanan/makeproject/releases/latest"},
            {"asset_url": "https://example.invalid/lab/MakeProject.zip"},
            {"endpoint": "http://example.invalid/lab/latest.json"},
            {"endpoint": "https://example.invalid/stable/latest.json"},
            {"endpoint": "https://user:password@example.invalid/lab/latest.json"},
            {"endpoint": "https://example.invalid/lab/latest.json?secret=no"},
            {"endpoint": "https://example.invalid/lab/latest.json#fragment"},
            {"endpoint": "https://example.invalid/lab/%0A.json"},
        ]:
            with self.subTest(overrides=overrides):
                self.reject(".", **overrides)

    def test_manifest_requires_matching_asset_name_dated_nonempty_notes(self):
        self.reject("immutable", asset_url="https://github.com/otanan/makeproject/releases/download/v0.6.0/other.app.tar.gz")
        for date in ("2026-12-03", "2026-12-03T10:00:00", "2026-99-03T10:00:00Z", "2026-12-03T10:00:00+00:99"):
            with self.subTest(date=date):
                self.reject("Publication date", pub_date=date)
        self.notes.write_text("  \n")
        self.reject("Release notes cannot be empty")

    def test_signature_presence_is_not_verification(self):
        self.signature.write_text(base64.b64encode(b"untrusted comment: fake\nfake\ntrusted comment: version:0.6.0\nfake").decode())
        self.reject("Invalid minisign signature")

    def test_missing_verifier_fails_closed(self):
        self.reject("Build the offline verifier", verifier=self.directory / "missing-verifier")

    def test_cli_emits_verified_report_and_refuses_to_replace_an_existing_output(self):
        command = [
            sys.executable, str(ROOT / "scripts/release_prepare.py"), str(self.archive),
            "--signature", str(self.signature), "--public-key", str(self.private_key.with_suffix(".key.pub")),
            "--version", "0.6.0", "--target", "darwin-aarch64",
            "--asset-url", "https://github.com/otanan/makeproject/releases/download/v0.6.0/MakeProject.app.tar.gz",
            "--endpoint", "https://github.com/otanan/makeproject/releases/latest/download/latest.json",
            "--notes", str(self.notes), "--pub-date", "2026-12-03T18:00:00Z", "--output", str(self.output),
        ]
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "verified_local_candidate")
        checksum = (self.output / "SHA256SUMS").read_bytes()
        result = subprocess.run(command, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(json.loads(result.stdout)["status"], "rejected")
        self.assertEqual((self.output / "SHA256SUMS").read_bytes(), checksum)


if __name__ == "__main__":
    unittest.main()
