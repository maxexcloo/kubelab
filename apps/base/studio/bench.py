"""Run one benchmark suite for Studio over HTTP."""

import contextlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ["PORT"])
SUITE = os.environ["SUITE"]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    busy = threading.Lock()
    process = None

    def do_GET(self):
        if self.path == "/healthz":
            return self.reply(200, {"status": "ok"})
        self.reply(404, {"error": f"{self.path} is not served"})

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        if self.path == "/run":
            return self.run(body)
        if self.path == "/stop":
            return self.stop()
        self.reply(404, {"error": f"{self.path} is not served"})

    def run(self, body):
        try:
            request = json.loads(body)
            suite, args, env = request["suite"], request["args"], request.get("env", {})
        except (ValueError, KeyError, TypeError):
            return self.reply(400, {"error": "invalid request"})
        if suite != SUITE:
            return self.reply(400, {"error": f"this sidecar runs {SUITE}"})
        if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
            return self.reply(400, {"error": "args must be a list of strings"})
        if not Handler.busy.acquire(blocking=False):
            return self.reply(409, {"error": "a run is already active"})
        try:
            status, data, content_type = self.execute(args, env)
        finally:
            Handler.busy.release()
        # Studio drops the request before it stops a run.
        with contextlib.suppress(ConnectionError):
            self.send(status, data, content_type)

    def execute(self, args, env):
        directory = tempfile.mkdtemp()
        try:
            out_path = os.path.join(directory, "results.json")
            # A file, unlike a pipe, can't hold the run open through a leftover child.
            with tempfile.TemporaryFile() as output:
                Handler.process = subprocess.Popen(
                    [SUITE, *args, "--out", out_path],
                    cwd=directory,
                    env=os.environ | env,
                    start_new_session=True,
                    stderr=subprocess.STDOUT,
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                )
                Handler.process.wait()
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(Handler.process.pid, signal.SIGKILL)
                # QualityBench exits with an error when one task failed, its results still written.
                with contextlib.suppress(OSError), open(out_path, "rb") as results:
                    return 200, results.read(), "application/json"
                output.seek(max(0, output.seek(0, os.SEEK_END) - 2000))
                return 500, output.read(), "text/plain"
        finally:
            Handler.process = None
            shutil.rmtree(directory, ignore_errors=True)

    def stop(self):
        process = Handler.process
        if process:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGINT)
                try:
                    process.wait(3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
        self.reply(200, {"status": "stopped"})

    def reply(self, status, payload):
        self.send(status, json.dumps(payload).encode(), "application/json")

    def send(self, status, data, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_request(self, code="-", size="-"):
        if self.path != "/healthz":
            super().log_request(code, size)


if __name__ == "__main__":
    # PID 1 ignores SIGTERM by default, which would hold each rollout for the whole grace period.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit())
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
