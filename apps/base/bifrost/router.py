"""Supply catalogue responses for CLIProxyAPI, Radiance and Bifrost's configured aliases."""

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
RADIANCE = urlsplit(os.environ["RADIANCE_URL"])
LOCAL_ALIASES = {
    "auto": os.environ["LOCAL_AUTO"],
    "auto-uncensored": os.environ["LOCAL_AUTO_UNCENSORED"],
}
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
        if self.path == "/local/v1/models":
            return self.local_models()
        self.reply(404, {"error": {"message": f"{self.path} is not served"}})

    def cliproxy_models(self):
        models = self.fetch(CLIPROXY, "/v1beta/models")
        if models is None:
            return
        data = []
        for model in models["models"]:
            # Bifrost can't relay modalities, so list only models CLIProxy says write tokens:
            # its media models state no token limits, and some state only a media output.
            outputs = model.get("supportedOutputModalities", ["text"])
            if not model.get("outputTokenLimit") or outputs != ["text"]:
                continue
            entry = {"id": model["name"].removeprefix("models/"), "object": "model"}
            # Bifrost keeps context_window from an OpenAI-style list as context_length.
            if model.get("inputTokenLimit"):
                entry["context_window"] = model["inputTokenLimit"]
            data.append(entry)
        self.reply(200, {"data": data, "object": "list"})

    def local_models(self):
        """List Radiance's chat/ aliases under their own names, with their context."""
        models = self.fetch(RADIANCE, "/v1/models")
        if models is None:
            return
        data = [
            {
                "id": model["id"].removeprefix("chat/"),
                "object": "model",
                "context_window": model["max_model_len"],
            }
            for model in models["data"]
            if model["id"].startswith("chat/")
        ]
        # The auto aliases report the context of the model their routing rule picks.
        data += [
            {**model, "id": alias}
            for alias, target in LOCAL_ALIASES.items()
            for model in data
            if model["id"] == target
        ]
        self.reply(200, {"data": data, "object": "list"})

    def fetch(self, url, path):
        """Return the upstream's JSON, or relay its error and return None."""
        upstream = http.client.HTTPConnection(url.hostname, url.port, timeout=10)
        try:
            upstream.request("GET", path, headers=self.forwarded())
            response = upstream.getresponse()
            body = response.read()
        except (OSError, http.client.HTTPException):
            self.reply(502, {"error": {"message": "The upstream is unavailable"}})
            return None
        finally:
            upstream.close()
        if response.status != 200:
            self.relay_error(response, body)
            return None
        return json.loads(body)

    def forwarded(self):
        return {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}

    def relay_error(self, response, body):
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
