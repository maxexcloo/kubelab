"""Render Homepage's configuration from the rendered manifests and Homelab's inventory."""

import argparse
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "apps/base/homepage"
ANNOTATION = "gethomepage.dev/"
HOMELAB = "https://github.com/maxexcloo/homelab"
INVENTORY_URL = (
    "https://raw.githubusercontent.com/maxexcloo/homelab/{revision}/inventory.json"
)
# Flux builds the cluster settings from Homelab at the revision pinned here.
PIN = ROOT / "clusters/syd/settings/kustomization.yaml"
TABS = ("Home", "Clusters", "Servers")


def read_yaml(path):
    """Return every document in a YAML file."""
    documents = subprocess.check_output(
        ["yq", "ea", "--yaml-fix-merge-anchor-to-spec", "-o=json", "[.]", str(path)],
        text=True,
    )
    return [document for document in json.loads(documents) if document]


def to_yaml(value):
    # Homepage substitutes variables before it parses YAML. JSON's double quotes
    # suit more passwords than the single quotes a YAML writer would pick.
    return json.dumps(value, ensure_ascii=False, indent=2) + "\n"


def homelab_revision():
    """Read the Homelab commit that the cluster settings pin."""
    revisions = re.findall(
        rf"{re.escape(HOMELAB)}//\S+\?ref=([0-9a-f]{{40}})$",
        PIN.read_text("utf-8"),
        re.MULTILINE,
    )
    if len(revisions) != 1:
        raise ValueError(f"Expected one full Homelab commit SHA in {PIN}")
    return revisions[0]


def update_revision():
    """Pin Homelab's main in the cluster settings."""
    reference = subprocess.check_output(
        ["git", "ls-remote", "--exit-code", HOMELAB, "refs/heads/main"], text=True
    )
    content = PIN.read_text("utf-8")
    PIN.write_text(
        content.replace(homelab_revision(), reference.split()[0]), encoding="utf-8"
    )


def read_inventory(revision):
    """Read the local Homelab checkout when set, otherwise the pinned revision."""
    directory = os.environ.get("HOMELAB_DIRECTORY")
    if directory:
        return json.loads((Path(directory) / "inventory.json").read_text("utf-8"))
    with urllib.request.urlopen(
        INVENTORY_URL.format(revision=revision), timeout=30
    ) as response:
        return json.load(response)


# Manifests


def literal(value):
    """Unwrap values that app-template would otherwise treat as Helm templates."""
    value = re.sub(r'\{\{ "(\{\{\w+\}\})" \}\}', r"\1", value)
    if re.search(r"\{\{(?!HOMEPAGE_(?:FILE|VAR)_\w+\}\})", value):
        raise ValueError(f"Unsupported Helm template in a Homepage annotation: {value}")
    return value


def find_values(node, key):
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key and value:
                yield value
            else:
                yield from find_values(value, key)
    elif isinstance(node, list):
        for item in node:
            yield from find_values(item, key)


def placements(release, databases, nodes):
    """List the nodes a release's selectors and tolerations admit."""
    values = release["spec"].get("values") or {}
    # Releases without a selector follow their namespace's database primary.
    selectors = (
        list(find_values(values, "nodeSelector"))
        or list(find_values(databases, "nodeSelector"))
        or [{}]
    )
    tolerated = {
        item.get("key")
        for tolerations in find_values(values, "tolerations")
        for item in tolerations
    }
    return sorted(
        name
        for name, node in nodes.items()
        if set(node.get("taints") or []) <= tolerated
        and any(selector.items() <= node["labels"].items() for selector in selectors)
    )


def cluster_routes(cluster, resources, nodes):
    """Extract the enabled routes of one cluster, with the nodes that serve them."""
    releases = {
        (item["metadata"]["namespace"], item["metadata"]["name"]): item
        for item in resources
        if item["kind"] == "HelmRelease"
    }
    candidates = []
    for item in resources:
        metadata = item["metadata"]
        if item["kind"] == "HTTPRoute":
            candidates.append((metadata, metadata["namespace"], metadata["name"], None))
        elif item["kind"] == "HelmRelease":
            for name, route in (
                item["spec"].get("values", {}).get("route") or {}
            ).items():
                if route.get("enabled") is not False:
                    candidates.append((route, metadata["namespace"], name, item))

    routes = []
    for source, namespace, name, release in candidates:
        annotations = {
            key.removeprefix(ANNOTATION): literal(value)
            for key, value in (source.get("annotations") or {}).items()
            if key.startswith(ANNOTATION)
        }
        if annotations.pop("enabled", None) != "true":
            continue
        # A standalone route belongs to the release its name label identifies.
        label = (source.get("labels") or {}).get("app.kubernetes.io/name", name)
        release = release or releases.get((namespace, label))
        if release is None:
            raise ValueError(f"No HelmRelease serves HTTPRoute {namespace}/{name}")
        databases = [
            item["spec"]
            for item in resources
            if item["kind"] == "Cluster" and item["metadata"]["namespace"] == namespace
        ]
        hosts = placements(release, databases, nodes)
        if not hosts:
            raise ValueError(
                f"No {cluster} node admits HelmRelease {namespace}/{label}"
            )
        routes.append({"annotations": annotations, "cluster": cluster, "nodes": hosts})
    return routes


def read_routes(manifest_directory, clusters):
    """Aggregate enabled routes from every cluster's Flux Kustomizations."""
    manifests = Path(manifest_directory)
    routes = []
    for cluster_file in sorted((manifests / "clusters").glob("*.yaml")):
        cluster = cluster_file.stem
        if cluster not in clusters:
            raise ValueError(f"dashboard.yaml does not describe cluster {cluster}")
        paths = sorted(
            {
                item["spec"]["path"].removeprefix("./")
                for item in read_yaml(cluster_file)
                if item["kind"] == "Kustomization"
                and item["apiVersion"] == "kustomize.toolkit.fluxcd.io/v1"
            }
        )
        resources = [
            item for path in paths for item in read_yaml(manifests / f"{path}.yaml")
        ]
        routes += cluster_routes(cluster, resources, clusters[cluster]["nodes"])
    if not routes:
        raise ValueError("No enabled Homepage routes found")
    return routes


# Cards


def route_details(annotations):
    """Expand dotted annotations, decoding the values Homepage expects as JSON."""
    card = {}
    for key, value in annotations.items():
        if key in {"widget.fields", "widget.version"}:
            value = json.loads(value)
        *parents, last = key.split(".")
        node = card
        for parent in parents:
            node = node.setdefault(parent, {})
        node[last] = value
    return card


def route_cards(routes, machines):
    cards = []
    for route in routes:
        cluster = route["cluster"]
        details = route_details(route["annotations"])
        groups = [f"{cluster}/{node}" for node in route["nodes"]]

        home = {**copy.deepcopy(details), "tab": "Home", "location": cluster}
        home["description"] = f"{details['description']} • {', '.join(groups)}"
        for node in route["nodes"]:
            # Names such as "App (syd-saturn)" separate instances of one app.
            qualifier = f" ({cluster}-{node})"
            if qualifier in details["name"]:
                host = machines[node]["name"]
                if details["name"].endswith(qualifier):
                    home["name"] = details["name"].removesuffix(qualifier)
                    home["location"] = host
                else:
                    home["name"] = details["name"].replace(qualifier, f" ({host})")
        cards.append(home)

        details.pop("widget", None)
        for node, group in zip(route["nodes"], groups):
            name = details["name"].replace(f" ({cluster}-{node})", "")
            card = {**details, "name": name, "location": cluster}
            cards.append({**card, "tab": "Clusters", "group": group})
            cards.append(
                {**card, "tab": "Servers", "group": machines[node]["location"]}
            )
    return cards


def endpoint(inventory, key):
    """Reach a service by its machine's name when its own resolves to a LAN address."""
    service = inventory["services"][key]
    if service.get("dns_lan") is True:
        fqdn = inventory["machines"][service["machine"]]["fqdn"]
        return re.sub(r"://[^/:]+", f"://{fqdn}", service["url"], count=1)
    return service["url"]


def homelab_cards(inventory, dashboard):
    """Build cards for Homelab's services and the providers with a Homepage group."""
    cards = []
    for key, details in dashboard["providers"].items():
        provider = inventory["providers"][key]
        if "group" in details:
            card = {
                **copy.deepcopy(details),
                "href": provider["url"],
                "location": "",
                "name": provider["name"],
                "siteMonitor": provider["url"],
                "tab": "Home",
            }
            if "widget" in card:
                card["widget"]["url"] = provider["url"]
            cards.append(card)

    for key, details in dashboard["services"].items():
        service = inventory["services"][key]
        machine = inventory["machines"][service["machine"]]
        card = {
            **copy.deepcopy(details),
            "href": service["url"],
            "name": service["name"].removesuffix(f" ({machine['name']})"),
            "siteMonitor": endpoint(inventory, key),
        }
        if "widget" in card:
            card["widget"]["url"] = endpoint(inventory, key)
        cards.append(
            {
                **copy.deepcopy(card),
                "description": f"{details['description']} • {machine['location']}",
                "location": machine["name"],
                "tab": "Home",
            }
        )
        cards.append(
            {**card, "group": machine["location"], "location": "", "tab": "Servers"}
        )
    return cards


def variable(*parts):
    return "{{HOMEPAGE_VAR_" + "_".join(parts).upper().replace("-", "_") + "}}"


def monitoring_cards(inventory, dashboard, routes):
    """Build each machine's Beszel and Tailscale cards and each tunnel's Cloudflare card."""

    def provider_card(key, **values):
        details = copy.deepcopy(dashboard["providers"][key])
        card = {**details, "name": inventory["providers"][key]["name"], **values}
        return {
            **card,
            "location": "",
            "widget": {**details["widget"], **card["widget"]},
        }

    beszel_routes = [
        route for route in routes if route["annotations"].get("widget.type") == "beszel"
    ]
    if len(beszel_routes) != 1:
        raise ValueError("Beszel monitoring needs exactly one Beszel route")
    beszel = route_details(beszel_routes[0]["annotations"])

    cards = []
    for key, machine in inventory["machines"].items():
        # Homelab leaves personal devices untyped.
        if machine["type"] is None:
            continue
        location = machine["location"]
        if machine["beszel"]:
            card = copy.deepcopy(beszel)
            card.update(group=location, location="", tab="Servers")
            card["href"] += f"/system/{location}"
            card["widget"]["fields"] = ["cpu", "memory", "status", "updated"]
            card["widget"]["systemId"] = location
            cards.append(card)
        if machine["tailscale"]:
            cards.append(
                provider_card(
                    "tailscale",
                    group=location,
                    href="https://login.tailscale.com/admin/machines/"
                    + variable("tailscale", key, "ipv4"),
                    tab="Servers",
                    widget={
                        "deviceid": variable("tailscale", key, "id"),
                        "fields": ["address", "last_seen"],
                    },
                )
            )

    account = variable("cloudflare_account_id")
    for name in dashboard["cloudflare_tunnels"]:
        machine = inventory["machines"].get(name)
        if machine is None and name not in dashboard["clusters"]:
            raise ValueError(f"Cloudflare tunnel {name} is not a machine or cluster")
        tunnel = variable("cloudflare_tunnel", name, "id")
        cards.append(
            provider_card(
                "cloudflare",
                group=machine["location"] if machine else name,
                href=f"https://one.dash.cloudflare.com/{account}/networks/connectors/"
                f"cloudflare-tunnels/cfd_tunnel/{tunnel}",
                tab="Servers" if machine else "Clusters",
                widget={
                    "accountid": account,
                    "fields": ["origin_ip", "status"],
                    "tunnelid": tunnel,
                },
            )
        )
    return cards


def provider_group(inventory, dashboard):
    """Build Gatus health cards for the Providers tab."""
    gatus = inventory["providers"]["gatus"]["url"]
    probes = []
    for key, provider in inventory["providers"].items():
        details = dashboard["providers"][key]
        if provider["monitoring"]:
            probes.append((provider["name"], details["description"], provider, details))
        if "dns" in provider:
            probes.append((provider["dns"]["name"], "DNS Resolver", provider, details))

    cards = []
    for name, description, provider, details in sorted(
        probes, key=lambda probe: probe[0].lower()
    ):
        key = "providers_" + re.sub(r"[ /_,.#+&]", "-", name.lower())
        cards.append(
            {
                name: {
                    "description": description,
                    "href": provider["url"],
                    "icon": details["icon"],
                    "id": f"provider-{key}",
                    "widget": {
                        "type": "customapi",
                        "url": f"{gatus}/api/v1/endpoints/{key}/statuses?page=1&pageSize=1",
                        "refreshInterval": 30000,
                        "mappings": [
                            {
                                "field": "results.0.success",
                                "label": "Status",
                                "remap": [
                                    {"value": True, "to": "Online"},
                                    {"value": False, "to": "Offline"},
                                    {"any": True, "to": "Unknown"},
                                ],
                            },
                            {
                                "field": "results.0.duration",
                                "label": "Response",
                                "format": "number",
                                "scale": 0.000001,
                                "suffix": "ms",
                            },
                        ],
                    },
                }
            }
        )
    return {"Providers": cards}


# Configuration


def arrange(cards):
    """Name, order and group cards into Homepage's nested tabs."""
    by_name = defaultdict(list)
    for card in cards:
        by_name[card["tab"], card["group"], card["name"]].append(card)
    for matches in by_name.values():
        if len(matches) > 1:
            for card in matches:
                if card["location"]:
                    card["name"] += f" ({card['location']})"

    overview = []
    for card in cards:
        widget = card.get("widget") or {}
        size = bool(widget) + bool(widget.get("enablePools"))
        card["weight"] = -size
        if card["tab"] == "Home":
            if widget:
                overview.append({**card, "group": "Overview", "weight": size})
            card.pop("widget", None)
            card["weight"] = 0

    tabs = defaultdict(lambda: defaultdict(dict))
    for card in sorted(
        cards + overview,
        key=lambda card: (
            card["group"] != "Overview",
            card["group"],
            card["weight"],
            card["name"].lower(),
        ),
    ):
        details = {
            key: value
            for key, value in card.items()
            if key not in {"group", "location", "name", "tab"}
        }
        group = tabs[card["tab"]][card["group"]]
        if card["name"] in group:
            raise ValueError(f"Duplicate card {card['group']}/{card['name']}")
        group[card["name"]] = details
    return [
        {
            tab: [
                {group: [{name: details} for name, details in items.items()]}
                for group, items in tabs[tab].items()
            ]
        }
        for tab in TABS
        if tab in tabs
    ]


def build_settings(base, services):
    """Derive the layout's tabs and columns from the rendered groups."""
    settings = copy.deepcopy(base)
    preferences = settings["layout"]
    layout = {}
    for entry in services:
        for tab, groups in entry.items():
            if tab not in TABS:
                continue
            layout[tab] = {"columns": 1, "header": False, "style": "row", "tab": tab}
            for name in (name for group in groups for name in group):
                layout[tab][name] = {
                    "columns": 2 if tab == "Servers" else 4,
                    "style": "row",
                    **preferences.get(name, {}),
                }
    layout["Providers"] = preferences["Providers"]
    settings["layout"] = {
        tab: layout[tab]
        for tab in ("Home", "Clusters", "Providers", "Servers")
        if tab in layout
    }
    return settings


def resolve_endpoints(value, inventory):
    """Resolve homelab://machine/service references."""
    if isinstance(value, dict):
        return {key: resolve_endpoints(item, inventory) for key, item in value.items()}
    if isinstance(value, list):
        return [resolve_endpoints(item, inventory) for item in value]
    if isinstance(value, str) and value.startswith("homelab://"):
        return inventory["services"][value.removeprefix("homelab://")]["url"]
    return value


def render(routes, inventory, dashboard, settings, widgets):
    services = arrange(
        homelab_cards(inventory, dashboard)
        + monitoring_cards(inventory, dashboard, routes)
        + route_cards(routes, inventory["machines"])
    )
    services.append(provider_group(inventory, dashboard))
    return {
        "services.yaml": services,
        "settings.yaml": build_settings(settings, services),
        "widgets.yaml": resolve_endpoints(widgets, inventory),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifests", nargs="?", help="render_manifests.sh output")
    parser.add_argument(
        "--check", action="store_true", help="fail if the committed files are stale"
    )
    parser.add_argument(
        "--update", action="store_true", help="pin Homelab's main before rendering"
    )
    arguments = parser.parse_args()
    if arguments.check and arguments.update:
        parser.error("--check and --update are mutually exclusive")
    if arguments.manifests and arguments.update:
        parser.error("--update renders the manifests again, so it takes none")

    # The manifests include Homelab's cluster settings, so move the pin first.
    if arguments.update:
        update_revision()

    with tempfile.TemporaryDirectory(prefix="kubelab-homepage.") as temporary:
        manifests = arguments.manifests
        if manifests is None:
            manifests = temporary
            subprocess.run(
                [ROOT / "scripts/render_manifests.sh", manifests], check=True, cwd=ROOT
            )
        (dashboard,) = read_yaml(APP / "dashboard.yaml")
        routes = read_routes(manifests, dashboard["clusters"])

    files = render(
        routes,
        read_inventory(homelab_revision()),
        dashboard,
        json.loads((APP / "settings.json").read_text("utf-8")),
        json.loads((APP / "widgets.json").read_text("utf-8")),
    )
    stale = []
    for name, value in files.items():
        path = APP / "generated" / name
        content = to_yaml(value)
        if path.exists() and path.read_text("utf-8") == content:
            continue
        stale.append(name)
        if not arguments.check:
            path.parent.mkdir(exist_ok=True)
            path.write_text(content, encoding="utf-8")
    if arguments.check and stale:
        sys.exit(
            f"Homepage's {', '.join(stale)} is out of date; run mise run render:homepage"
        )


if __name__ == "__main__":
    main()
