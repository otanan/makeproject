import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from threading import Event, get_ident

from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication

from makeproject.generation import GenerationJob
from makeproject.template_engine import FileNode
from test_preview import drain_until


APP = QApplication.instance() or QApplication([])


class GenerationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.output = Path(temporary.name)

    def test_cancel_during_render_prevents_later_writes(self):
        started, release = Event(), Event()
        results = []

        def build():
            started.set()
            release.wait(2)
            return FileNode("", is_folder=True, children=[FileNode("new.txt", content="new")])

        job = GenerationJob(build, self.output)
        job.completed.connect(results.append)
        job.start()
        self.assertTrue(started.wait(1))
        job.cancel()
        release.set()
        self.assertTrue(drain_until(lambda: bool(results)))
        self.assertEqual(results[0].message, "Generation cancelled.")
        self.assertEqual(list(self.output.iterdir()), [])

    def test_conflict_decision_runs_in_gui_thread_and_preserves_skip(self):
        (self.output / "file.txt").write_text("original")
        tree = FileNode("", is_folder=True, children=[FileNode("file.txt", content="replacement")])
        results, callback_threads = [], []
        job = GenerationJob(lambda: tree, self.output)

        def answer(request):
            callback_threads.append(get_ident())
            request.decision = "skip"
            request.ready.set()

        job.conflict_requested.connect(answer)
        job.completed.connect(results.append)
        job.start()
        self.assertTrue(drain_until(lambda: bool(results)))
        self.assertEqual(callback_threads, [get_ident()])
        self.assertTrue(results[0].success)
        self.assertEqual((self.output / "file.txt").read_text(), "original")

    def test_cancel_while_waiting_on_conflict_needs_no_dialog_response(self):
        (self.output / "file.txt").write_text("original")
        tree = FileNode("", is_folder=True, children=[FileNode("file.txt", content="replacement")])
        conflicts, results = [], []
        job = GenerationJob(lambda: tree, self.output)
        job.conflict_requested.connect(conflicts.append)
        job.completed.connect(results.append)
        job.start()
        self.assertTrue(drain_until(lambda: bool(conflicts)))
        job.cancel()
        self.assertTrue(drain_until(lambda: bool(results)))
        self.assertEqual(results[0].message, "Generation cancelled.")
        self.assertEqual((self.output / "file.txt").read_text(), "original")

    def test_event_loop_ticks_while_builder_is_busy(self):
        release = Event()
        ticks, results = [], []
        timer = QTimer()
        timer.setInterval(2)

        def tick():
            ticks.append(1)
            if len(ticks) == 5:
                release.set()

        timer.timeout.connect(tick)

        def build():
            release.wait(2)
            return FileNode("", is_folder=True, children=[FileNode("file.txt", content="done")])

        job = GenerationJob(build, self.output)
        job.completed.connect(results.append)
        timer.start()
        job.start()
        self.assertTrue(drain_until(lambda: bool(results)))
        timer.stop()
        self.assertGreaterEqual(len(ticks), 5)
        self.assertTrue(results[0].success)
