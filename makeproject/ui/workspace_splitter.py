"""Workspace dividers keep their wide hit area without splitting surface edges."""

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QSplitter, QSplitterHandle

from ..styles import theme_colors


class WorkspaceSplitter(QSplitter):
    def __init__(self, parent=None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._dark_mode = True

    def createHandle(self):
        return _WorkspaceHandle(self.orientation(), self)

    def set_dark_mode(self, dark_mode: bool):
        self._dark_mode = dark_mode
        for index in range(1, self.count()):
            self.handle(index).update()


class _WorkspaceHandle(QSplitterHandle):
    def paintEvent(self, event):
        splitter = self.splitter()
        if self is not splitter.handle(1):
            super().paintEvent(event)
            return

        # Continue each adjacent surface right up to the line. Painting the
        # editor color across the entire handle leaves a visible strip between
        # the sidebar's color boundary and the divider at its center.
        colors = theme_colors(splitter._dark_mode)
        painter = QPainter(self)
        middle = self.width() // 2
        painter.fillRect(self.rect(), QColor(colors["background"]))
        painter.fillRect(0, 0, middle, self.height(), QColor(colors["sidebar"]))
        role = "accent" if self.underMouse() else "border"
        painter.fillRect(middle, 0, 1, self.height(), QColor(colors[role]))

    def enterEvent(self, event):
        super().enterEvent(event)
        self.update()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self.update()
