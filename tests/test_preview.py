import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import time
import unittest
from threading import Event, get_ident
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

from makeproject.preview import PreviewBuilder, PreviewController, PreviewRequest, PreviewResult


APP = QApplication.instance() or QApplication([])


def drain_until(predicate, timeout=2):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        APP.processEvents()
        time.sleep(0.002)
    return predicate()


class PreviewTests(unittest.TestCase):
    def test_latest_pending_request_replaces_intermediate_typing(self):
        started, release = Event(), Event()
        built, received, threads = [], [], []

        def build(request):
            built.append(request.revision)
            threads.append(get_ident())
            if request.revision == 1:
                started.set()
                release.wait(2)
            return PreviewResult(request)

        controller = PreviewController(builder=build)
        self.addCleanup(controller.stop)
        controller.completed.connect(received.append)
        controller.submit(PreviewRequest(1, "", "", {}))
        self.assertTrue(started.wait(1))
        for revision in range(2, 20):
            controller.submit(PreviewRequest(revision, "", "", {}))
        release.set()
        self.assertTrue(drain_until(lambda: len(received) == 2))
        self.assertEqual(built, [1, 19])
        self.assertTrue(all(thread != get_ident() for thread in threads))

    def test_stop_discards_result_and_does_not_wait_for_python(self):
        started, release = Event(), Event()
        received = []

        def build(request):
            started.set()
            release.wait(2)
            return PreviewResult(request)

        controller = PreviewController(builder=build)
        controller.completed.connect(received.append)
        controller.submit(PreviewRequest(1, "", "", {}))
        self.assertTrue(started.wait(1))
        controller.stop()
        self.assertTrue(controller._thread.is_alive())
        release.set()
        controller._thread.join(1)
        APP.processEvents()
        self.assertEqual(received, [])

    def test_errors_become_results_instead_of_escaping_qt_slot(self):
        builder = PreviewBuilder()
        with patch("makeproject.preview.build_token_context", side_effect=ValueError("bad field")):
            result = builder(PreviewRequest(1, "- README.md", "", {}))
        self.assertIsInstance(result.error, ValueError)
        self.assertEqual(str(result.error), "bad field")

    def test_parse_cache_does_not_cache_title_values(self):
        builder = PreviewBuilder()
        with patch("makeproject.library.load_custom_tokens", return_value={}):
            first = builder(PreviewRequest(1, '- file: "{mp:title}.txt"', "one", {}))
            second = builder(PreviewRequest(2, '- file: "{mp:title}.txt"', "two", {}))
        self.assertEqual(first.tree.children[0].name, "one.txt")
        self.assertEqual(second.tree.children[0].name, "two.txt")


if __name__ == "__main__":
    unittest.main()
