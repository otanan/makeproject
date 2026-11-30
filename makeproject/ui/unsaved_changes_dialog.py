"""
Unsaved changes dialog for MakeProject.
"""

from enum import Enum

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QLabel,
    QPushButton,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from .dialog_utils import style_default_dialog_button, style_dialog_message
from .title_bar import DialogTitleBar


class UnsavedChangesDialog(QDialog):
    """Prompt the user when there are unsaved changes on quit."""

    class Choice(str, Enum):
        SAVE = "save"
        DISCARD = "discard"
        CANCEL = "cancel"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        self.setMinimumWidth(420)
        self.setWindowTitle("Unsaved changes")
        self._choice = self.Choice.CANCEL

        # Container widget that will receive QDialog styling
        container = QWidget()
        container.setObjectName("dialogContainer")

        # Create custom title bar
        title_bar = DialogTitleBar("Unsaved changes", container)
        title_bar.close_clicked.connect(self.reject)

        title = QLabel("You have unsaved changes.")
        style_dialog_message(title)

        subtitle = QLabel("Do you want to save your changes before quitting?")
        subtitle.setWordWrap(True)
        subtitle.setProperty("class", "muted")

        self.save_button = QPushButton("Save all")
        self.discard_button = QPushButton("Quit without saving")
        self.cancel_button = QPushButton("Cancel")

        self.discard_button.setProperty("class", "dangerButton")
        style_default_dialog_button(self.cancel_button)

        self.save_button.clicked.connect(self._on_save)
        self.discard_button.clicked.connect(self._on_discard)
        self.cancel_button.clicked.connect(self.reject)

        button_row = QHBoxLayout()
        button_row.addStretch(1)
        button_row.addWidget(self.save_button)
        button_row.addWidget(self.discard_button)
        button_row.addWidget(self.cancel_button)

        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)
        container_layout.addWidget(title_bar)

        content = QVBoxLayout()
        content.setContentsMargins(20, 20, 20, 18)
        content.setSpacing(12)
        content.addWidget(title)
        content.addWidget(subtitle)
        content.addSpacing(6)
        content.addLayout(button_row)

        container_layout.addLayout(content)

        # Dialog layout contains only the container
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(container)
        self.cancel_button.setFocus()

    def _on_save(self):
        self._choice = self.Choice.SAVE
        self.accept()

    def _on_discard(self):
        self._choice = self.Choice.DISCARD
        self.accept()

    @property
    def choice(self) -> "UnsavedChangesDialog.Choice":
        return self._choice
