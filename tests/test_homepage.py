"""Check how Homepage's static configuration is rendered."""

import copy
import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from support import ROOT, repository_resources

sys.path.insert(0, str(ROOT / "scripts"))
import render_homepage

INVENTORY = {
    "machines": {
        "atlas": {
            "beszel": True,
            "fqdn": "atlas.lan.example.net",
            "location": "lan-atlas",
            "name": "Atlas",
            "tailscale": True,
            "type": "server",
        },
        "laptop": {
            "beszel": False,
            "fqdn": "laptop.lan.example.net",
            "location": "laptop",
            "name": "Laptop",
            "tailscale": True,
            "type": None,
        },
        "rhea-2": {
            "beszel": False,
            "fqdn": "rhea-2.lan.example.net",
            "location": "lan-rhea-2",
            "name": "Rhea",
            "tailscale": True,
            "type": "server",
        },
    },
    "providers": {
        "cloudflare": {
            "dns": {"name": "Cloudflare DNS"},
            "monitoring": True,
            "name": "Cloudflare",
            "url": "https://cloudflare.example.net",
        },
        "gatus": {
            "monitoring": False,
            "name": "Gatus",
            "url": "https://status.example.net",
        },
        "tailscale": {
            "monitoring": True,
            "name": "Tailscale",
            "url": "https://tailscale.example.net",
        },
    },
    "services": {
        "atlas/management": {
            "machine": "atlas",
            "name": "Storage",
            "url": "https://atlas.lan.example.net",
        },
        "atlas/sync": {
            "dns_lan": True,
            "machine": "atlas",
            "name": "Sync (Atlas)",
            "url": "https://sync.example.net:555/admin",
        },
        "rhea-2/sync": {
            "machine": "rhea-2",
            "name": "Sync (Rhea)",
            "url": "https://rhea-2.lan.example.net",
        },
        "rhea-2/unlisted": {
            "machine": "rhea-2",
            "name": "Unlisted",
            "url": "https://rhea-2.lan.example.net:9000",
        },
    },
}
DASHBOARD = {
    "cloudflare_tunnels": ["atlas", "one"],
    "clusters": {
        "one": {
            "nodes": {
                "atlas": {"labels": {"network": "internal"}},
                "rhea-2": {"labels": {"network": "internal"}, "taints": ["gpu"]},
            }
        },
        "two": {"nodes": {"rhea-2": {"labels": {"network": "external"}}}},
    },
    "providers": {
        "cloudflare": {
            "description": "DNS",
            "icon": "cloudflare",
            "widget": {"type": "cloudflared"},
        },
        "gatus": {
            "description": "Status",
            "group": "Operations",
            "icon": "gatus",
            "widget": {"type": "gatus"},
        },
        "tailscale": {
            "description": "VPN",
            "icon": "tailscale",
            "widget": {"type": "tailscale"},
        },
    },
    "services": {
        "atlas/management": {
            "description": "NAS",
            "group": "Infrastructure",
            "icon": "nas",
            "widget": {"enablePools": True, "type": "truenas"},
        },
        "atlas/sync": {
            "description": "Files",
            "group": "Infrastructure",
            "icon": "sync",
        },
        "rhea-2/sync": {
            "description": "Files",
            "group": "Infrastructure",
            "icon": "sync",
        },
    },
}


def annotations(name, **extra):
    values = {
        "description": f"{name} App",
        "enabled": "true",
        "group": "Applications",
        "href": f"https://{name.split()[0].lower()}.example.net",
        "icon": name.split()[0].lower(),
        "name": name,
        **extra,
    }
    return {f"gethomepage.dev/{key}": value for key, value in values.items()}


def release(name, values, route=None):
    if route:
        values = {**values, "route": {"private": {"annotations": route}}}
    return {
        "kind": "HelmRelease",
        "metadata": {"name": name, "namespace": name},
        "spec": {"values": values},
    }


def http_route(name, route):
    return {
        "kind": "HTTPRoute",
        "metadata": {"annotations": route, "name": name, "namespace": name},
    }


def beszel(cluster="one"):
    return {
        "annotations": {
            key.removeprefix("gethomepage.dev/"): value
            for key, value in annotations(
                "Beszel", **{"widget.type": "beszel", "widget.version": "2"}
            ).items()
            if key != "gethomepage.dev/enabled"
        },
        "cluster": cluster,
        "nodes": ["atlas"],
    }


def routes(cluster, *resources):
    return render_homepage.cluster_routes(
        cluster, list(resources), DASHBOARD["clusters"][cluster]["nodes"]
    )


def tab(files, name):
    """Flatten a tab into {(group, card): details}."""
    (groups,) = [entry[name] for entry in files["services.yaml"] if name in entry]
    return {
        (group, card): details
        for entry in groups
        for group, cards in entry.items()
        for item in cards
        for card, details in item.items()
    }


def render(*extra, dashboard=DASHBOARD, settings=None, widgets=None):
    return render_homepage.render(
        [beszel(), *extra],
        copy.deepcopy(INVENTORY),
        dashboard,
        settings or {"layout": {"Overview": {"columns": 3}, "Providers": {}}},
        widgets or [],
    )


class PinTests(unittest.TestCase):
    def pin(self, reference):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "kustomization.yaml"
        path.write_text(
            f"components:\n  - {render_homepage.HOMELAB}//clusters/one?ref={reference}\n"
        )
        patcher = mock.patch.object(render_homepage, "PIN", path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_update_moves_the_pin_to_main(self):
        self.pin("a" * 40)
        self.assertEqual(render_homepage.homelab_revision(), "a" * 40)
        with mock.patch.object(
            render_homepage.subprocess,
            "check_output",
            return_value=f"{'b' * 40}\trefs/heads/main\n",
        ):
            render_homepage.update_revision()
        self.assertEqual(render_homepage.homelab_revision(), "b" * 40)

    def test_branches_and_short_commits_fail(self):
        for reference in ("main", "a" * 7):
            with self.subTest(reference=reference):
                self.pin(reference)
                with self.assertRaisesRegex(ValueError, "one full Homelab commit SHA"):
                    render_homepage.homelab_revision()


class RouteTests(unittest.TestCase):
    def test_reads_release_and_standalone_routes(self):
        found = routes(
            "one",
            release(
                "alpha", {"nodeSelector": {"network": "internal"}}, annotations("Alpha")
            ),
            release("beta", {"nodeSelector": {"network": "internal"}}),
            http_route("beta", annotations("Beta")),
            http_route("hidden", {}),
        )
        self.assertEqual(
            [(route["annotations"]["name"], route["nodes"]) for route in found],
            [("Alpha", ["atlas"]), ("Beta", ["atlas"])],
        )

    def test_places_apps_by_selectors_tolerations_and_databases(self):
        nodes = DASHBOARD["clusters"]["one"]["nodes"]
        internal = {"nodeSelector": {"network": "internal"}}
        tolerant = {**internal, "tolerations": [{"key": "gpu"}]}
        for values, databases, expected in (
            (internal, [], ["atlas"]),
            ({"web": {"pod": tolerant}}, [], ["atlas", "rhea-2"]),
            ({}, [{"affinity": {"nodeSelector": {"network": "external"}}}], []),
            ({}, [], ["atlas"]),
        ):
            with self.subTest(values=values, databases=databases):
                self.assertEqual(
                    render_homepage.placements(
                        release("app", values), databases, nodes
                    ),
                    expected,
                )

    def test_rejects_routes_it_cannot_place(self):
        with self.assertRaisesRegex(ValueError, "No HelmRelease serves"):
            routes("one", http_route("alpha", annotations("Alpha")))
        with self.assertRaisesRegex(ValueError, "No one node admits"):
            routes(
                "one",
                release(
                    "alpha", {"nodeSelector": {"network": "x"}}, annotations("Alpha")
                ),
            )

    def test_unwraps_only_homepage_variables(self):
        self.assertEqual(
            render_homepage.literal('{{ "{{HOMEPAGE_VAR_KEY}}" }}'),
            "{{HOMEPAGE_VAR_KEY}}",
        )
        with self.assertRaisesRegex(ValueError, "Unsupported Helm template"):
            render_homepage.literal("{{ .Release.Name }}")

    def test_aggregates_clusters(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "clusters").mkdir()
            for cluster, network in (("one", "internal"), ("two", "external")):
                kustomization = {
                    "apiVersion": "kustomize.toolkit.fluxcd.io/v1",
                    "kind": "Kustomization",
                    "spec": {"path": f"./{cluster}"},
                }
                (root / f"clusters/{cluster}.yaml").write_text(
                    json.dumps(kustomization)
                )
                app = release(
                    "alpha",
                    {"nodeSelector": {"network": network}},
                    annotations("Alpha"),
                )
                (root / f"{cluster}.yaml").write_text(json.dumps(app))
            found = render_homepage.read_routes(root, DASHBOARD["clusters"])
            with self.assertRaisesRegex(ValueError, "does not describe cluster two"):
                render_homepage.read_routes(root, {"one": DASHBOARD["clusters"]["one"]})
        files = render(*found)
        self.assertLessEqual(
            {("Applications", "Alpha (one)"), ("Applications", "Alpha (two)")},
            tab(files, "Home").keys(),
        )
        self.assertLessEqual(
            {("one/atlas", "Alpha"), ("two/rhea-2", "Alpha")},
            tab(files, "Clusters").keys(),
        )


class DashboardTests(unittest.TestCase):
    def test_combines_presentation_with_inventory(self):
        files = render()
        home = tab(files, "Home")
        storage = home["Overview", "Storage"]
        self.assertEqual(storage["description"], "NAS • lan-atlas")
        self.assertEqual(storage["widget"]["url"], "https://atlas.lan.example.net")
        self.assertEqual(storage["weight"], 2)
        self.assertNotIn("widget", home["Infrastructure", "Storage"])
        servers = tab(files, "Servers")
        self.assertEqual(servers["lan-atlas", "Storage"]["description"], "NAS")
        self.assertNotIn("Unlisted", {name for _, name in home})

    def test_site_monitors(self):
        home = tab(render(), "Home")
        # A name with a LAN address is linked as is but monitored by its machine's name.
        atlas = home["Infrastructure", "Sync (Atlas)"]
        self.assertEqual(
            atlas["siteMonitor"], "https://atlas.lan.example.net:555/admin"
        )
        self.assertEqual(atlas["href"], "https://sync.example.net:555/admin")
        self.assertEqual(
            home["Infrastructure", "Sync (Rhea)"]["siteMonitor"],
            "https://rhea-2.lan.example.net",
        )

    def test_names_instances_after_their_nodes(self):
        instance = {**beszel(), "nodes": ["atlas"]}
        instance["annotations"] = {
            **instance["annotations"],
            "name": "Speed (one-atlas)",
            "widget.type": "speed",
        }
        external = copy.deepcopy(instance)
        external["annotations"]["name"] = "Speed (one-atlas) (External)"
        files = render(instance, external)
        self.assertLessEqual(
            {("Applications", "Speed"), ("Applications", "Speed (Atlas) (External)")},
            tab(files, "Home").keys(),
        )
        self.assertLessEqual(
            {("one/atlas", "Speed"), ("one/atlas", "Speed (External)")},
            tab(files, "Clusters").keys(),
        )

    def test_monitoring_uses_variables_for_provider_ids(self):
        files = render()
        servers = tab(files, "Servers")
        self.assertEqual(
            servers["lan-atlas", "Beszel"]["widget"]["systemId"], "lan-atlas"
        )
        tailscale = servers["lan-rhea-2", "Tailscale"]
        self.assertEqual(
            tailscale["widget"]["deviceid"], "{{HOMEPAGE_VAR_TAILSCALE_RHEA_2_ID}}"
        )
        self.assertTrue(
            tailscale["href"].endswith("/{{HOMEPAGE_VAR_TAILSCALE_RHEA_2_IPV4}}")
        )
        self.assertFalse([group for group, _ in servers if group == "laptop"])
        for name, card in (
            ("ATLAS", servers["lan-atlas", "Cloudflare"]),
            ("ONE", tab(files, "Clusters")["one", "Cloudflare"]),
        ):
            self.assertEqual(
                card["widget"]["tunnelid"],
                f"{{{{HOMEPAGE_VAR_CLOUDFLARE_TUNNEL_{name}_ID}}}}",
            )

    def test_rejects_unknown_references(self):
        for key, value, error in (
            ("cloudflare_tunnels", ["missing"], ValueError),
            ("services", {"atlas/missing": {"description": "", "group": ""}}, KeyError),
        ):
            with self.subTest(key=key), self.assertRaises(error):
                render(dashboard={**DASHBOARD, key: value})
        with self.assertRaisesRegex(ValueError, "exactly one Beszel"):
            render(beszel("two"))

    def test_providers_settings_and_widgets(self):
        files = render(widgets=[{"console": {"url": "homelab://atlas/management"}}])
        providers = files["services.yaml"][-1]["Providers"]
        self.assertEqual(
            [name for card in providers for name in card],
            ["Cloudflare", "Cloudflare DNS", "Tailscale"],
        )
        layout = files["settings.yaml"]["layout"]
        self.assertEqual(list(layout), ["Home", "Clusters", "Providers", "Servers"])
        self.assertEqual(layout["Home"]["Overview"], {"columns": 3, "style": "row"})
        self.assertEqual(
            files["widgets.yaml"],
            [{"console": {"url": "https://atlas.lan.example.net"}}],
        )

    def test_inventory_prefers_the_local_checkout(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "inventory.json").write_text('{"local": true}')
            with mock.patch.dict(os.environ, {"HOMELAB_DIRECTORY": directory}):
                self.assertEqual(render_homepage.read_inventory("0"), {"local": True})


class DeploymentTests(unittest.TestCase):
    def test_every_variable_is_provided(self):
        resources = [
            resource
            for resource in repository_resources("apps/overlays/syd")
            if resource["metadata"].get("namespace") == "homepage"
        ]
        # The Infrastructure Inventory template names these after Homelab's machines and tunnels.
        dynamic = ("HOMEPAGE_VAR_CLOUDFLARE_TUNNEL_", "HOMEPAGE_VAR_TAILSCALE_")
        manifest = json.dumps(resources)
        (configuration,) = [
            resource["data"]
            for resource in resources
            if resource["kind"] == "ConfigMap"
            and "services.yaml" in resource.get("data", {})
        ]
        used = {
            name
            for content in configuration.values()
            for name in re.findall(r"\{\{(HOMEPAGE_\w+)\}\}", content)
        }
        self.assertTrue(used)
        for name in used:
            with self.subTest(name=name):
                if name.startswith(dynamic):
                    continue
                self.assertRegex(manifest, rf'"secretKey": "{name}"|{name}"?: ')


if __name__ == "__main__":
    unittest.main()
