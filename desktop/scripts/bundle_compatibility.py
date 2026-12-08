"""Validate every shipped Mach-O slice before offering a legacy-compatible update.

The old updater does not filter by OS or CPU. The stable ZIP must therefore keep
the supported baseline of the public 2.3.5 release: Apple Silicon, macOS 11.
Checking only the host/worker executable misses a newer bundled Python runtime.
"""
from pathlib import Path
import plistlib
import struct


ARM64 = 0x0100000C
BASELINE = (11, 0, 0)
MAGICS = {b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xce",
          b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"}


def version(value):
    return value >> 16, (value >> 8) & 255, value & 255


def macho_slices(path):
    """Return CPU/minimum-OS pairs without loading or executing the binary."""
    with Path(path).open("rb") as stream:
        head = stream.read(4096)
        if head[:4] not in MAGICS:
            return []
        offsets = [0]
        if head[:4] in {b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca", b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"}:
            order = ">" if head[0] == 0xCA else "<"
            wide = head[:4] in {b"\xca\xfe\xba\xbf", b"\xbf\xba\xfe\xca"}
            count = struct.unpack_from(order + "I", head, 4)[0]
            stride = 32 if wide else 20
            if not 1 <= count <= 16 or len(head) < 8 + stride * count:
                raise ValueError(f"Invalid universal Mach-O header: {path}")
            offsets = [struct.unpack_from(order + ("Q" if wide else "I"), head, 16 + i * stride)[0] for i in range(count)]
        result = []
        for offset in offsets:
            stream.seek(offset)
            header = stream.read(32)
            magic = header[:4]
            if magic not in {b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xfe\xed\xfa\xce"}:
                raise ValueError(f"Invalid Mach-O slice: {path}")
            order = "<" if magic[0] in (0xCF, 0xCE) else ">"
            header_size = 32 if magic in {b"\xcf\xfa\xed\xfe", b"\xfe\xed\xfa\xcf"} else 28
            cpu, count, size = (struct.unpack_from(order + "I", header, n)[0] for n in (4, 16, 20))
            if size > 16 * 1024 * 1024 or count > 100000:
                raise ValueError(f"Invalid Mach-O load commands: {path}")
            stream.seek(offset + header_size)
            commands = stream.read(size)
            cursor = 0
            minimum = None
            for _ in range(count):
                if cursor + 8 > len(commands):
                    raise ValueError(f"Truncated Mach-O load commands: {path}")
                command, length = struct.unpack_from(order + "II", commands, cursor)
                if length < 8 or cursor + length > len(commands):
                    raise ValueError(f"Invalid Mach-O command length: {path}")
                if command == 0x32 and length >= 24:
                    platform, value = struct.unpack_from(order + "II", commands, cursor + 8)
                    if platform != 1:
                        raise ValueError(f"Non-macOS native library in app: {path}")
                    minimum = version(value)
                elif command == 0x24 and length >= 16:
                    minimum = version(struct.unpack_from(order + "I", commands, cursor + 8)[0])
                cursor += length
            if minimum is None:
                raise ValueError(f"Mach-O binary has no minimum macOS declaration: {path}")
            result.append({"cpu": cpu, "minimum_macos": minimum})
        return result


def inspect_bundle(app, expected_version=None):
    app = Path(app)
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    if app.name != "MakeProject.app" or info.get("CFBundleIdentifier") != "com.makeproject.app":
        raise ValueError("Expected the production MakeProject.app bundle.")
    if expected_version is not None and info.get("CFBundleShortVersionString") != expected_version:
        raise ValueError("Bundle version does not match the proposed release.")
    if info.get("LSMinimumSystemVersion") != "11.0":
        raise ValueError("Declare the macOS 11.0 legacy baseline in the app metadata.")
    native = []
    for path in sorted(app.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Updater archives require regular files, not symbolic links: {path.relative_to(app)}")
        if not path.is_file():
            continue
        slices = macho_slices(path)
        if not slices:
            continue
        arm = [entry for entry in slices if entry["cpu"] == ARM64]
        relative = str(path.relative_to(app))
        if not arm or any(entry["minimum_macos"] > BASELINE for entry in arm):
            raise ValueError(f"Native component is incompatible with Apple Silicon/macOS 11: {relative}: {slices}")
        native.append({"path": relative, "slices": slices})
    required = {"Contents/MacOS/" + info.get("CFBundleExecutable", ""),
                "Contents/Resources/worker/makeproject-prototype-worker"}
    if not required.issubset({entry["path"] for entry in native}):
        raise ValueError("The app or Python worker executable is missing.")
    return {"version": info["CFBundleShortVersionString"], "target": "darwin-aarch64",
            "minimum_macos": "11.0", "native_components": native,
            "all_native_components_compatible": True}
