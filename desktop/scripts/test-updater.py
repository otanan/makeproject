"""Exercise the real Tauri updater on disposable signed bundles over local HTTPS.

Only 127.0.0.1 is bound. TLS trust is injected into the Rust test client, never the
system. Keys, certificates, archives, server and synthetic apps are temporary.
No GUI application, production key, installed app or release host is accessed.
"""
from __future__ import annotations

import argparse
import http.server
import io
import json
import os
from pathlib import Path
import plistlib
import ssl
import struct
import subprocess
import tarfile
import tempfile
import threading


ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=ROOT / "_AI/migration-06/updater-integration.json")
    args = parser.parse_args()
    environment = {name: value for name, value in os.environ.items() if not name.startswith("TAURI_SIGNING_")}
    environment["CI"] = "true"
    # Tauri deliberately rejects a starting executable reached through a
    # symlink. Shared local Cargo caches are fine when invoked canonically.
    environment["CARGO_TARGET_DIR"] = str(Path(environment.get("CARGO_TARGET_DIR", ROOT / "src-tauri/target")).resolve())
    with tempfile.TemporaryDirectory(prefix="makeproject-updater-integration-") as temporary:
        fixture = Path(temporary)
        cli = ["node", str(ROOT / "node_modules/@tauri-apps/cli/tauri.js"), "signer"]

        def secret_command(command):
            result = subprocess.run(command, cwd=ROOT, env=environment, capture_output=True, timeout=60)
            if result.returncode:
                raise RuntimeError("Temporary signing/TLS fixture setup failed; key-generating output was withheld.")

        for name in ("fixture", "other"):
            secret_command([*cli, "generate", "--ci", "--password", "", "--write-keys", str(fixture / f"{name}.key")])

        def sign(path, key="fixture", version="9.0.0"):
            options = [*cli, "sign", "--private-key-path", str(fixture / f"{key}.key"), "--password", ""]
            if version is not None:
                options.extend(["--app-version", version])
            secret_command([*options, str(path)])
            return path.with_name(path.name + ".sig").read_text().strip()

        def archive(name, identifier="com.makeproject.app", linked=False):
            path = fixture / f"{name}.app.tar.gz"
            info = plistlib.dumps({"CFBundleIdentifier": identifier, "CFBundleShortVersionString": "9.0.0", "CFBundleExecutable": "makeproject"})
            cpu = 0x0100000C if os.uname().machine == "arm64" else 0x01000007
            header = struct.pack("<II", 0xFEEDFACF, cpu) + b"\0" * 24
            with tarfile.open(path, "w:gz") as output:
                for relative, data, mode in (("Contents/Info.plist", info, 0o644), ("Contents/MacOS/makeproject", header, 0o755),
                                             ("Contents/Resources/worker/makeproject-prototype-worker", header, 0o755)):
                    entry = tarfile.TarInfo("MakeProject.app/" + relative)
                    entry.mode, entry.size = mode, len(data)
                    output.addfile(entry, io.BytesIO(data))
                if linked:
                    entry = tarfile.TarInfo("MakeProject.app/link")
                    entry.type, entry.linkname = tarfile.SYMTYPE, "/tmp/outside"
                    output.addfile(entry)
            return path

        valid = archive("valid")
        valid_signature = sign(valid)
        # Copies give each manifest its own sidecar without overwriting a signature.
        signatures = {"valid": valid_signature}
        for case, key, version in (("wrong-key", "other", "9.0.0"), ("unversioned", "fixture", None)):
            path = fixture / f"{case}.app.tar.gz"
            path.write_bytes(valid.read_bytes())
            signatures[case] = sign(path, key, version)
        (fixture / "tampered.app.tar.gz").write_bytes(valid.read_bytes() + b"tampered")
        signatures["tampered"] = valid_signature
        signatures["wrong-version"] = valid_signature
        (fixture / "wrong-version.app.tar.gz").write_bytes(valid.read_bytes())
        for case, identifier, linked in (("wrong-bundle", "MakeProject", False), ("linked-bundle", "com.makeproject.app", True)):
            signatures[case] = sign(archive(case, identifier, linked))

        config = fixture / "tls.conf"
        config.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n[dn]\nCN=localhost\n[ext]\nsubjectAltName=DNS:localhost\nbasicConstraints=critical,CA:TRUE\nkeyUsage=critical,digitalSignature,keyEncipherment,keyCertSign\nextendedKeyUsage=serverAuth\n")
        secret_command(["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-sha256", "-days", "1",
                        "-config", str(config), "-keyout", str(fixture / "tls-key.pem"), "-out", str(fixture / "tls-cert.pem")])

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                name = self.path.removeprefix("/lab/")
                if name == "none.json":
                    self.send_response(204)
                    self.end_headers()
                    return
                path = fixture / name
                allowed = {"invalid-json.json", *(f"{case}.json" for case in signatures), *(f"{case}.app.tar.gz" for case in signatures)}
                if not self.path.startswith("/lab/") or name not in allowed or not path.is_file():
                    self.send_error(404)
                    return
                data = path.read_bytes()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Content-Type", "application/json" if name.endswith(".json") else "application/octet-stream")
                self.end_headers()
                self.wfile.write(data)

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(fixture / "tls-cert.pem", fixture / "tls-key.pem")
        server.socket = context.wrap_socket(server.socket, server_side=True)
        base = f"https://localhost:{server.server_port}/"
        target = "darwin-aarch64" if os.uname().machine == "arm64" else "darwin-x86_64"
        for name, signature in signatures.items():
            (fixture / f"{name}.json").write_text(json.dumps({
                "version": "9.0.1" if name == "wrong-version" else "9.0.0",
                "notes": "Disposable integration fixture", "pub_date": "2026-12-03T00:00:00Z",
                "platforms": {target: {"url": f"{base}lab/{name}.app.tar.gz", "signature": signature}},
            }))
        (fixture / "invalid-json.json").write_text("not JSON")
        (fixture / "fixture.json").write_text(json.dumps({"base": base}))
        environment["MAKEPROJECT_SIGNED_UPDATE_FIXTURE"] = str(fixture)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = subprocess.run([
                "cargo", "test", "--locked", "--offline", "--manifest-path", "src-tauri/Cargo.toml", "--lib",
                "updater::tests::signed_https_fixture_verifies_installs_and_rejects_tampering", "--", "--ignored", "--exact", "--nocapture",
            ], cwd=ROOT, env=environment, capture_output=True, text=True, timeout=240)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.with_suffix(".log").write_text(result.stdout + result.stderr)
        if result.returncode:
            print(f"Updater integration failed; diagnostic log: {args.report.with_suffix('.log')}")
            return result.returncode
        report = json.loads((fixture / "result.json").read_text())
        report["fixture_keys_removed_on_exit"] = True
        args.report.write_text(json.dumps(report, indent=4) + "\n")
        print(f"Signed HTTPS updater integration passed: {args.report}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
