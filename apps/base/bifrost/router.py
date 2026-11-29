"""Supply catalogue responses for CLIProxyAPI and Bifrost's configured aliases."""

import http.client
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HOP_HEADERS = {
    "connection",
    "content-length",
    "host",
    "keep-alive",
    "transfer-encoding",
}
CLIPROXY = urlsplit(os.environ["CLIPROXY_URL"])
PORT = int(os.environ["PORT"])


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        if self.path == "/healthz":
            return self.reply(200, {"status": "ok"})
        if self.path == "/cliproxy/v1/models":
            return self.cliproxy_models()
        if self.path == "/cloud/v1/models":
            # Bifrost fills the empty list from the cloud key's configured models.
            return self.reply(200, {"data": [], "object": "list"})
        self.reply(404, {"error": {"message": f"{self.path} is not served"}})

    def cliproxy_models(self):
        upstream = http.client.HTTPConnection(
            CLIPROXY.hostname, CLIPROXY.port, timeout=10
        )
        try:
            upstream.request("GET", "/v1beta/models", headers=self.forwarded())
            response = upstream.getresponse()
            if response.status != 200:
                return self.relay_error(response)
            models = json.load(response)["models"]
        finally:
            upstream.close()
        data = []
        for model in models:
            entry = {"id": model["name"].removeprefix("models/"), "object": "model"}
            # Bifrost keeps context_window from an OpenAI-style list as context_length.
            if model.get("inputTokenLimit"):
                entry["context_window"] = model["inputTokenLimit"]
            data.append(entry)
        self.reply(200, {"data": data, "object": "list"})

    def forwarded(self):
        return {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}

    def relay_error(self, response):
        body = response.read()
        self.send_response(response.status)
        for key, value in response.getheaders():
            if key.lower() not in HOP_HEADERS:
                self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def reply(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_request(self, code="-", size="-"):
        if self.path != "/healthz":
            super().log_request(code, size)


if __name__ == "__main__":
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
