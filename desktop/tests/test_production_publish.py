"""Exercise release transaction failure paths without contacting GitHub."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
import urllib.request
import zipfile


SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
spec = importlib.util.spec_from_file_location("production_publish", SCRIPTS / "publish-production-release.py")
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


class FakeGitHub:
    def __init__(self, directory, commit):
        self.directory, self.commit = directory, commit
        self.draft = None
        self.assets = []
        self.events = []
        self.corrupt_download = False

    def json(self, method, path, **kwargs):
        self.events.append((method, path))
        if path.endswith("/branches/main"):
            return {"commit": {"sha": self.commit}}
        if path.endswith("/releases?per_page=100"):
            return [self.draft] if self.draft else []
        if "/git/matching-refs/" in path:
            return []
        if method == "POST" and path.endswith("/releases"):
            self.draft = {**kwargs["payload"], "id": 10, "assets": self.assets, "html_url": "https://github.com/otanan/makeproject/releases/tag/v3.0.0"}
            return self.draft
        if method == "POST" and "/assets?name=" in path:
            name = path.split("name=", 1)[1]
            asset = {"id": len(self.assets) + 100, "name": name, "size": kwargs["upload"].stat().st_size, "state": "uploaded"}
            self.assets.append(asset)
            return asset
        if path.endswith("/assets?per_page=100"):
            return self.assets
        if method == "PATCH":
            self.draft.update(kwargs["payload"])
            return self.draft
        if path.endswith("/releases/10") or path.endswith("/releases/latest"):
            return self.draft
        raise AssertionError((method, path))

    def asset_hash(self, identifier):
        self.events.append(("VERIFY", identifier))
        name = next(asset["name"] for asset in self.assets if asset["id"] == identifier)
        return "bad" if self.corrupt_download else release.sha256(self.directory / name)


class ProductionPublishTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        for name in release.ASSETS:
            (self.directory / name).write_bytes(name.encode())
        self.hashes = {name: release.sha256(self.directory / name) for name in sorted(release.ASSETS)}
        self.commit = "a" * 40
        self.client = FakeGitHub(self.directory, self.commit)

    def publish(self):
        return release.publish(self.directory, self.commit, {"tag": "v3.0.0", "version": "3.0.0"}, "Release notes", self.hashes, self.client)

    def test_publication_only_follows_all_download_verifications(self):
        result = self.publish()
        self.assertTrue(result["published"])
        patch = next(index for index, event in enumerate(self.client.events) if event[0] == "PATCH")
        self.assertEqual(5, sum(event[0] == "VERIFY" for event in self.client.events[:patch]))
        self.assertEqual(release.ASSETS, {asset["name"] for asset in self.client.assets})

    def test_corrupted_download_retains_draft_and_never_publishes(self):
        self.client.corrupt_download = True
        with self.assertRaisesRegex(ValueError, "Uploaded asset differs"):
            self.publish()
        self.assertTrue(self.client.draft["draft"])
        self.assertFalse(any(event[0] == "PATCH" for event in self.client.events))

    def test_already_public_version_cannot_be_overwritten(self):
        self.client.draft = {"tag_name": "v3.0.0", "draft": False}
        with self.assertRaisesRegex(ValueError, "already exists publicly"):
            self.publish()
        self.assertFalse(any(event[0] != "GET" for event in self.client.events))

    def test_wrong_remote_commit_cannot_create_release(self):
        self.client.commit = "b" * 40
        with self.assertRaisesRegex(ValueError, "remote main"):
            self.publish()
        self.assertIsNone(self.client.draft)

    def test_download_redirect_does_not_forward_credentials(self):
        request = urllib.request.Request("https://api.github.com/repos/otanan/makeproject/releases/assets/1", headers={"Authorization": "Bearer fixture"})
        redirected = release.SafeRedirect().redirect_request(request, None, 302, "Found", {}, "https://release-assets.githubusercontent.com/fixture")
        self.assertIsNone(redirected.get_header("Authorization"))
        with self.assertRaisesRegex(ValueError, "outside HTTPS"):
            release.SafeRedirect().redirect_request(request, None, 302, "Found", {}, "http://example.com/fixture")

    def test_legacy_zip_must_contain_same_file_bytes_as_signed_archive(self):
        archive = self.directory / "fixture.app.tar.gz"
        zip_path = self.directory / "fixture.zip"
        with tarfile.open(archive, "w:gz") as output:
            entry = tarfile.TarInfo("MakeProject.app/Contents/file")
            entry.size = 3
            output.addfile(entry, io.BytesIO(b"old"))
        with zipfile.ZipFile(zip_path, "w") as output:
            output.writestr("MakeProject.app/Contents/file", b"old")
            output.writestr("__MACOSX/MakeProject.app/Contents/._file", b"metadata")
        release.verify_zip_matches_archive(zip_path, archive)
        with zipfile.ZipFile(zip_path, "w") as output:
            output.writestr("MakeProject.app/Contents/file", b"new")
        with self.assertRaisesRegex(ValueError, "identical app files"):
            release.verify_zip_matches_archive(zip_path, archive)


if __name__ == "__main__":
    unittest.main()
