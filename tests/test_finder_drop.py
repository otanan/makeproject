"""Exercise native URL-drop routing and background imports with isolated storage."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from threading import Event
from unittest.mock import patch

from PyQt6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PyQt6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from makeproject import file_imports, library
from makeproject.ui.panels import FileTemplatesPanel, ROLE_ITEM_PATH
from test_library import StorageTestCase

APP = QApplication.instance() or QApplication([])


class FinderDropTests(StorageTestCase):
    def setUp(self):
        super().setUp()
        self.panel = FileTemplatesPanel()
        self.panel.resize(900, 600)
        self.panel.show()
        self.panel.refresh_list(immediate=True)
        APP.processEvents()
        self.addCleanup(self.close_panel)

    def close_panel(self):
        self.wait_import()
        self.panel._refresh_timer.stop()
        self.panel._search_timer.stop()
        self.panel._click_timer.stop()
        self.panel.close()
        self.panel.deleteLater()
        APP.processEvents()

    def source(self, name, content=b"example"):
        path = self.base / "incoming" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def wait_import(self):
        for _ in range(500):
            if self.panel._import_job is None:
                break
            QTest.qWait(10)
        self.assertIsNone(self.panel._import_job, "Import did not complete")

    def point(self, name=None):
        if name is None:
            return self.panel.template_list.viewport().rect().bottomLeft() + QPoint(8, -4)
        for index in range(self.panel.template_list.count()):
            item = self.panel.template_list.item(index)
            if item.data(ROLE_ITEM_PATH) == name:
                return self.panel.template_list.visualItemRect(item).center()
        self.fail(f"Missing item: {name}")

    def drop(self, paths, target=None, *, pane=False, receiver=None):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        point = self.point(target)
        if receiver is None:
            receiver = self.panel.template_list.viewport()
        else:
            point = receiver.rect().center()
        if pane:
            point = self.panel.rect().topLeft()
            receiver = self.panel
        actions = Qt.DropAction.CopyAction | Qt.DropAction.MoveAction
        enter = QDragEnterEvent(point, actions, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        APP.sendEvent(receiver, enter)
        self.assertTrue(enter.isAccepted())
        move = QDragMoveEvent(point, actions, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        APP.sendEvent(receiver, move)
        self.assertTrue(move.isAccepted())
        drop = QDropEvent(QPointF(point), actions, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        APP.sendEvent(receiver, drop)
        self.assertTrue(drop.isAccepted())
        self.assertEqual(drop.dropAction(), Qt.DropAction.CopyAction)
        return drop

    def test_root_and_nested_folder_drops_preserve_sources(self):
        library.create_file_template_folder("assets/nested")
        self.panel.refresh_list(immediate=True)
        source = self.source("a.txt", b"first")
        self.drop([source], "assets/nested")
        self.wait_import()
        self.assertEqual((self.files / "assets/nested/a.txt").read_bytes(), b"first")
        self.drop([source])
        self.wait_import()
        self.assertEqual((self.files / "a.txt").read_bytes(), b"first")
        self.assertEqual(source.read_bytes(), b"first")

    def test_drop_on_file_uses_its_parent_and_keeps_collision_copy(self):
        library.save_file_template("assets/a.txt", "old")
        self.panel.refresh_list(immediate=True)
        self.drop([self.source("a.txt", b"new")], "assets/a.txt")
        self.wait_import()
        self.assertEqual((self.files / "assets/a.txt").read_text(), "old")
        self.assertEqual((self.files / "assets/a (2).txt").read_text(), "new")

    def test_drop_folder_imports_hierarchy_and_pane_margin_targets_root(self):
        file = self.source("bundle/inner/test.py", b"print(1)")
        (file.parent / "empty").mkdir()
        self.drop([file.parent.parent], pane=True)
        self.wait_import()
        self.assertEqual((self.files / "bundle/inner/test.py").read_bytes(), b"print(1)")
        self.assertTrue((self.files / "bundle/inner/empty").is_dir())
        self.assertTrue(file.exists())

    def test_import_runs_off_gui_thread_and_preserves_unsaved_editor(self):
        library.save_file_template("draft.txt", "original")
        self.panel._load_template("draft.txt")
        self.panel.editor.setPlainText("unsaved")
        source = self.source("new.txt")
        release = Event()
        self.addCleanup(release.set)
        copy = file_imports._copy_contents

        def wait_then_copy(*args):
            release.wait(3)
            return copy(*args)

        with patch.object(file_imports, "_copy_contents", side_effect=wait_then_copy):
            self.drop([source])
            self.assertIsNotNone(self.panel._import_job)
            self.assertFalse(self.panel.template_list.isEnabled())
            QTest.keyClicks(self.panel.editor, " edit")
            self.assertIn(" edit", self.panel.editor.toPlainText())
            draft = self.panel.editor.toPlainText()
            release.set()
            self.wait_import()
        self.assertTrue(self.panel.template_list.isEnabled())
        self.assertEqual(self.panel._drafts["draft.txt"], draft)
        self.assertEqual(library.get_file_template("draft.txt"), "original")

    def test_import_preserves_unnamed_draft_and_new_template_name_input(self):
        for naming in (False, True):
            with self.subTest(naming=naming):
                self.panel.clear_all_state()
                if naming:
                    self.panel._create_new_template()
                self.panel.editor.setPlainText("Unfinished new template contents")
                self.drop([self.source("incoming.txt", b"imported content")])
                self.wait_import()
                self.assertIsNone(self.panel._current_template)
                self.assertEqual(self.panel.editor.toPlainText(), "Unfinished new template contents")
                self.assertTrue(self.panel._has_unsaved_changes)
                self.assertEqual(self.panel._editing_new, naming)

    def test_drop_on_editor_imports_instead_of_inserting_path_text(self):
        library.save_file_template("draft.txt", "original")
        self.panel._load_template("draft.txt")
        self.panel.editor.setPlainText("unsaved")
        self.drop([self.source("from-finder.txt")], receiver=self.panel.editor.viewport())
        self.wait_import()
        self.assertEqual(self.panel._drafts["draft.txt"], "unsaved")
        self.assertEqual((self.files / "from-finder.txt").read_bytes(), b"example")

    def test_partial_batch_reports_failure_and_retains_success(self):
        source = self.source("good.txt")
        with patch('makeproject.ui.panels.QMessageBox.warning') as warning:
            self.drop([source, source.with_name("missing.txt")])
            self.wait_import()
        self.assertEqual((self.files / "good.txt").read_bytes(), source.read_bytes())
        self.assertTrue(self.panel.template_list.isEnabled())
        warning.assert_called_once()
        self.assertIn("missing.txt", warning.call_args.args[2])

    def test_nonlocal_url_is_rejected(self):
        mime = QMimeData()
        mime.setUrls([QUrl('https://example.com/template.py')])
        enter = QDragEnterEvent(self.point(), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        APP.sendEvent(self.panel.template_list.viewport(), enter)
        self.assertFalse(enter.isAccepted())
