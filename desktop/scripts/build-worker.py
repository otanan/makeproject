"""Bundle the project engine worker using this interpreter's PyInstaller installation."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
artifacts = root / '_AI'
artifacts.mkdir(exist_ok=True)
environment = dict(os.environ, PYINSTALLER_CONFIG_DIR=str(artifacts / 'pyinstaller-cache'))
subprocess.run([
    sys.executable, '-m', 'PyInstaller', '--noconfirm', '--clean', '--onedir',
    '--name', 'makeproject-prototype-worker', '--paths', str(root / 'backend/vendor'),
    '--paths', str(root / 'backend'), '--hidden-import', 'makeproject.refactoring',
    '--hidden-import', 'makeproject.preview', '--hidden-import', 'service',
    '--hidden-import', 'engine_adapter', '--hidden-import', 'management',
    '--hidden-import', 'reference_updates',
    '--hidden-import', 'legacy_migration', '--hidden-import', 'output_jobs', '--hidden-import', 'storage_locations',
    '--hidden-import', 'assets', '--hidden-import', 'media_preview', '--hidden-import', 'history_restore',
    '--distpath', str(artifacts / 'worker-dist'), '--workpath', str(artifacts / 'worker-build'),
    '--specpath', str(artifacts), str(root / 'backend/worker.py'),
], cwd=root, env=environment, check=True)
source = artifacts / 'worker-dist/makeproject-prototype-worker'
destination = root / 'src-tauri/resources/worker'
if destination.exists():
    shutil.rmtree(destination)
shutil.copytree(source, destination, symlinks=True)
subprocess.run([sys.executable, str(root / 'scripts/build-media.py')], cwd=root, check=True)
print(f'Worker bundled at {destination}')
