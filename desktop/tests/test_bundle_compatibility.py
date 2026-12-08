import importlib.util
from pathlib import Path
import plistlib
import struct
import tempfile
import unittest


SPEC = importlib.util.spec_from_file_location("bundle_compatibility", Path(__file__).resolve().parents[1] / "scripts/bundle_compatibility.py")
compatibility = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compatibility)


def binary(minimum=11, cpu=compatibility.ARM64):
    return struct.pack("<IIIIIIII", 0xFEEDFACF, cpu, 0, 2, 1, 24, 0, 0) + struct.pack("<IIIIII", 0x32, 24, 1, minimum << 16, 11 << 16, 0)


class BundleCompatibilityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Path(self.temp.name) / "MakeProject.app"
        self.app.mkdir()
        self.write("Contents/Info.plist", plistlib.dumps({"CFBundleIdentifier": "com.makeproject.app", "CFBundleShortVersionString": "3.0.0", "CFBundleExecutable": "makeproject", "LSMinimumSystemVersion": "11.0"}))
        self.write("Contents/MacOS/makeproject", binary())
        self.write("Contents/Resources/worker/makeproject-prototype-worker", binary())

    def write(self, relative, value):
        target = self.app / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(value)
        return target

    def test_all_native_dependencies_must_keep_legacy_baseline(self):
        self.write("Contents/Resources/worker/_internal/Python", binary())
        result = compatibility.inspect_bundle(self.app, "3.0.0")
        self.assertEqual(len(result["native_components"]), 3)
        self.write("Contents/Resources/worker/_internal/Python", binary(minimum=26))
        with self.assertRaisesRegex(ValueError, "_internal/Python"):
            compatibility.inspect_bundle(self.app, "3.0.0")

    def test_extension_architecture_and_missing_load_commands_fail(self):
        self.write("Contents/Resources/worker/_internal/extension.so", binary(cpu=0x01000007))
        with self.assertRaisesRegex(ValueError, "extension.so"):
            compatibility.inspect_bundle(self.app)
        self.write("Contents/Resources/worker/_internal/extension.so", struct.pack("<IIIIIIII", 0xFEEDFACF, compatibility.ARM64, 0, 2, 0, 0, 0, 0))
        with self.assertRaisesRegex(ValueError, "no minimum macOS"):
            compatibility.inspect_bundle(self.app)

    def test_version_and_symlinks_fail_closed(self):
        with self.assertRaisesRegex(ValueError, "version"):
            compatibility.inspect_bundle(self.app, "3.0.1")
        (self.app / "Alias").symlink_to("Contents")
        with self.assertRaisesRegex(ValueError, "symbolic links"):
            compatibility.inspect_bundle(self.app)


if __name__ == "__main__":
    unittest.main()
