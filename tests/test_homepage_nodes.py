"""Check Homepage dashboard nodes without network access."""

import json
import shutil
import unittest

from homepage_support import HOMELAB, HomepageDashboardFixture, beszel_route, route
from support import read_yaml


class HomepageNodesTests(HomepageDashboardFixture, unittest.TestCase):
    def test_native_machine_widgets_use_homelab_identities(self):

        homelab = self.directory / "homelab"
        shutil.copytree(HOMELAB, homelab)
        path = homelab / "inventory.json"
        inventory = read_yaml(path)
        del inventory["services"]["saturn/syncthing"]
        inventory["machines"]["saturn"]["beszel"] = True
        inventory["machines"]["neptune"]["beszel"] = True
        inventory["machines"]["personal"] = {
            "network": "mbk",
            "location": "mbk-personal",
        }
        inventory["machines"]["sensor"] = {"network": "mbk", "location": "mbk-sensor"}
        inventory["machines"]["taco"] = {
            "beszel": True,
            "cluster": "mbk",
            "network": "mbk",
            "location": "mbk-taco",
            "name": "Taco",
            "fqdn": "taco.mbk.example.net",
            "type": "vm",
        }
        providers = inventory
        providers["providers"].update(
            {
                "cloudflare": {
                    "description": "Cloudflare Tunnel",
                    "icon": "cloudflare",
                    "name": "Cloudflare Tunnel",
                    "widget": {
                        "type": "cloudflared",
                        "key": "{{HOMEPAGE_VAR_CLOUDFLARE_API_TOKEN}}",
                    },
                },
                "tailscale": {
                    "description": "VPN",
                    "icon": "tailscale",
                    "name": "Tailscale",
                    "widget": {
                        "type": "tailscale",
                        "key": "{{HOMEPAGE_FILE_TAILSCALE_API_TOKEN}}",
                    },
                },
            }
        )
        for name in ("Cloudflare", "Tailscale"):
            providers["providers"][name.lower()].update(
                {
                    "name": name,
                    "description": name,
                    "icon": name.lower(),
                    "url": f"https://{name.lower()}.example.net",
                }
            )
        path.write_text(json.dumps(inventory))
        identities = self.directory / "infrastructure.json"
        identities.write_text(
            json.dumps(
                {
                    "cloudflare": {
                        "account_id": "account",
                        "tunnels": {
                            "saturn": "storage-tunnel",
                            "mbk": "cluster-tunnel",
                        },
                    },
                    "tailscale": {
                        "saturn": "storage-device",
                        "taco": {"id": "node-device", "ipv4": "100.64.0.10"},
                        "personal": {"id": "personal-device", "ipv4": "100.64.0.11"},
                    },
                }
            )
        )
        beszel = beszel_route()
        self.write_routes([beszel])
        result = self.render(
            HOMELAB_DIRECTORY=str(homelab), HOMELAB_INFRASTRUCTURE_FILE=str(identities)
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        services = self.services()
        self.assertNotIn("mbk-saturn", services)
        self.assertNotIn("mbk-sensor", services)
        groups = {
            name: {key: value for card in cards for key, value in card.items()}
            for name, cards in self.groups().items()
        }
        self.assertNotIn("Personal", groups)
        self.assertIn("Netboot", groups["Infrastructure"])
        self.assertIn("ESPHome", groups["Smart Home"])
        self.assertIn("Home Assistant", groups["Smart Home"])
        self.assertNotIn("widget", groups["Smart Home"]["Home Assistant"])
        self.assertEqual(
            groups["Overview"]["Home Assistant"]["widget"],
            groups["mbk-luna"]["Home Assistant"]["widget"],
        )
        # Taller cards end the Overview grid: TrueNAS adds pool rows to its widget.
        self.assertEqual(list(groups["Overview"])[-1], "TrueNAS")
        self.assertEqual(
            groups["Smart Home"]["Home Assistant"]["description"],
            "Smart Home & Automations • mbk-luna",
        )
        storage = groups["mbk-saturn"]
        # Larger cards lead: TrueNAS adds pool rows to its widget.
        self.assertEqual(
            list(storage), ["TrueNAS", "Beszel", "Cloudflare", "Tailscale", "Netboot"]
        )
        self.assertEqual(
            storage["Cloudflare"]["widget"]["fields"], ["origin_ip", "status"]
        )
        self.assertEqual(storage["TrueNAS"]["widget"]["type"], "truenas")
        self.assertTrue(storage["TrueNAS"]["widget"]["enablePools"])
        self.assertNotIn("widgets", storage["TrueNAS"])
        node = groups["mbk-taco"]
        self.assertEqual(list(node), ["Beszel", "Tailscale"])
        self.assertEqual(node["Beszel"]["widget"]["systemId"], "mbk-taco")
        self.assertEqual(
            node["Beszel"]["href"], "https://beszel.example.net/system/mbk-taco"
        )
        self.assertEqual(node["Tailscale"]["widget"]["deviceid"], "node-device")
        self.assertEqual(
            node["Tailscale"]["widget"]["fields"], ["address", "last_seen"]
        )
        self.assertEqual(
            groups["mbk"]["Cloudflare"]["widget"]["tunnelid"], "cluster-tunnel"
        )
        self.assertEqual(
            node["Tailscale"]["widget"]["key"], "{{HOMEPAGE_FILE_TAILSCALE_API_TOKEN}}"
        )
        self.assertEqual(
            storage["Tailscale"]["href"],
            "https://login.tailscale.com/admin/machines",
        )
        self.assertEqual(storage["Tailscale"]["widget"]["deviceid"], "storage-device")
        self.assertEqual(
            node["Tailscale"]["href"],
            "https://login.tailscale.com/admin/machines/100.64.0.10",
        )
        self.assertEqual(
            node["Beszel"]["widget"]["password"], "{{HOMEPAGE_VAR_BESZEL_PASSWORD}}"
        )
        self.assertEqual(
            node["Beszel"]["widget"]["fields"],
            ["cpu", "memory", "status", "updated"],
        )
        self.assertEqual(node["Beszel"]["weight"], -1)
        self.assertEqual(node["Beszel"]["icon"], "sh-beszel")
        layout = read_yaml(self.output / "settings.yaml")["layout"]
        self.assertEqual(layout["Servers"]["tab"], "Servers")
        server_groups = [
            key for key, value in layout["Servers"].items() if isinstance(value, dict)
        ]
        self.assertEqual(
            server_groups,
            [
                "mbk-luna",
                "mbk-nanokvm",
                "mbk-saturn",
                "mbk-slzb-06m",
                "mbk-sol",
                "mbk-taco",
                "syd-neptune",
            ],
        )
        for group in ["Infrastructure", "Operations", "Smart Home"]:
            self.assertEqual(layout["Home"]["tab"], "Home")
            self.assertIn(group, layout["Home"])
        before = (self.output / "services.yaml").read_bytes()
        identities.write_text("{broken json")
        self.assertNotEqual(
            self.render(
                HOMELAB_DIRECTORY=str(homelab),
                HOMELAB_INFRASTRUCTURE_FILE=str(identities),
            ).returncode,
            0,
        )
        self.assertEqual((self.output / "services.yaml").read_bytes(), before)

    def test_cluster_tools_support_multiple_nodes_without_inventing_placement(self):

        homelab = self.directory / "homelab"
        shutil.copytree(HOMELAB, homelab)
        path = homelab / "inventory.json"
        inventory = read_yaml(path)
        del inventory["machines"]["taco"]
        inventory["machines"]["node"] = {
            "cluster": "mbk",
            "location": "mbk-renamed",
            "name": "Node",
            "network": "mbk",
            "fqdn": "renamed.mbk.example.net",
            "type": "vm",
        }
        path.write_text(json.dumps(inventory))
        tool = route("Beszel", group="Operations", instance="inventory")
        tool["metadata"]["namespace"] = "beszel"
        self.write_routes([tool])
        result = self.render(HOMELAB_DIRECTORY=str(homelab))
        self.assertEqual(result.returncode, 0, result.stderr)
        local = self.groups()["mbk/node"][0]["Beszel"]
        self.assertEqual(local["namespace"], "beszel")
        self.assertEqual(local["app"], "beszel")
        layout = read_yaml(self.output / "settings.yaml")["layout"]
        self.assertEqual(layout["Clusters"]["tab"], "Clusters")
        self.assertIn("mbk/node", layout["Clusters"])
        self.assertEqual(layout["Home"]["tab"], "Home")
        self.assertIn("Servers", layout)
        before = (self.output / "services.yaml").read_bytes()
        inventory["machines"]["extra"] = {
            "cluster": "mbk",
            "type": "vm",
            "network": "mbk",
            "location": "mbk-extra",
            "name": "Extra",
        }
        path.write_text(json.dumps(inventory))
        self.assertEqual(self.render(HOMELAB_DIRECTORY=str(homelab)).returncode, 0)
        self.assertEqual((self.output / "services.yaml").read_bytes(), before)

    def test_native_node_widget_and_local_pod_stats_follow_cluster_selection(self):
        self.write_routes(
            [
                route("Local", **{"pod-selector": "app=local"}),
                route("Compact", showStats="false"),
            ],
        )
        for cluster in ("mbk", "syd"):
            with self.subTest(cluster=cluster):
                result = self.render(HOMEPAGE_CLUSTER=cluster)
                self.assertEqual(result.returncode, 0, result.stderr)
                widgets = read_yaml(self.output / "widgets.yaml")
                self.assertEqual(
                    widgets[0]["unifi_console"],
                    {
                        "password": "{{HOMEPAGE_VAR_UNIFI_PASSWORD}}",
                        "url": "https://sol.mbk.example.net",
                        "username": "{{HOMEPAGE_VAR_UNIFI_USERNAME}}",
                    },
                )
                kubernetes = next(
                    widget["kubernetes"] for widget in widgets if "kubernetes" in widget
                )
                self.assertEqual(kubernetes["cluster"]["label"], cluster)
                self.assertIn(
                    f'--homepage-cluster: "{cluster}"',
                    (self.output / "custom.css").read_text(),
                )
                for scope in ("cluster", "nodes"):
                    for option in ("cpu", "memory", "show", "showLabel"):
                        self.assertIs(kubernetes[scope][option], True)
                # Nodes are discovered by Homepage, never copied from host inventory.
                self.assertEqual(set(kubernetes), {"cluster", "nodes"})
                services = self.services()
                self.assertNotIn("showStats", services["Local"])
                self.assertEqual(services["Local"]["namespace"], "local")
                self.assertEqual(services["Local"]["podSelector"], "app=local")
                self.assertIs(services["Compact"]["showStats"], False)
                layout = read_yaml(self.output / "settings.yaml")["layout"]
                self.assertEqual(layout["Clusters"]["tab"], "Clusters")

    def test_live_placement_follows_rescheduling_selectors_and_unscheduled_apps(self):
        self.write_routes(
            [
                route("Reader", **{"pod-selector": "app in (reader,feeds)"}),
                route("Waiting"),
            ],
        )
        self.placements.write_text(
            json.dumps({"reader": ["venus", "saturn", "venus"], "waiting": []})
        )
        result = self.render()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            set(self.groups("Clusters")),
            {"mbk/venus", "mbk/saturn", "mbk/unscheduled"},
        )
        self.assertIn("Reader", self.groups("Clusters")["mbk/venus"][0])
        self.assertIn("Reader", self.groups("Clusters")["mbk/saturn"][0])
        for server in ("mbk-venus", "mbk-saturn"):
            self.assertTrue(
                any("Reader" in card for card in self.groups("Servers")[server])
            )
        self.assertNotIn(
            "Waiting",
            {
                name
                for cards in self.groups("Servers").values()
                for card in cards
                for name in card
            },
        )
        queries = [json.loads(line) for line in self.queries.read_text().splitlines()]
        self.assertTrue(any(query[-1] == "app in (reader,feeds)" for query in queries))
        self.placements.write_text(json.dumps({"reader": ["renamed"], "waiting": []}))
        self.assertEqual(self.render().returncode, 0)
        self.assertIn("mbk/renamed", self.groups("Clusters"))
        self.assertNotIn("mbk/venus", self.groups("Clusters"))
        before = (self.output / "services.yaml").read_bytes()
        self.placements.write_text(json.dumps({"reader": "fail"}))
        self.assertNotEqual(self.render().returncode, 0)
        self.assertEqual((self.output / "services.yaml").read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
