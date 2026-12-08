"""Verify a production candidate; explicitly publish it through a verified draft.

Default operation is local and read-only. --publish authorizes GitHub writes:
create/resume a draft, upload immutable assets, download and hash every asset,
check metadata, then publish as the stable latest release. Existing public
releases and mismatching draft assets are never overwritten. Credentials come
from Git's configured helper and are never logged or passed as CLI arguments.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zipfile

from bundle_compatibility import inspect_bundle
from release_prepare import DEFAULT_VERIFIER, sha256, verify_signature
from update_artifacts import inspect_archive, signature_text, validate_manifest


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = "otanan/makeproject"
ENDPOINT = f"https://github.com/{REPOSITORY}/releases/latest/download/latest.json"
ASSETS = {"MakeProject.zip", "MakeProject.app.tar.gz", "MakeProject.app.tar.gz.sig", "latest.json", "SHA256SUMS"}


def verify_zip_matches_archive(zip_path: Path, archive_path: Path):
    """Legacy users and Tauri users must receive exactly the same app files."""
    with tarfile.open(archive_path, "r:gz") as archive:
        expected = {}
        for member in archive:
            if member.isfile():
                with archive.extractfile(member) as stream:
                    expected[member.name] = hashlib.file_digest(stream, "sha256").hexdigest()
    actual = {}
    with zipfile.ZipFile(zip_path) as archive:
        for member in archive.infolist():
            path = PurePosixPath(member.filename)
            if path.is_absolute() or ".." in path.parts or "\\" in member.filename:
                raise ValueError("Legacy ZIP contains an unsafe path.")
            if member.is_dir() or path.parts[0] == "__MACOSX":
                continue
            if member.filename in actual or path.parts[0] != "MakeProject.app":
                raise ValueError("Legacy ZIP has duplicate files or an unexpected app name.")
            with archive.open(member) as stream:
                actual[member.filename] = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != expected:
        raise ValueError("Legacy ZIP and signed Tauri archive do not contain identical app files.")


def verify_candidate(directory: Path):
    directory = directory.resolve()
    config = json.loads((ROOT / "src-tauri/tauri.conf.json").read_text())
    record = json.loads((directory / "production-release.json").read_text())
    version = record["version"]
    if (version != config["version"] or record["tag"] != "v" + version
            or "-" in version or "+" in version or record["target"] != "darwin-aarch64"
            or record["endpoint"] != ENDPOINT):
        raise ValueError("Candidate must match the configured stable Apple Silicon release.")
    if config["plugins"]["updater"]["endpoints"] != [ENDPOINT]:
        raise ValueError("Production configuration has an unexpected update endpoint.")
    if config["plugins"]["updater"]["pubkey"].strip() != (directory / "updater-public-key.pub").read_text().strip():
        raise ValueError("Candidate public key differs from the embedded production public key.")
    checked = {}
    for line in (directory / "SHA256SUMS").read_text().splitlines():
        match = re.fullmatch(r"([0-9a-f]{64})  ([A-Za-z0-9_.-]+)", line)
        if not match or match[2] in checked:
            raise ValueError("Malformed or duplicate checksum entry.")
        path = directory / match[2]
        if path.is_symlink() or not path.is_file() or sha256(path) != match[1]:
            raise ValueError(f"Candidate checksum does not match: {match[2]}")
        checked[match[2]] = match[1]
    if set(checked) != {path.name for path in directory.iterdir()} - {"SHA256SUMS"}:
        raise ValueError("Checksums must cover every candidate file.")
    if set(record["upload_assets"]) != ASSETS - {"SHA256SUMS"}:
        raise ValueError("The release must contain exactly one legacy ZIP, Tauri archive, signature and manifest.")
    for name, digest in record["upload_assets"].items():
        if checked.get(name) != digest:
            raise ValueError("Production record does not match candidate checksums.")
    archive = directory / "MakeProject.app.tar.gz"
    signature = directory / "MakeProject.app.tar.gz.sig"
    inspect_archive(archive, version, "darwin-aarch64", allow_links=False)
    verify_signature(archive, signature, directory / "updater-public-key.pub", version, DEFAULT_VERIFIER)
    validate_manifest(directory / "latest.json", version, "darwin-aarch64", signature_text(signature))
    manifest = json.loads((directory / "latest.json").read_text())
    expected_url = f"https://github.com/{REPOSITORY}/releases/download/v{version}/MakeProject.app.tar.gz"
    if set(manifest["platforms"]) != {"darwin-aarch64"} or manifest["platforms"]["darwin-aarch64"]["url"] != expected_url:
        raise ValueError("Manifest must reference this exact immutable release archive.")
    notes = (directory / "RELEASE_NOTES.md").read_text().strip()
    if not notes or notes != manifest["notes"].strip():
        raise ValueError("Release notes must match the updater manifest.")
    verify_zip_matches_archive(directory / "MakeProject.zip", archive)
    with tempfile.TemporaryDirectory(prefix="makeproject-publication-check-") as temporary:
        with tarfile.open(archive, "r:gz") as source:
            source.extractall(temporary, filter="data")
        app = Path(temporary) / "MakeProject.app"
        inspect_bundle(app, version)
        subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)
    return record, notes, {name: sha256(directory / name) for name in sorted(ASSETS)}


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, target):
        if urllib.parse.urlsplit(target).scheme != "https":
            raise ValueError("GitHub download redirected outside HTTPS.")
        redirected = super().redirect_request(request, response, code, message, headers, target)
        if urllib.parse.urlsplit(request.full_url).netloc != urllib.parse.urlsplit(target).netloc:
            redirected.remove_header("Authorization")
        return redirected


class GitHub:
    def __init__(self):
        result = subprocess.run(["git", "credential", "fill"], input="protocol=https\nhost=github.com\n\n",
                                capture_output=True, text=True, check=False,
                                env={**os.environ, "GIT_TERMINAL_PROMPT": "0"}, timeout=30)
        credentials = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
        self.token = credentials.get("password")
        if result.returncode or not self.token:
            raise RuntimeError("Git's credential helper did not provide GitHub authentication.")
        self.opener = urllib.request.build_opener(SafeRedirect())

    def open(self, method, path, *, payload=None, upload=None, download=False):
        host = "uploads.github.com" if upload else "api.github.com"
        headers = {"Authorization": "Bearer " + self.token, "User-Agent": "MakeProject-release",
                   "X-GitHub-Api-Version": "2022-11-28",
                   "Accept": "application/octet-stream" if download else "application/vnd.github+json"}
        data = json.dumps(payload).encode() if payload is not None else None
        if payload is not None:
            headers["Content-Type"] = "application/json"
        if upload is not None:
            headers.update({"Content-Type": "application/octet-stream", "Content-Length": str(upload.stat().st_size)})
            data = upload.open("rb")
        try:
            request = urllib.request.Request(f"https://{host}{path}", data=data, headers=headers, method=method)
            return self.opener.open(request, timeout=180)
        except urllib.error.HTTPError as error:
            # Do not expose response bodies, headers, credentials or signed redirects.
            raise RuntimeError(f"GitHub {method} request failed with HTTP {error.code}.") from None
        finally:
            if upload is not None:
                data.close()

    def json(self, method, path, **kwargs):
        with self.open(method, path, **kwargs) as response:
            return json.load(response)

    def asset_hash(self, identifier):
        with self.open("GET", f"/repos/{REPOSITORY}/releases/assets/{identifier}", download=True) as response:
            digest = hashlib.sha256()
            while block := response.read(1024 * 1024):
                digest.update(block)
            return digest.hexdigest()


def publish(directory, commit, record, notes, hashes, client):
    prefix = f"/repos/{REPOSITORY}"
    def check_tag():
        # GitHub permits draft resumption; never let a stale/moved tag select
        # code other than the exact commit the caller approved.
        refs = client.json("GET", prefix + "/git/matching-refs/tags/" + record["tag"])
        exact = [entry for entry in refs if entry["ref"] == "refs/tags/" + record["tag"]]
        for reference in exact:
            obj = reference["object"]
            for _ in range(5):
                if obj["type"] != "tag":
                    break
                obj = client.json("GET", prefix + "/git/tags/" + obj["sha"])["object"]
            if obj["type"] != "commit" or obj["sha"] != commit:
                raise ValueError("Existing release tag does not identify the approved commit.")

    if client.json("GET", prefix + "/branches/main")["commit"]["sha"] != commit:
        raise ValueError("Release commit must equal the current remote main branch.")
    releases = client.json("GET", prefix + "/releases?per_page=100")
    matching = [entry for entry in releases if entry["tag_name"] == record["tag"]]
    if len(matching) > 1 or (matching and not matching[0]["draft"]):
        raise ValueError("This release already exists publicly and cannot be overwritten.")
    check_tag()
    metadata = {"tag_name": record["tag"], "target_commitish": commit,
                "name": "MakeProject " + record["version"], "body": notes,
                "draft": True, "prerelease": False}
    if matching:
        release = matching[0]
        if any(release.get(key) != value for key, value in metadata.items()):
            raise ValueError("Existing draft metadata differs; inspect it manually before resuming.")
    else:
        release = client.json("POST", prefix + "/releases", payload=metadata)
    release_path = prefix + "/releases/" + str(release["id"])
    existing = client.json("GET", release_path + "/assets?per_page=100")
    if len({entry["name"] for entry in existing}) != len(existing) or any(entry["name"] not in ASSETS for entry in existing):
        raise ValueError("Draft contains duplicate or unexpected assets; no assets were deleted.")
    for name, digest in hashes.items():
        assets = [entry for entry in existing if entry["name"] == name]
        asset = assets[0] if assets else client.json("POST", release_path + "/assets?name=" + urllib.parse.quote(name), upload=directory / name)
        if asset.get("state") != "uploaded" or asset["size"] != (directory / name).stat().st_size or client.asset_hash(asset["id"]) != digest:
            raise ValueError(f"Uploaded asset differs from local verified bytes: {name}. Draft retained.")
    current = client.json("GET", release_path)
    if any(current.get(key) != value for key, value in metadata.items()) or {asset["name"] for asset in current["assets"]} != ASSETS:
        raise ValueError("Draft metadata or assets changed during verification; draft retained.")
    if client.json("GET", prefix + "/branches/main")["commit"]["sha"] != commit:
        raise ValueError("Remote main changed during staging; draft retained.")
    check_tag()
    published = client.json("PATCH", release_path, payload={"draft": False, "prerelease": False, "make_latest": "true"})
    latest = client.json("GET", prefix + "/releases/latest")
    if published["draft"] or latest["id"] != published["id"]:
        raise RuntimeError("Release publication returned, but latest release verification failed; inspect GitHub.")
    return {"published": True, "url": published["html_url"], "commit": commit,
            "tag": record["tag"], "verified_downloads": hashes}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--commit", required=True, help="Full commit SHA already pushed to main")
    parser.add_argument("--publish", action="store_true", help="Create/resume draft, verify uploaded bytes, then publish")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.commit):
        raise ValueError("Supply the full approved commit SHA.")
    record, notes, hashes = verify_candidate(args.candidate)
    result = {"published": False, "local_candidate_verified": True, "tag": record["tag"],
              "commit": args.commit, "assets": hashes}
    if args.publish:
        result = publish(args.candidate.resolve(), args.commit, record, notes, hashes, GitHub())
    print(json.dumps(result, indent=4))


if __name__ == "__main__":
    main()
