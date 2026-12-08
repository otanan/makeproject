"""Build the small macOS media decoder without a GUI or extra runtime package."""
from pathlib import Path
import os
import platform
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
if sys.platform != 'darwin':
    raise SystemExit('The media helper currently targets macOS.')
output = root / '_AI/media-helper/makeproject-media-preview'
output.parent.mkdir(parents=True, exist_ok=True)
cache = root / '_AI/swift-module-cache'
cache.mkdir(parents=True, exist_ok=True)
subprocess.run([
    'xcrun', 'swiftc', '-O', '-target', f'{platform.machine()}-apple-macos11.0', '-module-cache-path', str(cache),
    str(root / 'backend/native_media.swift'), '-o', str(output),
], cwd=root, check=True, env=dict(os.environ))
destination = root / 'src-tauri/resources/worker/makeproject-media-preview'
destination.parent.mkdir(parents=True, exist_ok=True)
shutil.copy2(output, destination)
print(f'Media helper bundled at {destination}')
