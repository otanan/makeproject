"""
Shared helpers for dialog buttons.
"""

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QFormLayout, QLabel, QPushButton

def style_default_dialog_button(button: QPushButton):
    button.setProperty("class", "defaultDialogButton")
    button.setDefault(True)
    button.setAutoDefault(True)
    button.style().unpolish(button)
    button.style().polish(button)
    button.update()


def style_dialog_message(label: QLabel):
    """Give the main message a quiet emphasis and display names literally."""
    label.setObjectName("dialogMessage")
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)


def style_settings_form(form: QFormLayout):
    """Use the same aligned, compact form rhythm throughout Settings."""
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setFormAlignment(Qt.AlignmentFlag.AlignTop)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    form.setHorizontalSpacing(16)
    form.setVerticalSpacing(12)
    for row in range(form.rowCount()):
        item = form.itemAt(row, QFormLayout.ItemRole.LabelRole)
        label = item.widget() if item else None
        if isinstance(label, QLabel):
            label.setProperty("class", "muted")
