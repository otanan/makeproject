"""Copy the local macOS build into the review artifacts and ad-hoc sign it."""
from pathlib import Path
import json
import plistlib
import shutil
import subprocess
from bundle_compatibility import inspect_bundle

root = Path(__file__).resolve().parents[1]
source = root / 'src-tauri/target/release/bundle/macos/MakeProject.app'
destination = root / '_AI/build/MakeProject.app'
compatibility = inspect_bundle(source)
if destination.exists():
    shutil.rmtree(destination)
destination.parent.mkdir(parents=True, exist_ok=True)
subprocess.run(['ditto', str(source), str(destination)], check=True)
subprocess.run(['codesign', '--force', '--deep', '--sign', '-', '--identifier', 'com.makeproject.app', str(destination)], check=True)
subprocess.run(['codesign', '--verify', '--deep', '--strict', '--verbose=2', str(destination)], check=True)
with (destination / 'Contents/Info.plist').open('rb') as stream:
    info = plistlib.load(stream)
assert info['CFBundleIdentifier'] == 'com.makeproject.app'
assert (destination / 'Contents/Resources/worker/makeproject-prototype-worker').is_file()
print(json.dumps({'app': str(destination), 'identifier': info['CFBundleIdentifier'], 'version': info['CFBundleShortVersionString']}))

(destination.parent / 'bundle-compatibility.json').write_text(json.dumps(compatibility, indent=4) + '\n')
