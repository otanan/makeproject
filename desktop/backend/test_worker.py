"""Compatibility and lifecycle checks for the isolated prototype worker."""

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest

from server import LoopbackHTTPServer, PreviewSupervisor, make_handler


def request(code="{mp.py: 2 + 3}", revision=1):
    return {
        "revision": revision,
        "yaml": '- file: "{mp:title}.typ"\n  template: typst/proposal.typ\n',
        "title": "Example",
        "tokens": {"venue": "Conference"},
        "files": {"typst/proposal.typ": code},
    }


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.supervisor = PreviewSupervisor()

    def tearDown(self):
        self.supervisor.stop()

    def test_inline_python_inside_file_template_and_process_reuse(self):
        result = self.supervisor.preview(request("Title: {mp:title}\nResult: { mp.py: 2 + 3 }"))
        self.assertNotIn("error", result)
        self.assertEqual(result["tree"][0]["content"], "Title: Example\nResult: 5")
        pid = self.supervisor.process.pid
        result = self.supervisor.preview(request("{mp.py: print('hello')}", revision=2))
        self.assertEqual(result["tree"][0]["content"], "hello")
        self.assertEqual(result["revision"], 2)
        self.assertEqual(self.supervisor.process.pid, pid)

    def test_template_error_keeps_file_and_line(self):
        result = self.supervisor.preview(request("heading\n{mp.py: context['missing']}"))
        self.assertIn("missing", result["error"]["message"])
        self.assertEqual(result["error"]["template_name"], "typst/proposal.typ")
        self.assertEqual(result["error"]["template_line"], 2)

    def test_yaml_error_keeps_line(self):
        snapshot = request()
        snapshot["yaml"] = "- file: [\n"
        result = self.supervisor.preview(snapshot)
        self.assertIn("error", result)
        self.assertIsInstance(result["error"]["line"], int)

    def test_missing_file_is_a_diagnostic(self):
        snapshot = request()
        snapshot["files"] = {}
        result = self.supervisor.preview(snapshot)
        self.assertIn("Missing file template", result["warning"]["message"])
        self.assertNotIn("error", result)

    def test_private_data_directory(self):
        snapshot = request("{mp.py: __import__('os').environ['MAKEPROJECT_DATA_DIR']}")
        directory = self.supervisor.preview(snapshot)["tree"][0]["content"]
        self.assertIn("makeproject-prototype-worker-", directory)
        self.assertNotIn("Application Support", directory)
        self.assertNotEqual(directory, os.environ.get("MAKEPROJECT_DATA_DIR"))

    def test_path_traversal_is_rejected(self):
        snapshot = request()
        snapshot["files"] = {"../escape.txt": "must not be written"}
        result = self.supervisor.preview(snapshot)
        self.assertIn("Invalid prototype file path", result["error"]["message"])

    def test_timeout_and_recovery(self):
        started = time.perf_counter()
        result = self.supervisor.preview(request("{mp.py: __import__('time').sleep(20)}"))
        self.assertIn("exceeded 2 seconds", result["error"]["message"])
        self.assertLess(time.perf_counter() - started, 4)
        self.assertEqual(self.supervisor.preview(request())["tree"][0]["content"], "5")

    def test_new_request_cancels_running_python(self):
        with ThreadPoolExecutor(max_workers=2) as executor:
            slow = executor.submit(self.supervisor.preview, request("{mp.py: __import__('time').sleep(20)}", 1))
            time.sleep(0.15)
            started = time.perf_counter()
            fast = executor.submit(self.supervisor.preview, request("{mp.py: 6 * 7}", 2))
            self.assertEqual(fast.result(timeout=3)["tree"][0]["content"], "42")
            self.assertIn("superseded", slow.result(timeout=3)["error"]["message"])
            self.assertLess(time.perf_counter() - started, 2)

    def test_svg_remains_binary(self):
        snapshot = request()
        snapshot["yaml"] = "- file_template: logo.svg"
        snapshot["files"] = {"logo.svg": '<svg xmlns="http://www.w3.org/2000/svg"/>'}
        node = self.supervisor.preview(snapshot)["tree"][0]
        self.assertTrue(node["dataUrl"].startswith("data:image/svg+xml;base64,"))
        self.assertNotIn("content", node)


class BrowserAPITests(unittest.TestCase):
    def setUp(self):
        self.supervisor = PreviewSupervisor()
        self.server = LoopbackHTTPServer(("127.0.0.1", 0), make_handler(self.supervisor))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.supervisor.stop()

    def post(self, origin="http://127.0.0.1:1420", content_type="application/json", host=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        headers = {"Content-Type": content_type, "Origin": origin}
        if host:
            headers["Host"] = host
        connection.request("POST", "/api/preview", json.dumps(request()), headers)
        response = connection.getresponse()
        result = response.status, json.loads(response.read()), response.getheaders()
        connection.close()
        return result

    def test_frontend_request_executes_real_engine(self):
        status, result, headers = self.post()
        self.assertEqual(status, 200)
        self.assertEqual(result["tree"][0]["content"], "5")
        self.assertNotIn("access-control-allow-origin", dict((name.lower(), value) for name, value in headers))

    def test_unrelated_browser_origin_and_host_are_rejected(self):
        self.assertEqual(self.post(origin="https://example.com")[0], 403)
        self.assertEqual(self.post(origin="http://localhost:9999")[0], 403)
        self.assertEqual(self.post(host="example.com")[0], 403)

    def test_html_form_content_type_is_rejected(self):
        self.assertEqual(self.post(content_type="text/plain")[0], 415)


if __name__ == "__main__":
    unittest.main(verbosity=2)
