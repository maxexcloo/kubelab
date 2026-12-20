"""Shared fixtures for Homepage dashboard integration tests."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from support import ROOT, read_yaml

APP = ROOT / "apps/base/homepage"
HOMELAB = ROOT / "tests/fixtures/homepage/homelab"
INFRASTRUCTURE = ROOT / "tests/fixtures/homepage/infrastructure.json"


def route(name, **annotations):
    return {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "HTTPRoute",
        "metadata": {
            "name": name.lower(),
            "namespace": name.lower(),
            "annotations": {
                "gethomepage.dev/enabled": "true",
                "gethomepage.dev/group": "Applications",
                "gethomepage.dev/href": f"https://{name.lower()}.example.net",
                "gethomepage.dev/name": name,
                **{
                    f"gethomepage.dev/{key}": value
                    for key, value in annotations.items()
                },
            },
        },
    }


def beszel_route():
    beszel = route(
        "Beszel",
        description="System Monitoring",
        icon="sh-beszel",
        **{
            "widget.password": "{{HOMEPAGE_VAR_BESZEL_PASSWORD}}",
            "widget.type": "beszel",
            "widget.url": "https://beszel.example.net",
            "widget.username": "{{HOMEPAGE_VAR_BESZEL_USERNAME}}",
            "widget.version": "2",
        },
    )
    beszel["metadata"]["namespace"] = "beszel"
    return beszel


class HomepageDashboardFixture:
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        self.output = self.directory / "output"
        self.published = self.directory / "published"
        self.remote = self.directory / "remote"
        self.remote.mkdir()
        self.placements = self.directory / "placements.json"
        self.placements.write_text("{}")
        self.queries = self.directory / "queries.jsonl"
        self.routes = self.directory / "routes.json"
        fixture = self

        class KubernetesAPIHandler(BaseHTTPRequestHandler):
            def do_GET(self):
                parsed = urllib.parse.urlsplit(self.path)
                if parsed.path == "/apis/gateway.networking.k8s.io/v1/httproutes":
                    payload = fixture.routes.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                parts = parsed.path.strip("/").split("/")
                if (
                    len(parts) == 5
                    and parts[:3] == ["api", "v1", "namespaces"]
                    and parts[4] == "pods"
                ):
                    namespace = urllib.parse.unquote(parts[3])
                    selector = urllib.parse.parse_qs(parsed.query).get(
                        "labelSelector", [""]
                    )[0]
                    with fixture.queries.open("a", encoding="utf-8") as output:
                        output.write(json.dumps([namespace, selector]) + "\n")
                    placements = json.loads(fixture.placements.read_text("utf-8"))
                    nodes = placements.get(
                        f"{namespace}/{selector}",
                        placements.get(namespace, ["node"]),
                    )
                    if nodes == "fail":
                        self.send_response(500)
                        self.end_headers()
                        return
                    items = [
                        {"spec": {"nodeName": node}, "status": {"phase": "Running"}}
                        for node in nodes
                    ]
                    payload = json.dumps({"items": items}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                self.send_response(404)
                self.end_headers()

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), KubernetesAPIHandler)
        self.server_thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.server_thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.api_url = f"http://127.0.0.1:{self.server.server_port}"
        self.write_routes(
            [route("Local"), route("Shared"), route("Hidden", enabled="false")]
        )

    def write_routes(self, routes):
        self.routes.write_text(json.dumps({"items": routes}))

    def serve_remote_routes(self, cluster, routes):
        name = f"homepage.{cluster}.excloo.dev_dashboard_routes.json"
        (self.remote / name).write_text(routes)

    def render(self, **environment):
        return subprocess.run(
            [
                sys.executable,
                str(APP / "render_dashboard.py"),
                str(APP),
                str(self.output),
                str(self.published),
            ],
            env=os.environ
            | {
                "HOMELAB_DIRECTORY": str(HOMELAB),
                "HOMELAB_INFRASTRUCTURE_FILE": str(INFRASTRUCTURE),
                "HOMEPAGE_CLUSTER": "mbk",
                "HOMEPAGE_REMOTE_ROUTES_URL": (
                    f"{self.remote.as_uri()}/homepage.{{cluster}}.excloo.dev_dashboard_routes.json"
                ),
                "KUBERNETES_API_URL": self.api_url,
            }
            | environment,
            capture_output=True,
            text=True,
            check=False,
        )

    def groups(self, tab=None):
        groups = read_yaml(self.output / "services.yaml")
        if tab is not None:
            groups = next(group[tab] for group in groups if tab in group)
            if groups and not isinstance(next(iter(groups[0].values())), list):
                groups = [{tab: groups}]

        def leaves(groups):
            for group in groups:
                for name, cards in group.items():
                    if cards and isinstance(next(iter(cards[0].values())), list):
                        yield from leaves(cards)
                    else:
                        yield name, cards

        return dict(leaves(groups))

    def services(self):
        return {
            name: service
            for entries in self.groups().values()
            for entry in entries
            for name, service in entry.items()
        }
