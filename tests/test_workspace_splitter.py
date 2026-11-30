"""The sidebar surface meets its divider without a detached stripe."""

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFrame

from makeproject.styles import load_qss, theme_colors
from makeproject.ui.workspace_splitter import WorkspaceSplitter


APP = QApplication.instance() or QApplication([])


class WorkspaceSplitterTests(unittest.TestCase):
    def test_sidebar_color_meets_divider_before_and_after_drag_in_both_themes(self):
        original_style = APP.styleSheet()
        splitter = WorkspaceSplitter()
        splitter.setHandleWidth(6)
        sidebar = QFrame()
        sidebar.setObjectName("projectTemplatesPanel")
        editor = QFrame()
        editor.setObjectName("projectYamlPanel")
        splitter.addWidget(sidebar)
        splitter.addWidget(editor)
        splitter.resize(800, 400)
        splitter.show()
        try:
            for dark in (True, False):
                with self.subTest(dark=dark):
                    APP.setStyleSheet(load_qss("dark" if dark else "light", 12))
                    splitter.set_dark_mode(dark)
                    splitter.setSizes([250, 550])
                    for move in (False, True):
                        handle = splitter.handle(1)
                        if move:
                            before = splitter.sizes()[0]
                            start = handle.rect().center()
                            QTest.mousePress(handle, Qt.MouseButton.LeftButton, pos=start)
                            QTest.mouseMove(handle, start + QPoint(75, 0))
                            QTest.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=start + QPoint(75, 0))
                            self.assertGreater(splitter.sizes()[0], before + 50)
                        QTest.mouseMove(editor, editor.rect().center())
                        APP.processEvents()
                        image = splitter.grab().toImage()
                        ratio = image.devicePixelRatio()
                        start_x = int((handle.x() - 4) * ratio)
                        end_x = int((handle.x() + handle.width() + 4) * ratio)
                        colors = []
                        for x in range(start_x, end_x):
                            color = image.pixelColor(x, int(100 * ratio)).name()
                            if not colors or colors[-1] != color:
                                colors.append(color)
                        palette = theme_colors(dark)
                        self.assertEqual(colors, [palette["sidebar"], palette["border"], palette["background"]])
                        self.assertGreaterEqual(handle.width(), 6)
        finally:
            splitter.close()
            splitter.deleteLater()
            APP.setStyleSheet(original_style)
            APP.processEvents()


if __name__ == "__main__":
    unittest.main()
