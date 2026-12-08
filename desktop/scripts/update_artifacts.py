"""Read-only structural preflight for a future signed MakeProject update.

This never extracts an archive, installs an app, contacts a server, or reads a
private signing key. Signature presence is deliberately NOT signature validity.
Run with --help for the local release-candidate checks.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import plistlib
import posixpath
import re
import struct
import tarfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit


APP_NAME = "MakeProject.app"
BUNDLE_ID = "com.makeproject.app"
WORKER = "Contents/Resources/worker/makeproject-prototype-worker"
TARGETS = {"darwin-aarch64": {"arm64"}, "darwin-x86_64": {"x86_64"}}
CPU_TYPES = {0x0100000C: "arm64", 0x01000007: "x86_64"}
PRE_ID = r"(?:0|[1-9]\d*|\d*[A-Za-z-][0-9A-Za-z-]*)"
SEMVER = re.compile(r"(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
                    + rf"(?:-{PRE_ID}(?:\.{PRE_ID})*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?\Z")


class InvalidArtifact(ValueError):
    """An artifact cannot be safely offered to the MakeProject update channel."""


def update_url(value: str, *, asset: bool = False) -> None:
    """Pin updater manifests and immutable archives to the public repository."""
    parsed = urlsplit(value)
    path = unquote(parsed.path)
    if (parsed.scheme != "https" or parsed.hostname != "github.com" or parsed.port is not None
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value + path)):
        raise InvalidArtifact("Updates must use the official MakeProject HTTPS release channel.")
    if not asset:
        if path != "/otanan/makeproject/releases/latest/download/latest.json":
            raise InvalidArtifact("Expected the official MakeProject latest.json manifest endpoint.")
    else:
        parts = path.lstrip("/").split("/")
        if (len(parts) != 6 or parts[:4] != ["otanan", "makeproject", "releases", "download"]
                or not parts[4].startswith("v") or not SEMVER.fullmatch(parts[4][1:])
                or parts[5] != "MakeProject.app.tar.gz"):
            raise InvalidArtifact("Expected an immutable MakeProject.app.tar.gz release URL.")


def member_path(name: str) -> str:
    path = PurePosixPath(name)
    if path.is_absolute() or ".." in path.parts or "\\" in name:
        raise InvalidArtifact(f"Unsafe archive member path: {name!r}")
    normalized = str(path)
    if normalized != APP_NAME and not normalized.startswith(APP_NAME + "/"):
        raise InvalidArtifact(f"Archive must contain only {APP_NAME}: {name!r}")
    return normalized


def link_target(member: tarfile.TarInfo, name: str) -> str:
    target = member.linkname
    if not target or target.startswith("/") or "\\" in target:
        raise InvalidArtifact(f"Unsafe archive link: {name!r}")
    joined = target if member.islnk() else posixpath.join(posixpath.dirname(name), target)
    normalized = posixpath.normpath(joined)
    if normalized != APP_NAME and not normalized.startswith(APP_NAME + "/"):
        raise InvalidArtifact(f"Archive link escapes the app: {name!r}")
    # Retain '..' for semantic resolution: normalizing before following an
    # intermediate symlink can conceal a real escape from the app directory.
    return joined


def macho_architectures(header: bytes) -> set[str]:
    """Inspect Mach-O headers without executing or extracting the executable."""
    if len(header) < 8:
        raise InvalidArtifact("Executable has a truncated Mach-O header.")
    magic = header[:4]
    thin = {b"\xcf\xfa\xed\xfe": "<", b"\xfe\xed\xfa\xcf": ">"}
    fat = {b"\xca\xfe\xba\xbe": (">", 20), b"\xbe\xba\xfe\xca": ("<", 20),
           b"\xca\xfe\xba\xbf": (">", 32), b"\xbf\xba\xfe\xca": ("<", 32)}
    if magic in thin:
        values = [struct.unpack_from(thin[magic] + "I", header, 4)[0]]
    elif magic in fat:
        order, width = fat[magic]
        count = struct.unpack_from(order + "I", header, 4)[0]
        if not 1 <= count <= 16 or len(header) < 8 + count * width:
            raise InvalidArtifact("Invalid universal Mach-O architecture table.")
        values = [struct.unpack_from(order + "I", header, 8 + i * width)[0] for i in range(count)]
    else:
        raise InvalidArtifact("Required executable is not a supported Mach-O binary.")
    if any(value not in CPU_TYPES for value in values):
        raise InvalidArtifact("Required executable contains an unsupported architecture.")
    return {CPU_TYPES[value] for value in values}


def inspect_archive(path: Path, version: str, target: str, *, allow_links: bool = True) -> dict:
    if target not in TARGETS:
        raise InvalidArtifact(f"Unsupported updater target: {target}")
    if not SEMVER.fullmatch(version):
        raise InvalidArtifact("Expected version must be a semantic version without a leading v.")
    if not path.name.endswith(".app.tar.gz"):
        raise InvalidArtifact("Expected a MakeProject .app.tar.gz updater archive, not a legacy ZIP.")
    with tarfile.open(path, "r:gz") as archive:
        members = {}
        links = {}
        for member in archive:
            name = member_path(member.name)
            if name in members:
                raise InvalidArtifact(f"Duplicate archive member: {name!r}")
            if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
                raise InvalidArtifact(f"Unsupported archive member type: {name!r}")
            members[name] = member
            if member.issym() or member.islnk():
                if not allow_links:
                    raise InvalidArtifact("MakeProject updater installation requires regular files/directories; archive links are unsupported.")
                links[name] = link_target(member, name)
        # Alias parents can change the meaning of later extraction paths. Tauri
        # bundles store the real entries under their real directories instead.
        for name in members:
            for ancestor in PurePosixPath(name).parents:
                if str(ancestor) in links:
                    raise InvalidArtifact(f"Archive member is nested under a link: {name!r}")

        def resolve(name: str) -> str:
            pending = list(PurePosixPath(name).parts)
            resolved = []
            seen = set()
            while pending:
                part = pending.pop(0)
                if part == "..":
                    if len(resolved) <= 1:
                        raise InvalidArtifact(f"Archive link escapes the app after resolving aliases: {name!r}")
                    resolved.pop()
                    continue
                resolved.append(part)
                prefix = "/".join(resolved)
                if prefix in links:
                    if prefix in seen:
                        raise InvalidArtifact(f"Cyclic archive link: {name!r}")
                    seen.add(prefix)
                    pending = list(PurePosixPath(links[prefix]).parts) + pending
                    resolved = []
            return "/".join(resolved)

        for name in links:
            resolved = resolve(name)
            # An implicit directory is valid in tar archives.
            if resolved not in members and not any(item.startswith(resolved + "/") for item in members):
                raise InvalidArtifact(f"Dangling archive link: {name!r}")
            if members[name].islnk() and (resolved not in members or not members[resolved].isfile()):
                raise InvalidArtifact(f"Hard link does not resolve to a regular file: {name!r}")

        def read(relative: str, limit: int) -> bytes:
            name = resolve(f"{APP_NAME}/{relative}")
            member = members.get(name)
            if member is None or not member.isfile():
                raise InvalidArtifact(f"Required regular file missing: {relative}")
            with archive.extractfile(member) as stream:
                return stream.read(limit)

        info = plistlib.loads(read("Contents/Info.plist", 1024 * 1024))
        if info.get("CFBundleIdentifier") != BUNDLE_ID:
            raise InvalidArtifact("Bundle identifier does not match the MakeProject app.")
        if info.get("CFBundleShortVersionString") != version:
            raise InvalidArtifact("Bundle version does not match the expected release version.")
        executable = info.get("CFBundleExecutable")
        if not isinstance(executable, str) or not executable or "/" in executable or executable in {".", ".."}:
            raise InvalidArtifact("Invalid CFBundleExecutable in the bundle metadata.")
        architectures = {}
        for relative in (f"Contents/MacOS/{executable}", WORKER):
            name = resolve(f"{APP_NAME}/{relative}")
            if name not in members or not members[name].mode & 0o111:
                raise InvalidArtifact(f"Required executable is missing or not executable: {relative}")
            found = macho_architectures(read(relative, 4096))
            if not TARGETS[target].issubset(found):
                raise InvalidArtifact(f"Architecture mismatch for {relative}: expected {target}, found {sorted(found)}")
            architectures[relative] = sorted(found)
    with path.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    return {"bundle_identifier": BUNDLE_ID, "version": version, "target": target,
            "member_count": len(members), "architectures": architectures, "sha256": digest}


def check_signature_contents(value: str) -> str:
    """Check the envelope shape, not its cryptographic authenticity."""
    if not isinstance(value, str) or len(value) > 65536:
        raise InvalidArtifact("Signature contents must be a small base64 text envelope.")
    value = value.strip()
    try:
        decoded = base64.b64decode(value, validate=True).decode("utf-8")
    except (ValueError, UnicodeError) as error:
        raise InvalidArtifact("Signature must contain the Tauri base64 signature, not a file path or URL.") from error
    if not decoded.startswith("untrusted comment:") or "\ntrusted comment:" not in decoded:
        raise InvalidArtifact("Signature sidecar does not contain a minisign signature envelope.")
    return value


def signature_text(path: Path) -> str:
    if path.stat().st_size > 65536:
        raise InvalidArtifact("Signature sidecar is unexpectedly large.")
    return check_signature_contents(path.read_text(encoding="utf-8"))


def validate_manifest(path: Path, version: str, target: str, signature: str | None) -> None:
    value = json.loads(path.read_text(encoding="utf-8"))
    if value.get("version", "").removeprefix("v") != version:
        raise InvalidArtifact("Manifest version does not match the archive.")
    platforms = value.get("platforms", {})
    if not isinstance(platforms, dict) or target not in platforms:
        raise InvalidArtifact("Manifest is missing the expected platform.")
    for platform, asset in platforms.items():
        if platform not in TARGETS or not isinstance(asset, dict):
            raise InvalidArtifact("Manifest contains an unsupported platform entry.")
        update_url(asset.get("url", ""), asset=True)
        check_signature_contents(asset.get("signature"))
    if signature is None or platforms[target]["signature"].strip() != signature:
        raise InvalidArtifact("Manifest signature must match the supplied artifact .sig contents.")


def preflight(archive: Path, version: str, target: str, *, signature: Path | None = None,
              manifest: Path | None = None, endpoint: str | None = None) -> dict:
    result = {"scope": "Local structural checks only; no install, publication, or cryptographic verification.",
              "errors": [], "requirements": [], "signature_cryptographically_verified": False,
              "apple_signature_and_notarization_verified": False}
    try:
        result["archive"] = inspect_archive(archive, version, target)
        signature_value = signature_text(signature) if signature else None
        result["signature_metadata_present"] = signature_value is not None
        if manifest:
            validate_manifest(manifest, version, target, signature_value)
        if endpoint:
            update_url(endpoint)
        result["manifest_checked"] = manifest is not None
        result["endpoint_channel_checked"] = endpoint is not None
        if signature is None:
            result["requirements"].append("Generate the updater .sig with the retained Tauri release signing key.")
        if manifest is None:
            result["requirements"].append("Provide a static update manifest and validate it against this archive and .sig.")
        if endpoint is None:
            result["requirements"].append("Choose an official MakeProject HTTPS endpoint and validate its channel here.")
    except (InvalidArtifact, OSError, ValueError, TypeError, AttributeError, tarfile.TarError, plistlib.InvalidFileException) as error:
        result["errors"].append(str(error))
    result["requirements"].extend([
        "Verify the updater signature with the public key pinned in the receiving app; presence alone proves nothing.",
        "Verify Developer ID signing and notarization of the final app; this tool does not execute Apple validators.",
        "Test update installation, draft handling, worker shutdown, relaunch, and rollback on an isolated copy before publication.",
    ])
    result["structural_checks_passed"] = not result["errors"]
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path, help="Tauri-produced MakeProject.app.tar.gz")
    parser.add_argument("--version", required=True, help="Expected release version, e.g. 0.5.0")
    parser.add_argument("--target", choices=sorted(TARGETS), default="darwin-aarch64")
    parser.add_argument("--signature", type=Path, help="Optional .sig sidecar (contents are not cryptographically verified)")
    parser.add_argument("--manifest", type=Path, help="Optional local static updater JSON")
    parser.add_argument("--endpoint", help="Optional proposed official MakeProject HTTPS endpoint; no request is made")
    args = parser.parse_args()
    result = preflight(args.archive, args.version, args.target, signature=args.signature,
                       manifest=args.manifest, endpoint=args.endpoint)
    print(json.dumps(result, indent=4))
    return 0 if result["structural_checks_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
