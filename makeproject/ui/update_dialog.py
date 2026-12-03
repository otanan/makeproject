"""
Update dialog UI for MakeProject.
"""

from datetime import date

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QLabel,
    QHBoxLayout,
    QVBoxLayout,
    QProgressBar,
    QPushButton,
    QSizeGrip,
    QWidget,
)

from .. import __version__
from .dialog_utils import style_default_dialog_button, style_dialog_message
from .release_notes_view import ReleaseNotesBrowser
from .title_bar import DialogTitleBar

class UpdateDialog(QDialog):
    """Update prompt dialog that hosts progress and status updates."""

    update_requested = pyqtSignal()

    def __init__(self, version: str, parent=None, *, release_notes: str = "",
                 current_version: str = "", published_at: str = ""):
        super().__init__(parent)
        release_notes = release_notes if isinstance(release_notes, str) else ""
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        self.setMinimumSize(460, 250)
        self.setWindowTitle("Update available")

        self._is_updating = False

        # Container widget that will receive QDialog styling
        container = QWidget()
        container.setObjectName("dialogContainer")

        # Create custom title bar
        title_bar = DialogTitleBar("Update available", container)
        title_bar.close_clicked.connect(self.reject)

        self.message_label = QLabel(f"MakeProject {version.lstrip('vV')} is available")
        style_dialog_message(self.message_label)

        metadata = f"Installed version {current_version or __version__}"
        try:
            released = date.fromisoformat(published_at[:10])
        except (ValueError, TypeError):
            released = None
        if released is not None:
            metadata += f" · Released {released.isoformat()}"
        self.version_label = QLabel(metadata)
        self.version_label.setTextFormat(Qt.TextFormat.PlainText)
        self.version_label.setProperty("class", "muted")
        self.version_label.setWordWrap(True)

        notes_heading = QLabel("What’s new")
        notes_heading.setProperty("class", "panelHeader")
        self.notes_browser = ReleaseNotesBrowser()
        self.notes_browser.setMinimumHeight(180)
        self.notes_browser.set_notes(release_notes or "No release notes were provided for this version.")
        self.notes_browser.setVisible(bool(release_notes.strip()))
        self.notes_placeholder = QLabel("No release notes were provided for this version.")
        self.notes_placeholder.setProperty("class", "muted")
        self.notes_placeholder.setWordWrap(True)
        self.notes_placeholder.setVisible(not release_notes.strip())

        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setVisible(False)

        self.status_label = QLabel("")
        self.status_label.setProperty("class", "muted")
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setWordWrap(True)
        self.status_label.setVisible(False)

        progress_layout = QHBoxLayout()
        progress_layout.addWidget(self.progress_bar)
        progress_layout.addWidget(self.status_label, 1)

        self.update_button = QPushButton("Update")
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setProperty("class", "cancelButton")
        style_default_dialog_button(self.update_button)

        buttons_layout = QHBoxLayout()
        buttons_layout.addStretch(1)
        buttons_layout.addWidget(self.update_button)
        buttons_layout.addWidget(self.cancel_button)
        buttons_layout.addWidget(QSizeGrip(self), 0, Qt.AlignmentFlag.AlignBottom)

        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)
        container_layout.addWidget(title_bar)

        # Content area with margins
        content = QVBoxLayout()
        content.setContentsMargins(20, 20, 20, 18)
        content.setSpacing(12)
        content.addWidget(self.message_label)
        content.addWidget(self.version_label)
        content.addWidget(notes_heading)
        content.addWidget(self.notes_browser, 1)
        content.addWidget(self.notes_placeholder)
        content.addLayout(progress_layout)
        content.addSpacing(6)
        content.addLayout(buttons_layout)

        container_layout.addLayout(content)

        # Dialog layout contains only the container
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(container)

        self.update_button.clicked.connect(self._on_update_clicked)
        self.cancel_button.clicked.connect(self.reject)
        self.update_button.setFocus()
        self.resize(620, 540 if release_notes.strip() else 290)

    def _on_update_clicked(self):
        if self._is_updating:
            return
        self._is_updating = True
        self.update_button.setEnabled(False)
        self.cancel_button.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.status_label.setVisible(True)
        self.set_status("Starting update...")
        self.layout().activate()
        self.update_requested.emit()

    def set_status(self, message: str):
        self.status_label.setText(message)

    def reject(self):
        # Escape and the title-bar close button must obey the disabled Cancel.
        if not self._is_updating:
            super().reject()

    def set_progress(self, value: int):
        self.progress_bar.setValue(value)

    def mark_finished(self, success: bool, message: str):
        self._is_updating = False
        if success:
            self.update_button.setEnabled(False)
            self.set_status(message)
        else:
            self.update_button.setEnabled(True)
            self.set_status(message)
        self.cancel_button.setEnabled(True)
        self.cancel_button.setText("Close")
