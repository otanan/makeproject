"""Prepare a verified local MakeProject update candidate, without publishing or installing.

Inputs are an already-signed archive and its PUBLIC key. This tool never reads a
private key, signs an artifact, contacts an endpoint, or changes app settings.
Build scripts/update-verifier once before running this offline preparation step.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import subprocess
import tarfile
import tempfile
from urllib.parse import unquote, urlsplit

from update_artifacts import (
    InvalidArtifact, TARGETS, inspect_archive, update_url, signature_text, validate_manifest,
)


DEFAULT_VERIFIER = Path(__file__).resolve().parent / "update-verifier/target/release/makeproject-update-verifier"
RFC3339 = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)\Z")
MAX_TEXT = 65536


def small_text(path: Path, description: str) -> str:
    if not path.is_file() or path.stat().st_size > MAX_TEXT:
        raise InvalidArtifact(f"{description} must be a regular text file of at most 64 KiB.")
    value = path.read_text(encoding="utf-8").strip()
    if not value:
        raise InvalidArtifact(f"{description} cannot be empty.")
    return value


def publication_date(value: str) -> str:
    if not RFC3339.fullmatch(value):
        raise InvalidArtifact("Publication date must be RFC 3339 with a timezone, e.g. 2026-12-03T12:00:00Z.")
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise InvalidArtifact("Publication date is not a valid date/time.") from error
    return parsed.isoformat().replace("+00:00", "Z")


def release_url(value: str, *, asset: bool = False) -> None:
    update_url(value, asset=asset)
    parsed = urlsplit(value)
    if (parsed.query or parsed.fragment or any(ord(char) < 33 for char in value)
            or any(ord(char) < 32 or ord(char) == 127 for char in unquote(parsed.path))):
        raise InvalidArtifact("Release URLs must use encoded paths without queries, fragments, or whitespace.")


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_signature(archive: Path, signature: Path, public_key: Path, version: str,
                     verifier: Path) -> dict:
    if not verifier.is_file() or not os.access(verifier, os.X_OK):
        raise InvalidArtifact("Build the offline verifier first: cargo build --locked --release "
                              "--manifest-path scripts/update-verifier/Cargo.toml")
    result = subprocess.run(
        [str(verifier.resolve()), str(archive), str(signature), str(public_key), version],
        capture_output=True, text=True, timeout=120, check=False,
    )
    if result.returncode:
        # Verifier diagnostics contain fixed messages only, never key contents.
        detail = result.stderr.strip()[:500]
        raise InvalidArtifact(f"Updater signature rejected: {detail or 'verification failed'}")
    try:
        verified = json.loads(result.stdout)
    except ValueError as error:
        raise InvalidArtifact("Verifier returned an invalid result.") from error
    if (not isinstance(verified, dict)
            or verified.get("signature_cryptographically_verified") is not True
            or verified.get("signed_version_verified") is not True
            or verified.get("signed_version") != version):
        raise InvalidArtifact("Verifier did not authenticate the requested app version.")
    return verified


def prepare(archive: Path, signature: Path, public_key: Path, *, version: str, target: str,
            asset_url: str, endpoint: str, notes: Path, pub_date: str, output: Path,
            verifier: Path = DEFAULT_VERIFIER) -> dict:
    """Stage immutable input copies, validate, then create a new local review folder."""
    release_url(asset_url, asset=True)
    release_url(endpoint)
    if unquote(urlsplit(asset_url).path.rsplit("/", 1)[-1]) != archive.name:
        raise InvalidArtifact("Asset URL filename must match the supplied archive filename.")
    if output.exists() or output.is_symlink():
        raise InvalidArtifact("Output already exists; choose a new review directory.")
    if not output.parent.is_dir():
        raise InvalidArtifact("Output parent directory must already exist.")
    date = publication_date(pub_date)
    notes_text = small_text(notes, "Release notes")
    signature_value = signature_text(signature)
    public_key_text = small_text(public_key, "Public key")

    # Verify the copies which will be emitted, not mutable caller-owned paths.
    with tempfile.TemporaryDirectory(prefix=".makeproject-release-", dir=output.parent) as temporary:
        staged = Path(temporary)
        staged_archive = staged / archive.name
        staged_signature = staged / (archive.name + ".sig")
        staged_public_key = staged / "updater-public-key.pub"
        shutil.copyfile(archive, staged_archive)
        staged_signature.write_text(signature_value + "\n", encoding="utf-8")
        staged_public_key.write_text(public_key_text + "\n", encoding="utf-8")
        crypto = verify_signature(staged_archive, staged_signature, staged_public_key, version, verifier)
        structure = inspect_archive(staged_archive, version, target, allow_links=False)
        manifest = {
            "version": version,
            "notes": notes_text,
            "pub_date": date,
            "platforms": {target: {"signature": signature_value, "url": asset_url}},
        }
        manifest_path = staged / "latest.json"
        manifest_path.write_text(json.dumps(manifest, indent=4) + "\n", encoding="utf-8")
        validate_manifest(manifest_path, version, target, signature_value)
        (staged / "RELEASE_NOTES.md").write_text(notes_text + "\n", encoding="utf-8")
        result = {
            "schema_version": 1,
            "status": "verified_local_candidate",
            "scope": "Local artifact verification only; no endpoint contacted, publication, or installation.",
            "archive": structure,
            "signature_cryptographically_verified": True,
            "signed_version_verified": True,
            "verifier": crypto["verifier"],
            "public_key_sha256": sha256(staged_public_key),
            "endpoint": endpoint,
            "endpoint_contacted": False,
            "apple_signature_and_notarization_verified": False,
            "publication_ready": False,
            "requirements": [
                "Confirm this public key matches the key pinned in the receiving MakeProject build and retain its private release key securely.",
                "Enable Tauri createUpdaterArtifacts and requireSignedVersion in the receiving MakeProject updater configuration.",
                "Record whether the app is ad-hoc signed or Developer ID signed/notarized; never claim notarization without verification.",
                "Test save/cancel failures, generation shutdown, worker quiescence, replacement, relaunch, and rollback on disposable app copies.",
                "Verify the release archive and manifest on the official GitHub repository; these URLs were not contacted.",
                "Publish one MakeProject.zip for legacy clients and the signed Tauri archive plus latest.json in the same stable release; publish the release only after all assets are verified.",
            ],
        }
        (staged / "verification.json").write_text(json.dumps(result, indent=4) + "\n", encoding="utf-8")
        checksums = [f"{sha256(path)}  {path.name}\n" for path in sorted(staged.iterdir())]
        (staged / "SHA256SUMS").write_text("".join(checksums), encoding="utf-8")
        # Exclusive creation prevents overwriting any existing release directory.
        # Validation failure occurs before this point and leaves no output folder.
        output.mkdir()
        try:
            for path in staged.iterdir():
                shutil.copyfile(path, output / path.name)
        except BaseException:
            shutil.rmtree(output)
            raise
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--signature", type=Path, required=True)
    parser.add_argument("--public-key", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--target", choices=sorted(TARGETS), default="darwin-aarch64")
    parser.add_argument("--asset-url", required=True, help="Proposed official MakeProject HTTPS artifact URL; never fetched")
    parser.add_argument("--endpoint", required=True, help="Proposed official MakeProject HTTPS manifest URL; never fetched")
    parser.add_argument("--notes", type=Path, required=True)
    parser.add_argument("--pub-date", required=True, help="Explicit RFC 3339 publication date")
    parser.add_argument("--output", type=Path, required=True, help="New directory; existing outputs are never overwritten")
    parser.add_argument("--verifier", type=Path, default=DEFAULT_VERIFIER)
    args = parser.parse_args()
    try:
        result = prepare(**vars(args))
    except (ValueError, OSError, subprocess.SubprocessError, tarfile.TarError, plistlib.InvalidFileException) as error:
        print(json.dumps({"status": "rejected", "error": str(error)}, indent=4))
        return 1
    print(json.dumps(result, indent=4))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
