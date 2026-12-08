"""Loopback development API using the same worker as the desktop prototype."""

import argparse
import atexit
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import signal
from socketserver import TCPServer
import subprocess
import sys
import threading
import time


MAX_REQUEST_BYTES = 16 * 1024 * 1024
PREVIEW_TIMEOUT = 2.0


class LoopbackHTTPServer(ThreadingHTTPServer):
    def server_bind(self):
        # HTTPServer's default getfqdn() can wait on macOS reverse-DNS retries.
        # This explicitly local development server never needs DNS discovery.
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]


def failure(request, message, started):
    return {
        "revision": request.get("revision", 0), "tree": [],
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 2),
        "error": {"message": message},
    }


class PreviewSupervisor:
    def __init__(self, timeout=PREVIEW_TIMEOUT):
        self.timeout = timeout
        self.sequence = 0
        self.sequence_lock = threading.Lock()
        self.worker_lock = threading.Lock()
        self.process = None
        self.replies = None

    def cancel(self):
        with self.sequence_lock:
            self.sequence += 1
            return self.sequence

    def _is_current(self, token):
        with self.sequence_lock:
            return token == self.sequence

    def _launch(self):
        backend = Path(__file__).resolve().parent
        packaged = backend.parent / "src-tauri/resources/worker/makeproject-prototype-worker"
        override = os.environ.get("MAKEPROJECT_PROTOTYPE_WORKER")
        if override:
            command = [override]
        else:
            command = [str(packaged)] if packaged.is_file() and not os.environ.get("MAKEPROJECT_PROTOTYPE_SOURCE") else [sys.executable, "-u", str(backend / "worker.py")]
        self.process = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=sys.stderr, start_new_session=os.name == "posix",
        )
        self.replies = queue.Queue()
        process, replies = self.process, self.replies

        def read_responses():
            try:
                for line in process.stdout:
                    try:
                        replies.put(json.loads(line))
                    except Exception as error:
                        replies.put(error)
            finally:
                replies.put(EOFError("The Python worker exited. The next edit will restart it."))

        threading.Thread(target=read_responses, daemon=True, name="prototype-worker-reader").start()

    def _terminate(self):
        if self.process is not None:
            try:
                if os.name == "posix":
                    os.killpg(self.process.pid, signal.SIGKILL)
                else:
                    self.process.kill()
            except ProcessLookupError:
                pass
            try:
                self.process.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
            for stream in (self.process.stdin, self.process.stdout):
                if stream:
                    stream.close()
        self.process = None
        self.replies = None

    def stop(self):
        self.cancel()
        with self.worker_lock:
            self._terminate()

    def preview(self, request):
        token = self.cancel()
        started = time.perf_counter()
        with self.worker_lock:
            if not self._is_current(token):
                return failure(request, "Preview superseded by a newer edit.", started)
            try:
                if self.process is None:
                    self._launch()
                self.process.stdin.write(json.dumps(request).encode("utf-8") + b"\n")
                self.process.stdin.flush()
                while True:
                    if not self._is_current(token):
                        self._terminate()
                        return failure(request, "Preview superseded by a newer edit.", started)
                    if time.perf_counter() - started >= self.timeout:
                        self._terminate()
                        return failure(request, "Python preview exceeded 2 seconds and was stopped. Edit the snippet to try again.", started)
                    try:
                        response = self.replies.get(timeout=0.01)
                    except queue.Empty:
                        continue
                    if isinstance(response, Exception):
                        raise response
                    return response
            except Exception as error:
                self._terminate()
                return failure(request, str(error), started)


def make_handler(supervisor):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def _reply(self, status, result):
            body = json.dumps(result).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def _allowed(self):
            host = self.headers.get("Host", "").split(":")[0]
            origin = self.headers.get("Origin")
            return host in ("localhost", "127.0.0.1") and (
                origin is None or origin in ("http://127.0.0.1:1420", "http://localhost:1420")
            )

        def do_GET(self):
            if not self._allowed():
                self._reply(403, {"error": "Local prototype requests only."})
            elif self.path in ("/api/runtime", "/api/health"):
                self._reply(200, {"host": "Browser preview", "engine": "MakeProject Python worker", "python_timeout_ms": 2000})
            else:
                self._reply(404, {"error": "Unknown endpoint."})

        def do_POST(self):
            if not self._allowed():
                self._reply(403, {"error": "Local prototype requests only."})
                return
            if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                self._reply(415, {"error": "JSON requests only."})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 <= length <= MAX_REQUEST_BYTES:
                    self._reply(413, {"error": "Preview snapshot exceeds the prototype limit."})
                    return
                request = json.loads(self.rfile.read(length)) if length else {}
                if not isinstance(request, dict):
                    raise ValueError("Request must be a JSON object.")
            except (ValueError, json.JSONDecodeError) as error:
                self._reply(400, {"error": str(error)})
                return
            if self.path == "/api/preview":
                self._reply(200, supervisor.preview(request))
            elif self.path == "/api/cancel":
                supervisor.cancel()
                self._reply(200, {"cancelled": True})
            else:
                self._reply(404, {"error": "Unknown endpoint."})

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=1421)
    args = parser.parse_args()
    supervisor = PreviewSupervisor()
    atexit.register(supervisor.stop)
    server = LoopbackHTTPServer(("127.0.0.1", args.port), make_handler(supervisor))
    print(f"MakeProject preview API: http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        supervisor.stop()
        server.server_close()


if __name__ == "__main__":
    main()
