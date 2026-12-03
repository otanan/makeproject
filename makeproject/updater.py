"""
GitHub auto-updater for MakeProject.
Checks for updates, downloads release assets, and replaces the app bundle.
"""

import os
import sys
import shutil
import tempfile
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple, Callable
from packaging import version
import requests

from PyQt6.QtCore import QThread, pyqtSignal, QObject

from . import __version__
from .library import UPDATES_DIR, ensure_directories

# GitHub repository info
GITHUB_REPO = "otanan/makeproject"
GITHUB_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"


@dataclass(frozen=True)
class UpdateInfo:
    """An installable release and the notes shown before downloading it."""

    version: str
    download_url: str
    release_notes: str = ""
    release_url: str = ""
    published_at: str = ""


class UpdateChecker(QThread):
    """Background thread to check for updates."""
    
    update_available = pyqtSignal(object)  # UpdateInfo
    no_update = pyqtSignal()
    error = pyqtSignal(str)
    
    def run(self):
        try:
            result = check_for_update()
            if result:
                self.update_available.emit(result)
            else:
                self.no_update.emit()
        except Exception as e:
            self.error.emit(str(e))


class UpdateDownloader(QThread):
    """Background thread to download and install updates."""
    
    progress = pyqtSignal(int)  # 0-100
    finished = pyqtSignal(bool, str)  # success, message
    status = pyqtSignal(str)  # status message
    
    def __init__(self, download_url: str, parent=None):
        super().__init__(parent)
        self.download_url = download_url
    
    def run(self):
        try:
            # Check if app is in writable location
            app_path = get_app_path()
            if app_path is None:
                self.finished.emit(False, "Updates can only be installed by the packaged app.")
                return
            if not is_writable_location(app_path):
                self.finished.emit(False, 
                    "Cannot update: App is in a protected location.\n"
                    "Please move the app to ~/Applications for automatic updates.")
                return
            
            self.status.emit("Downloading update...")
            
            # Download the update
            ensure_directories()
            zip_path = UPDATES_DIR / "update.zip"
            
            with requests.get(self.download_url, stream=True, timeout=(10, 30)) as response:
                response.raise_for_status()
                total_size = int(response.headers.get('content-length', 0))
                downloaded = 0
                with open(zip_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=256 * 1024):
                        if self.isInterruptionRequested():
                            self.finished.emit(False, "Update cancelled.")
                            return
                        f.write(chunk)
                        downloaded += len(chunk)
                        if total_size:
                            self.progress.emit(min(50, int(downloaded * 50 / total_size)))
            
            self.status.emit("Extracting update...")
            self.progress.emit(60)
            
            # Extract the zip with ditto to preserve symlinks inside the app bundle.
            extract_path = UPDATES_DIR / "extracted"
            if extract_path.exists():
                shutil.rmtree(extract_path)
            extract_zip_with_ditto(zip_path, extract_path)
            
            self.progress.emit(80)
            
            # Find the .app in the extracted content
            new_app_path = find_app_in_directory(extract_path)
            if not new_app_path:
                self.finished.emit(False, "Update package does not contain a valid app.")
                return
            if self.isInterruptionRequested():
                self.finished.emit(False, "Update cancelled.")
                return
            
            self.status.emit("Installing update...")
            self.progress.emit(90)
            
            # Replace the current app
            if app_path:
                success, message = replace_app(app_path, new_app_path)
                if success:
                    self.progress.emit(100)
                    self.status.emit("Update installed. Relaunching...")
                self.finished.emit(success, message)
            else:
                self.finished.emit(False, "Could not determine app location.")
                
        except requests.RequestException as e:
            self.finished.emit(False, f"Download failed: {str(e)}")
        except Exception as e:
            self.finished.emit(False, f"Update failed: {str(e)}")


def get_current_version() -> str:
    """Get the current app version."""
    return __version__


def parse_version(version_str: str) -> version.Version:
    """Parse a version string, handling 'v' prefix."""
    clean = version_str.lstrip('vV')
    return version.parse(clean)


def _release_text(data: dict, key: str) -> str:
    """Optional GitHub metadata must not prevent an otherwise valid update."""
    value = data.get(key)
    return value if isinstance(value, str) else ""


def check_for_update() -> Optional[UpdateInfo]:
    """
    Check GitHub for a newer version.
    Return an installable release with its notes, or None when already current.
    """
    headers = {'Accept': 'application/vnd.github.v3+json'}
    with requests.get(GITHUB_API_URL, headers=headers, timeout=10) as response:
        response.raise_for_status()
        data = response.json()
    tag_name = data.get('tag_name', '')
    if not tag_name or parse_version(tag_name) <= parse_version(get_current_version()):
        return None
    for asset in data.get('assets', []):
        url = asset.get('browser_download_url')
        if asset.get('name', '').lower() == 'makeproject.zip' and url:
            return UpdateInfo(
                version=tag_name,
                download_url=url,
                release_notes=_release_text(data, "body"),
                release_url=_release_text(data, "html_url"),
                published_at=_release_text(data, "published_at"),
            )
    # GitHub's zipball is source code, not an installable application.
    raise RuntimeError("This release does not include MakeProject.zip.")


def get_app_path() -> Optional[Path]:
    """Get the path to the current app bundle."""
    if hasattr(sys, 'frozen'):
        # Running as PyInstaller bundle
        exe_path = Path(sys.executable)
        # Navigate up to find .app
        current = exe_path
        while current.parent != current:
            if current.suffix == '.app':
                return current
            current = current.parent
    
    # Development mode - return None
    return None


def is_writable_location(app_path: Path) -> bool:
    """Check if the app location is writable."""
    try:
        # Check if we can write to the parent directory
        with tempfile.TemporaryFile(dir=app_path.parent):
            pass
        return True
    except (PermissionError, OSError):
        return False


def find_app_in_directory(directory: Path) -> Optional[Path]:
    """Find a .app bundle in the given directory (recursive)."""
    for item in directory.rglob('*.app'):
        if (item / "Contents" / "Info.plist").is_file() and (item / "Contents" / "MacOS").is_dir():
            return item
    return None


def extract_zip_with_ditto(zip_path: Path, extract_path: Path) -> None:
    """Extract a zip file using ditto so symlinks are preserved."""
    extract_path.mkdir(parents=True, exist_ok=True)
    try:
        subprocess.run(
            ["ditto", "-x", "-k", str(zip_path), str(extract_path)],
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.strip() if exc.stderr else "Unknown error"
        raise RuntimeError(f"Failed to extract update: {stderr}") from exc


def replace_app(old_app: Path, new_app: Path) -> Tuple[bool, str]:
    """Replace the old app with the new one."""
    staging_dir = None
    backup_path = None
    original_moved = False
    installed = False
    restored = False
    try:
        # Complete the potentially failing cross-volume copy before moving the
        # installed app. The final renames happen on the same filesystem.
        staging_dir = Path(tempfile.mkdtemp(prefix=".makeproject-update-", dir=old_app.parent))
        staged_app = staging_dir / old_app.name
        backup_path = staging_dir / "previous.app"
        shutil.copytree(new_app, staged_app, symlinks=True)
        old_app.rename(backup_path)
        original_moved = True
        staged_app.rename(old_app)
        installed = True
        return True, "Update installed successfully."
    except Exception as e:
        if original_moved and backup_path.exists() and not old_app.exists():
            try:
                backup_path.rename(old_app)
                restored = True
            except OSError as restore_error:
                return False, f"Update failed: {e}. Restore the original app from {backup_path}: {restore_error}"
        return False, f"Failed to replace app: {str(e)}"
    finally:
        if staging_dir is not None and (not original_moved or installed or restored):
            shutil.rmtree(staging_dir, ignore_errors=True)


def relaunch_app(app_path: Path) -> bool:
    """Relaunch the application."""
    try:
        # Use open command on macOS
        subprocess.Popen(['open', '-n', str(app_path)], start_new_session=True)
        return True
    except Exception:
        return False  # Failed to relaunch, user can do it manually


def cleanup_updates():
    """Clean up any leftover update files."""
    try:
        if UPDATES_DIR.exists():
            for item in UPDATES_DIR.iterdir():
                if item.is_file():
                    item.unlink()
                elif item.is_dir():
                    shutil.rmtree(item)
    except Exception:
        pass  # Cleanup failures are non-critical
