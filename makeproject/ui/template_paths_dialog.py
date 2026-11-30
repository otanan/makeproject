"""
Template path configuration dialog for MakeProject.
"""

from pathlib import Path

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QDialog,
    QLineEdit,
    QLabel,
    QPushButton,
    QHBoxLayout,
    QVBoxLayout,
    QFormLayout,
    QDialogButtonBox,
    QFileDialog,
    QCheckBox,
    QSizePolicy,
    QStackedWidget,
    QWidget,
    QSpinBox,
    QComboBox,
    QSizeGrip,
)

from .dialog_utils import style_default_dialog_button, style_settings_form
from .editors import CodeEditor
from .panels import SegmentedControl
from .title_bar import DialogTitleBar
from ..highlighter import PythonHighlighter
from ..styles import get_code_font
from ..appearance import APPEARANCE_MODES, resolve_dark_mode
from .. import library


class TemplatePathsDialog(QDialog):
    """Dialog for configuring MakeProject settings."""

    ui_font_size_changed = pyqtSignal(int)
    editor_font_size_changed = pyqtSignal(int)
    dark_mode_changed = pyqtSignal(bool)
    appearance_mode_changed = pyqtSignal(str)

    def __init__(
        self,
        project_path: Path,
        file_path: Path,
        custom_tokens_path: Path,
        project_generation_path: Path,
        default_project_path: Path,
        default_file_path: Path,
        default_custom_tokens_path: Path,
        default_project_generation_path: Path,
        python_interpreter_path: Path,
        default_python_interpreter_path: Path,
        python_preamble: str,
        ui_font_size: int,
        editor_font_size: int,
        dark_mode: bool = True,
        parent=None,
        appearance_mode: str | None = None,
    ):
        super().__init__(parent)
        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Dialog)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setModal(True)
        self.setMinimumSize(680, 460)
        screen = parent.screen() if parent is not None else self.screen()
        available = screen.availableGeometry() if screen is not None else None
        width, height = 1064, 700
        if available is not None:
            width = min(width, max(self.minimumWidth(), available.width() - 40))
            height = min(height, max(self.minimumHeight(), available.height() - 40))
        self.resize(width, height)
        self.setWindowTitle("Settings")

        self._initial_ui_font_size = ui_font_size
        self._initial_editor_font_size = editor_font_size
        self._initial_dark_mode = dark_mode
        if appearance_mode not in APPEARANCE_MODES:
            appearance_mode = "dark" if dark_mode else "light"
        self._initial_appearance_mode = appearance_mode
        self._resolved_dark_mode = dark_mode

        self._project_input = QLineEdit()
        self._project_input.setText(str(project_path))
        self._project_input.setPlaceholderText(str(default_project_path))
        self._project_input.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            self._project_input.sizePolicy().verticalPolicy(),
        )

        self._file_input = QLineEdit()
        self._file_input.setText(str(file_path))
        self._file_input.setPlaceholderText(str(default_file_path))
        self._file_input.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            self._file_input.sizePolicy().verticalPolicy(),
        )

        self._custom_tokens_input = QLineEdit()
        self._custom_tokens_input.setText(str(custom_tokens_path))
        self._custom_tokens_input.setPlaceholderText(str(default_custom_tokens_path))
        self._custom_tokens_input.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            self._custom_tokens_input.sizePolicy().verticalPolicy(),
        )

        self._generation_input = QLineEdit()
        self._generation_input.setText(str(project_generation_path))
        self._generation_input.setPlaceholderText(str(default_project_generation_path))
        self._generation_input.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            self._generation_input.sizePolicy().verticalPolicy(),
        )

        project_browse = QPushButton("Browse…")
        project_browse.clicked.connect(lambda: self._browse_folder(self._project_input))

        file_browse = QPushButton("Browse…")
        file_browse.clicked.connect(lambda: self._browse_folder(self._file_input))

        tokens_browse = QPushButton("Browse…")
        tokens_browse.clicked.connect(
            lambda: self._browse_file(self._custom_tokens_input)
        )

        generation_browse = QPushButton("Browse…")
        generation_browse.clicked.connect(
            lambda: self._browse_folder(self._generation_input)
        )

        project_row = QHBoxLayout()
        project_row.addWidget(self._project_input, 1)
        project_row.addWidget(project_browse)

        file_row = QHBoxLayout()
        file_row.addWidget(self._file_input, 1)
        file_row.addWidget(file_browse)

        tokens_row = QHBoxLayout()
        tokens_row.addWidget(self._custom_tokens_input, 1)
        tokens_row.addWidget(tokens_browse)

        generation_row = QHBoxLayout()
        generation_row.addWidget(self._generation_input, 1)
        generation_row.addWidget(generation_browse)

        form = QFormLayout()
        form.addRow("Project templates", project_row)
        form.addRow("File templates", file_row)
        form.addRow("Custom tokens", tokens_row)
        form.addRow("Generate projects in", generation_row)
        style_settings_form(form)

        hint = QLabel("Leave a path blank to use the default location.")
        hint.setWordWrap(True)
        hint.setProperty("class", "muted")

        self._move_checkbox = QCheckBox(
            "Move existing templates and tokens to the new locations"
        )
        self._move_checkbox.setChecked(True)

        template_page = QWidget()
        template_page.setObjectName("settingsPage")
        template_layout = QVBoxLayout(template_page)
        template_layout.setContentsMargins(0, 0, 0, 0)
        template_layout.setSpacing(12)
        template_layout.addLayout(form)
        template_layout.addWidget(hint)
        template_layout.addWidget(self._move_checkbox)
        template_layout.addStretch(1)

        self._python_interpreter_input = QLineEdit()
        self._python_interpreter_input.setText(str(python_interpreter_path))
        self._python_interpreter_input.setPlaceholderText(
            str(default_python_interpreter_path)
        )
        self._python_interpreter_input.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            self._python_interpreter_input.sizePolicy().verticalPolicy(),
        )

        python_browse = QPushButton("Browse…")
        python_browse.clicked.connect(
            lambda: self._browse_python_interpreter(self._python_interpreter_input)
        )

        python_row = QHBoxLayout()
        python_row.addWidget(self._python_interpreter_input, 1)
        python_row.addWidget(python_browse)

        python_form = QFormLayout()
        python_form.addRow("Python interpreter", python_row)
        style_settings_form(python_form)

        python_hint = QLabel("Leave blank to use the app's Python interpreter.")
        python_hint.setWordWrap(True)
        python_hint.setProperty("class", "muted")

        preamble_label = QLabel("Python preamble")
        self._python_preamble_editor = CodeEditor(
            indent_size=4,
            placeholder=("""# Runs before every Python token
# Example:
y = 3
def f(x):
    return x + y
    
# Then writing "{mp.py:f(2)}" in a template will replace the token with "5".
"""

            ),
            highlighter_cls=PythonHighlighter,
            dark_mode=dark_mode,
        )
        self._python_preamble_editor.setObjectName("settingsPreamble")
        self._python_preamble_editor.set_dark_mode(dark_mode)
        self._python_preamble_editor.setFont(get_code_font(editor_font_size))
        self._python_preamble_editor.setPlainText(python_preamble or "")
        self._python_preamble_editor.setMinimumHeight(180)

        preamble_hint = QLabel(
            "Runs before every Python expression or block during generation."
        )
        preamble_hint.setWordWrap(True)
        preamble_hint.setProperty("class", "muted")

        python_page = QWidget()
        python_page.setObjectName("settingsPage")
        python_layout = QVBoxLayout(python_page)
        python_layout.setContentsMargins(0, 0, 0, 0)
        python_layout.setSpacing(12)
        python_layout.addLayout(python_form)
        python_layout.addWidget(python_hint)
        python_layout.addWidget(preamble_label)
        python_layout.addWidget(self._python_preamble_editor, 1)
        python_layout.addWidget(preamble_hint)

        # --- General Page ---
        self._appearance_combo = QComboBox()
        self._appearance_combo.addItem("System", "system")
        self._appearance_combo.addItem("Light", "light")
        self._appearance_combo.addItem("Dark", "dark")
        self._appearance_combo.setCurrentIndex(self._appearance_combo.findData(appearance_mode))
        self._appearance_combo.setToolTip("System follows your Mac's current light or dark appearance.")
        self._appearance_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self._appearance_combo.currentIndexChanged.connect(self._on_appearance_changed)

        self._ui_font_size_spinbox = QSpinBox()
        self._ui_font_size_spinbox.setRange(8, 36)
        self._ui_font_size_spinbox.setValue(ui_font_size)
        self._ui_font_size_spinbox.setSuffix(" pt")
        self._ui_font_size_spinbox.setToolTip("Font size for UI elements like labels, buttons, and lists")
        self._ui_font_size_spinbox.valueChanged.connect(self._on_ui_font_size_changed)

        self._editor_font_size_spinbox = QSpinBox()
        self._editor_font_size_spinbox.setRange(8, 36)
        self._editor_font_size_spinbox.setValue(editor_font_size)
        self._editor_font_size_spinbox.setSuffix(" pt")
        self._editor_font_size_spinbox.setToolTip("Font size for YAML and file template editors")
        self._editor_font_size_spinbox.valueChanged.connect(self._on_editor_font_size_changed)

        general_form = QFormLayout()
        general_form.addRow("Appearance", self._appearance_combo)
        general_form.addRow("Interface font size", self._ui_font_size_spinbox)
        general_form.addRow("Editor font size", self._editor_font_size_spinbox)
        style_settings_form(general_form)
        general_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)

        ui_hint = QLabel(
            "Interface size adjusts labels, buttons, and file trees."
        )
        ui_hint.setWordWrap(True)
        ui_hint.setProperty("class", "muted")

        editor_hint = QLabel(
            "Editor size adjusts source text and previews."
        )
        editor_hint.setWordWrap(True)
        editor_hint.setProperty("class", "muted")

        shortcut_label = QLabel(
            "Use ⌘+ and ⌘− to adjust editor size while you work."
        )
        shortcut_label.setWordWrap(True)
        shortcut_label.setProperty("class", "muted")

        general_page = QWidget()
        general_page.setObjectName("settingsPage")
        general_layout = QVBoxLayout(general_page)
        general_layout.setContentsMargins(0, 0, 0, 0)
        general_layout.setSpacing(12)
        general_layout.addLayout(general_form)
        general_layout.addWidget(ui_hint)
        general_layout.addWidget(editor_hint)
        general_layout.addSpacing(12)
        general_layout.addWidget(shortcut_label)
        general_layout.addStretch(1)

        tabs = SegmentedControl(["General", "Template locations", "Python"])
        self._tabs = tabs

        stacked = QStackedWidget()
        stacked.addWidget(general_page)
        stacked.addWidget(template_page)
        stacked.addWidget(python_page)
        self._stacked = stacked
        tabs.index_changed.connect(stacked.setCurrentIndex)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button:
            ok_button.setText("Done")
        for button in (project_browse, file_browse, tokens_browse, generation_browse, python_browse):
            button.setAutoDefault(False)

        # Container widget that will receive QDialog styling
        container = QWidget()
        container.setObjectName("dialogContainer")

        # Create custom title bar
        title_bar = DialogTitleBar("Settings", container)
        title_bar.close_clicked.connect(self.reject)

        container_layout = QVBoxLayout(container)
        container_layout.setContentsMargins(0, 0, 0, 0)
        container_layout.setSpacing(0)
        container_layout.addWidget(title_bar)

        # Content area with margins
        content = QVBoxLayout()
        content.setContentsMargins(20, 12, 20, 16)
        content.setSpacing(18)
        content.addWidget(tabs)
        content.addWidget(stacked, 1)
        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        footer.addWidget(buttons, 1)
        footer.addWidget(QSizeGrip(self), 0, Qt.AlignmentFlag.AlignBottom)
        content.addLayout(footer)

        container_layout.addLayout(content)

        # Dialog layout contains only the container
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(container)
        # Cocoa assigns QDialogButtonBox defaults when it joins the dialog;
        # restore the explicit action after parenting is complete.
        if ok_button:
            style_default_dialog_button(ok_button)

    def _browse_folder(self, target: QLineEdit):
        start_dir = target.text().strip()
        if not start_dir:
            start_dir = str(Path.home())
        selected = QFileDialog.getExistingDirectory(
            self, "Choose folder", start_dir
        )
        if selected:
            target.setText(selected)

    def _browse_file(self, target: QLineEdit):
        start_path = target.text().strip()
        if not start_path:
            start_path = str(Path.home())
        selected, _ = QFileDialog.getSaveFileName(
            self,
            "Choose file",
            start_path,
            "YAML Files (*.yaml *.yml);;All Files (*)",
        )
        if selected:
            target.setText(selected)

    def _browse_python_interpreter(self, target: QLineEdit):
        start_path = target.text().strip()
        if not start_path:
            start_path = str(Path.home())
        selected, _ = QFileDialog.getOpenFileName(
            self,
            "Choose Python interpreter",
            start_path,
            "All Files (*)",
        )
        if selected:
            target.setText(selected)

    def project_path_text(self) -> str:
        return self._project_input.text().strip()

    def file_path_text(self) -> str:
        return self._file_input.text().strip()

    def custom_tokens_path_text(self) -> str:
        return self._custom_tokens_input.text().strip()

    def project_generation_path_text(self) -> str:
        return self._generation_input.text().strip()

    def python_interpreter_text(self) -> str:
        return self._python_interpreter_input.text().strip()

    def python_preamble_text(self) -> str:
        return self._python_preamble_editor.toPlainText()

    def should_move_existing(self) -> bool:
        return self._move_checkbox.isChecked()

    def ui_font_size(self) -> int:
        return self._ui_font_size_spinbox.value()

    def editor_font_size(self) -> int:
        return self._editor_font_size_spinbox.value()

    def ui_font_size_was_changed(self) -> bool:
        return self._ui_font_size_spinbox.value() != self._initial_ui_font_size

    def editor_font_size_was_changed(self) -> bool:
        return self._editor_font_size_spinbox.value() != self._initial_editor_font_size

    def dark_mode(self) -> bool:
        return self._resolved_dark_mode

    def dark_mode_was_changed(self) -> bool:
        return self.dark_mode() != self._initial_dark_mode

    def appearance_mode(self) -> str:
        return self._appearance_combo.currentData()

    def appearance_mode_was_changed(self) -> bool:
        return self.appearance_mode() != self._initial_appearance_mode

    def set_resolved_dark_mode(self, dark_mode: bool):
        """Update the preamble when System appearance changes while Settings is open."""
        self._resolved_dark_mode = dark_mode
        self._python_preamble_editor.set_dark_mode(dark_mode)

    def _on_appearance_changed(self, _index: int):
        dark_mode = resolve_dark_mode(self.appearance_mode())
        self.set_resolved_dark_mode(dark_mode)
        self.appearance_mode_changed.emit(self.appearance_mode())
        self.dark_mode_changed.emit(dark_mode)

    def _on_ui_font_size_changed(self, value: int):
        self.ui_font_size_changed.emit(value)

    def _on_editor_font_size_changed(self, value: int):
        self._python_preamble_editor.setFont(get_code_font(value))
        self.editor_font_size_changed.emit(value)
