"""Prepare both legacy ZIP and authenticated Tauri updates; never publish.

Private key material is supplied by a file outside this repository and never
copied into the release directory. All signing output is withheld. This keeps
the existing ad-hoc Apple distribution honest while cryptographically signing
future application updates independently of Apple Developer ID.
"""
from pathlib import Path
import argparse
import hashlib
import json
import os
import subprocess
import tarfile
import tempfile

from bundle_compatibility import inspect_bundle
from release_prepare import prepare, sha256


ROOT = Path(__file__).resolve().parents[1]
ENDPOINT = "https://github.com/otanan/makeproject/releases/latest/download/latest.json"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--app", type=Path, default=ROOT / "_AI/build/MakeProject.app")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--notes", type=Path, required=True)
    parser.add_argument("--pub-date", required=True)
    parser.add_argument("--private-key", type=Path, default=Path.home() / ".tauri/makeproject-updater.key")
    args = parser.parse_args()
    if args.output.exists():
        raise ValueError("Choose a new release output directory; previous candidates are retained.")
    if not args.output.parent.is_dir():
        raise ValueError("Create the release output parent directory first.")
    private = args.private_key.expanduser().resolve()
    if private.is_relative_to(ROOT.parent) or private.stat().st_mode & 0o077:
        raise ValueError("The private signing key must be outside the project and readable only by its owner.")
    public = Path(str(private) + ".pub")
    config = json.loads((ROOT / "src-tauri/tauri.conf.json").read_text())
    if config["plugins"]["updater"]["pubkey"].strip() != public.read_text().strip():
        raise ValueError("The public signing key does not match the one embedded in this app.")
    if config["plugins"]["updater"]["endpoints"] != [ENDPOINT]:
        raise ValueError("The production app must use the stable MakeProject manifest endpoint.")
    compatibility = inspect_bundle(args.app, config["version"])
    subprocess.run(["codesign", "--verify", "--deep", "--strict", str(args.app)], check=True)
    signing = subprocess.run(["codesign", "-d", "-v", str(args.app)], capture_output=True, text=True, check=True)
    apple_identity = "ad-hoc" if "Signature=adhoc" in signing.stderr else "certificate"
    version = config["version"]
    asset_url = f"https://github.com/otanan/makeproject/releases/download/v{version}/MakeProject.app.tar.gz"
    with tempfile.TemporaryDirectory(prefix=".makeproject-release-inputs-", dir=args.output.parent) as temporary:
        staged = Path(temporary)
        archive = staged / "MakeProject.app.tar.gz"
        with tarfile.open(archive, "w:gz", format=tarfile.PAX_FORMAT) as output:
            output.add(args.app, arcname="MakeProject.app")
        environment = {**os.environ, "CI": "true"}
        command = ["node", str(ROOT / "node_modules/@tauri-apps/cli/tauri.js"), "signer", "sign",
                   "--private-key-path", str(private), "--app-version", version, str(archive)]
        signed = subprocess.run(command, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        if signed.returncode:
            raise RuntimeError("Updater signing failed; private signing output was withheld.")
        candidate = staged / "candidate"
        report = prepare(archive, Path(str(archive) + ".sig"), public, version=version,
                         target="darwin-aarch64", asset_url=asset_url, endpoint=ENDPOINT,
                         notes=args.notes, pub_date=args.pub_date, output=candidate)
        legacy = candidate / "MakeProject.zip"
        subprocess.run(["ditto", "-c", "-k", "--sequesterRsrc", "--keepParent", str(args.app), str(legacy)], check=True)
        (candidate / "bundle-compatibility.json").write_text(json.dumps(compatibility, indent=4) + "\n")
        uploads = ["MakeProject.zip", "MakeProject.app.tar.gz", "MakeProject.app.tar.gz.sig", "latest.json"]
        record = {
            "version": version, "tag": "v" + version, "target": "darwin-aarch64", "minimum_macos": "11.0",
            "apple_signature": apple_identity, "apple_notarization_verified": False,
            "updater_signature_verified": report["signature_cryptographically_verified"],
            "updater_signed_version_verified": report["signed_version_verified"],
            "all_native_components_compatible": True,
            "endpoint": ENDPOINT, "legacy_zip": "MakeProject.zip",
            "upload_assets": {name: sha256(candidate / name) for name in uploads},
            "publication_performed": False,
        }
        (candidate / "production-release.json").write_text(json.dumps(record, indent=4) + "\n")
        sums = []
        for path in sorted(candidate.iterdir()):
            if path.name == "SHA256SUMS":
                continue
            with path.open("rb") as stream:
                sums.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {path.name}\n")
        (candidate / "SHA256SUMS").write_text("".join(sums))
        # Atomic publication of local artifacts only; network release is separate.
        candidate.rename(args.output)
    print(json.dumps(record, indent=4))


if __name__ == "__main__":
    main()
