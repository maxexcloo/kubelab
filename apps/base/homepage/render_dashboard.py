"""Render Homepage configuration from cluster HTTPRoutes and Homelab inventory."""

import copy
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

ENDPOINT_RE = re.compile(
    r"^homelab://(?P<network>[a-z0-9-]+)/(?P<machine>[a-z0-9-]+)/(?P<service>[a-z0-9-]+)(?P<suffix>/.*)?$"
)
REMOTE_ROUTES_URL_TEMPLATE = (
    "https://homepage.{cluster}.excloo.dev/dashboard/routes.json"
)
YAML_PLAIN_RE = re.compile(r"^[A-Za-z0-9_./:-][A-Za-z0-9_./:@ +-]*$")
YAML_RESERVED = {"true", "false", "null", "yes", "no", "on", "off", "~"}


def _parse_scalar(text):
    value = text.strip()
    if not value or value in {"null", "~"}:
        return None
    if value == "true":
        return True
    if value == "false":
        return False
    if (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    ):
        if value[0] == '"':
            return json.loads(value)
        return value[1:-1].replace("''", "'")
    try:
        return int(value)
    except ValueError:
        pass
    try:
        return float(value)
    except ValueError:
        return value


def load_simple_yaml(text):
    """Parse the small subset of YAML used by Homepage source configs."""
    tokens = []
    for raw in text.splitlines():
        stripped = raw.lstrip(" ")
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw) - len(stripped)
        tokens.append((indent, stripped))

    def parse_block(index, min_indent):
        if index >= len(tokens):
            return None, index
        indent, line = tokens[index]
        if line.startswith("- ") or line == "-":
            items = []
            while index < len(tokens) and tokens[index][0] == indent:
                _, cur = tokens[index]
                if not (cur.startswith("- ") or cur == "-"):
                    break
                rest = cur[2:].strip() if cur.startswith("- ") else ""
                index += 1
                if not rest:
                    item, index = parse_block(index, indent + 1)
                    items.append(item)
                elif ":" in rest and not rest.startswith(('"', "'")):
                    key, _, val = rest.partition(":")
                    entry = {}
                    val = val.strip()
                    if val:
                        entry[key.strip()] = _parse_scalar(val)
                    elif index < len(tokens) and tokens[index][0] > indent:
                        entry[key.strip()], index = parse_block(index, indent + 1)
                    else:
                        entry[key.strip()] = None
                    if index < len(tokens) and tokens[index][0] > indent:
                        extra, index = parse_block(index, indent + 1)
                        if isinstance(extra, dict):
                            entry.update(extra)
                    items.append(entry)
                else:
                    items.append(_parse_scalar(rest))
            return items, index

        mapping = {}
        while index < len(tokens) and tokens[index][0] == indent:
            _, cur = tokens[index]
            if cur.startswith("- "):
                break
            key, _, val = cur.partition(":")
            key = key.strip()
            val = val.strip()
            index += 1
            if val:
                mapping[key] = _parse_scalar(val)
            elif index < len(tokens) and tokens[index][0] > indent:
                mapping[key], index = parse_block(index, indent + 1)
            else:
                mapping[key] = None
        return mapping, index

    data, _ = parse_block(0, 0)
    return data


def _format_scalar(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    text = str(value)
    if (
        text
        and text.lower() not in YAML_RESERVED
        and YAML_PLAIN_RE.match(text)
        and ": " not in text
        and not text.endswith(":")
        and not text.startswith(("-", " ", "#"))
    ):
        try:
            float(text)
        except ValueError:
            return text
    return json.dumps(text, ensure_ascii=False)


def dump_yaml(value, indent=0):
    """Serialize Python structures to clean YAML."""
    prefix = " " * indent
    if isinstance(value, dict):
        if not value:
            return "{}"
        lines = []
        for key, item in value.items():
            key_text = _format_scalar(str(key))
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{prefix}{key_text}:")
                lines.append(dump_yaml(item, indent + 2))
            else:
                scalar = (
                    "{}"
                    if isinstance(item, dict)
                    else "[]"
                    if isinstance(item, list)
                    else _format_scalar(item)
                )
                lines.append(f"{prefix}{key_text}: {scalar}")
        return "\n".join(lines)
    if isinstance(value, list):
        if not value:
            return "[]"
        lines = []
        for item in value:
            if isinstance(item, dict) and item:
                rendered = dump_yaml(item, indent + 2).splitlines()
                lines.append(f"{prefix}- {rendered[0].lstrip()}")
                lines.extend(rendered[1:])
            elif isinstance(item, list) and item:
                lines.append(f"{prefix}-")
                lines.append(dump_yaml(item, indent + 2))
            else:
                scalar = (
                    "{}"
                    if isinstance(item, dict)
                    else "[]"
                    if isinstance(item, list)
                    else _format_scalar(item)
                )
                lines.append(f"{prefix}- {scalar}")
        return "\n".join(lines)
    return f"{prefix}{_format_scalar(value)}"


def set_nested(target, path, value):
    node = target
    for part in path[:-1]:
        node = node.setdefault(part, {})
    node[path[-1]] = value


def resolve_endpoints(value, inventory, infra):
    """Resolve homelab://network/machine/service[/suffix] references."""
    if isinstance(value, list):
        return [resolve_endpoints(item, inventory, infra) for item in value]
    if isinstance(value, dict):
        return {k: resolve_endpoints(v, inventory, infra) for k, v in value.items()}
    if not isinstance(value, str) or not value.startswith("homelab://"):
        return value
    match = ENDPOINT_RE.match(value)
    if not match:
        raise ValueError(f"Missing or invalid endpoint reference: {value}")
    network = match.group("network")
    machine_key = match.group("machine")
    service_key = match.group("service")
    suffix = match.group("suffix") or ""
    machine = (inventory.get("machines") or {}).get(machine_key)
    service = (inventory.get("services") or {}).get(f"{machine_key}/{service_key}")
    if not machine or machine.get("network") != network or not service:
        raise ValueError(f"Missing or invalid endpoint reference: {value}")
    url = service["url"]
    if service.get("dns_lan") is True:
        url = re.sub(r"://[^/:]+", f"://{machine['fqdn']}", url, count=1)
    # Published Tailscale hosts are needed for HTTP; HTTPS keeps its certificate DNS.
    published_host = (infra.get("hosts") or {}).get(machine_key) or ""
    if (
        service.get("hostname") is None
        and service.get("scheme") == "http"
        and published_host
    ):
        url = re.sub(r"^http://[^/:]+", f"http://{published_host}", url, count=1)
    if suffix:
        url = url.rstrip("/") + suffix
    return url


def build_machine_services(inventory, infra, beszel_routes):
    """Build grouped external, management, monitoring and tunnel service cards."""
    providers = inventory.get("providers") or {}

    def pick_provider(name, fields, icon_override=None):
        source = providers.get(name) or {}
        entry = {
            k: copy.deepcopy(source[k])
            for k in ("description", "icon", "name", "widget")
            if k in source
        }
        if icon_override is not None:
            entry["icon"] = icon_override
        if entry.get("widget") is not None:
            entry["widget"]["fields"] = list(fields)
        return entry

    cloudflare = pick_provider("cloudflare", ["origin_ip", "status"])
    tailscale = pick_provider(
        "tailscale", ["address", "last_seen"], icon_override="tailscale-light"
    )

    all_services = inventory.get("services") or {}
    hosts = []
    host_index = {}
    for key, machine in (inventory.get("machines") or {}).items():
        machine_services = {
            svc_key.split("/", 1)[1]: svc
            for svc_key, svc in all_services.items()
            if svc.get("machine") == key
        }
        host = {
            "key": key,
            "network": machine.get("network"),
            "machine": {**machine, "services": machine_services},
            "reference": f"homelab://{machine.get('network')}/{key}/management",
        }
        hosts.append(host)
        host_index.setdefault(host["network"], {})[key] = host

    # Grouped providers and services become Home cards; widgets default to the card's URL.
    raw_existing = []
    for provider in providers.values():
        if provider.get("group") is not None:
            card = {
                "description": provider.get("description"),
                "icon": provider.get("icon"),
                "name": provider.get("name"),
                "group": provider.get("group"),
                "href": provider.get("url"),
                "siteMonitor": provider.get("url"),
            }
            if "widget" in provider:
                card["widget"] = copy.deepcopy(provider["widget"])
            raw_existing.append(card)
    for host in hosts:
        if host["machine"].get("type") is None:
            continue
        for svc_key, svc in host["machine"]["services"].items():
            if svc.get("group") is None and not (
                svc_key != "management"
                and (svc.get("description") is not None or svc.get("icon") is not None)
            ):
                continue
            ref = f"homelab://{host['network']}/{host['key']}/{svc_key}"
            card = {
                "description": svc.get("description"),
                "icon": svc.get("icon"),
                "name": svc.get("name") or svc_key,
                "group": svc.get("group") or "Infrastructure",
                "href": ref,
                "siteMonitor": svc.get("siteMonitor") or ref,
            }
            if "widget" in svc:
                card["widget"] = copy.deepcopy(svc["widget"])
            raw_existing.append(card)

    existing = []
    for card in raw_existing:
        if card.get("widget") is not None:
            card["widget"] = {"url": card["href"], **card["widget"]}
        variants = [card]
        if card["group"] != "Servers" and (card.get("href") or "").startswith(
            "homelab://"
        ):
            variants.append({**copy.deepcopy(card), "group": "Servers"})
        for variant in variants:
            href = variant.get("href") or ""
            if href.startswith("homelab://"):
                parts = href.removeprefix("homelab://").split("/")
                host = host_index[parts[0]][parts[1]]
                if variant["group"] != "Servers":
                    variant["description"] = (
                        f"{variant['description']} • {host['machine']['location']}"
                    )
                else:
                    variant["group"] = host["machine"]["location"]
                suffix = f" ({host['machine']['name']})"
                if variant["name"].endswith(suffix):
                    variant["name"] = variant["name"].removesuffix(suffix)
            existing.append(variant)

    existing_hrefs = {card.get("href") for card in existing}
    management = []
    for host in hosts:
        panel = host["machine"]["services"].get("management")
        if (
            host["machine"].get("type") is None
            or panel is None
            or host["reference"] in existing_hrefs
        ):
            continue
        management.append(
            {
                "name": panel.get("name") or host["machine"].get("name"),
                "group": host["machine"]["location"],
                "description": panel.get("description"),
                "icon": panel.get("icon"),
                "href": host["reference"],
                "siteMonitor": panel.get("siteMonitor") or host["reference"],
            }
        )

    beszel = None
    if len(beszel_routes) == 1:
        parsed = {}
        for k, v in (beszel_routes[0].get("annotations") or {}).items():
            if k.startswith("gethomepage.dev/"):
                set_nested(parsed, k.removeprefix("gethomepage.dev/").split("."), v)
        if isinstance(parsed.get("widget"), dict) and "version" in parsed["widget"]:
            parsed["widget"]["version"] = json.loads(str(parsed["widget"]["version"]))
        beszel = {
            k: parsed[k]
            for k in ("description", "href", "icon", "name", "widget")
            if k in parsed
        }

    monitoring = []
    tailscale_infra = infra.get("tailscale") or {}
    for host in hosts:
        if host["machine"].get("type") is None:
            continue
        location = host["machine"]["location"]
        if host["machine"].get("beszel") is True:
            if beszel is None:
                raise RuntimeError("Beszel monitoring needs exactly one Beszel route")
            card = copy.deepcopy(beszel)
            card["href"] = f"{card['href']}/system/{location}"
            card["widget"] = {
                **card["widget"],
                "systemId": location,
                "fields": ["cpu", "memory", "status", "updated"],
            }
            card["group"] = location
            monitoring.append(card)
        device_entry = tailscale_infra.get(host["key"])
        if device_entry is not None and tailscale.get("widget") is not None:
            device = (
                device_entry if isinstance(device_entry, dict) else {"id": device_entry}
            )
            if device.get("id"):
                card = copy.deepcopy(tailscale)
                ipv4 = device.get("ipv4") or ""
                card["href"] = (
                    f"https://login.tailscale.com/admin/machines/{ipv4}"
                    if ipv4
                    else "https://login.tailscale.com/admin/machines"
                )
                card["widget"] = {**card["widget"], "deviceid": device["id"]}
                card["group"] = location
                monitoring.append(card)

    tunnels = []
    cf_infra = infra.get("cloudflare") or {}
    hosts_by_key = {host["key"]: host for host in hosts}
    for name, tunnel_id in (cf_infra.get("tunnels") or {}).items():
        if tunnel_id is None or cloudflare.get("widget") is None:
            continue
        host = hosts_by_key.get(name)
        if host is not None and host["machine"].get("type") is None:
            continue
        account_id = cf_infra["account_id"]
        card = copy.deepcopy(cloudflare)
        card["group"] = host["machine"]["location"] if host else name
        card["href"] = (
            f"https://one.dash.cloudflare.com/{account_id}/networks/connectors/"
            f"cloudflare-tunnels/cfd_tunnel/{tunnel_id}"
        )
        card["widget"] = {
            **card["widget"],
            "accountid": account_id,
            "tunnelid": tunnel_id,
        }
        tunnels.append(card)

    combined = existing + management + monitoring + tunnels
    combined.sort(key=lambda c: (c["group"], c["name"].lower()))
    grouped = defaultdict(list)
    for card in combined:
        entry = {k: v for k, v in card.items() if k not in {"name", "group"}}
        grouped[card["group"]].append({card["name"]: entry})
    result = [{group: cards} for group, cards in grouped.items()]
    return resolve_endpoints(result, inventory, infra)


def build_provider_widgets(inventory):
    """Build Gatus provider health widgets for the Providers tab."""
    providers = inventory.get("providers") or {}
    gatus = providers["gatus"]["url"]
    probes = []
    for provider in providers.values():
        if provider.get("monitoring") is not False:
            probes.append(
                {
                    "probe": provider["name"],
                    "description": provider.get("description") or "External Monitoring",
                    "provider": provider,
                }
            )
        dns = provider.get("dns")
        if dns is not None:
            probes.append(
                {
                    "probe": dns.get("name") or f"{provider['name']} DNS",
                    "description": "DNS Resolver",
                    "provider": provider,
                }
            )
    probes.sort(key=lambda p: p["probe"].lower())
    cards = []
    for item in probes:
        key = "providers_" + re.sub(r"[ /_,.#+&]", "-", item["probe"].lower())
        provider = item["provider"]
        cards.append(
            {
                item["probe"]: {
                    "description": item["description"],
                    "href": provider.get("url") or f"{gatus}/endpoints/{key}",
                    "icon": provider.get("icon") or "mdi-cloud",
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
    return [{"Providers": cards}]


def build_dashboard_services(routes, external_services, inventory, local_cluster):
    """Combine Kubernetes routes and external services into tabbed Homepage groups."""
    machines = inventory.get("machines") or {}
    host_names = {
        m["location"]: m["name"] for m in machines.values() if m.get("type") is not None
    }
    cluster_names = {r["cluster"] for r in routes}

    applications = []
    for route in routes:
        cluster = route["cluster"]
        cluster_groups = route.get("clusterGroups") or []
        views = [(False, route["annotations"])] + [
            (True, {**route["annotations"], "gethomepage.dev/group": group})
            for group in cluster_groups
        ]
        for cluster_view, anns in views:
            raw = {
                k.removeprefix("gethomepage.dev/"): v
                for k, v in anns.items()
                if k.startswith("gethomepage.dev/")
            }
            raw.pop("enabled", None)
            raw.pop("instance", None)
            raw["tab"] = "Clusters" if cluster_view else "Home"
            if cluster == local_cluster:
                raw["app"] = (
                    raw.get("app")
                    or (route.get("labels") or {}).get("app.kubernetes.io/name")
                    or route["name"]
                )
                raw["namespace"] = route["namespace"]
                if raw.get("pod-selector") is not None:
                    raw["podSelector"] = raw["pod-selector"]
                raw.pop("siteMonitor", None)
            else:
                raw.pop("app", None)
                raw.pop("showStats", None)
                raw["siteMonitor"] = (
                    raw.get("siteMonitor")
                    or route["annotations"].get("monitoring.excloo.dev/url")
                    or raw.get("href")
                )
                mon_path = route["annotations"].get("monitoring.excloo.dev/path")
                if mon_path is not None:
                    raw["siteMonitor"] = f"https://{route['hostnames'][0]}{mon_path}"
            raw.pop("pod-selector", None)
            description = raw.get("description") or ""
            if not cluster_view:
                parts = [p for p in (description, ", ".join(cluster_groups)) if p]
                description = " • ".join(parts)
            raw["description"] = description

            card = {}
            for k, v in raw.items():
                set_nested(card, k.split("."), v)
            widget = card.get("widget")
            if isinstance(widget, dict):
                if "version" in widget:
                    widget["version"] = json.loads(str(widget["version"]))
                if "fields" in widget:
                    widget["fields"] = json.loads(str(widget["fields"]))
            if "showStats" in card:
                card["showStats"] = json.loads(str(card["showStats"]))
            if not cluster_view and route.get("homeName") is not None:
                card["name"] = route["homeName"]
            if cluster_view:
                card.pop("widget", None)
                card.pop("widgets", None)

            card["location"] = cluster
            if cluster_view or len(cluster_groups) == 1:
                placement_str = card["group"] if cluster_view else cluster_groups[0]
                placement = placement_str.split("/")
                host_name = (machines.get(placement[1]) or {}).get("name")
                qualifier = "-".join(placement) + ")"
                name_parts = card["name"].split(" (")
                if cluster_view:
                    card["name"] = " (".join(p for p in name_parts if p != qualifier)
                elif host_name is not None:
                    if name_parts[-1] == qualifier:
                        card["name"] = " (".join(name_parts[:-1])
                        card["location"] = host_name
                    else:
                        card["name"] = " (".join(
                            f"{host_name})" if p == qualifier else p for p in name_parts
                        )
            applications.append(card)
            if card["tab"] == "Clusters":
                node = card["group"].split("/")[1]
                machine = machines.get(node)
                if machine and machine.get("type") is not None:
                    applications.append(
                        {
                            **copy.deepcopy(card),
                            "tab": "Servers",
                            "group": machine["location"],
                        }
                    )

    external = []
    for group_entry in external_services:
        for group_name, entries in group_entry.items():
            for entry in entries:
                for name, values in entry.items():
                    desc_parts = (values.get("description") or "").split(" • ")
                    raw_location = " • ".join(desc_parts[1:])
                    tab = (
                        "Clusters"
                        if group_name in cluster_names
                        else "Servers"
                        if group_name in host_names
                        else "Home"
                    )
                    external.append(
                        {
                            **copy.deepcopy(values),
                            "group": group_name,
                            "name": name,
                            "location": host_names.get(raw_location, raw_location),
                            "tab": tab,
                        }
                    )

    # Deduplicate routes per (tab, group, name, location), keeping first seen.
    seen = set()
    unique_cards = []
    for card in external + applications:
        dedup_key = (card["tab"], card["group"], card["name"], card["location"])
        if dedup_key not in seen:
            seen.add(dedup_key)
            unique_cards.append(card)

    by_name = defaultdict(list)
    for card in unique_cards:
        by_name[(card["tab"], card["group"], card["name"])].append(card)

    cards = []
    for group_cards in by_name.values():
        if len(group_cards) > 1:
            for card in group_cards:
                if card["location"]:
                    card["name"] = f"{card['name']} ({card['location']})"
        for card in group_cards:
            card.pop("location", None)
            cards.append(card)

    overview = []
    for card in cards:
        widget = card.get("widget")
        size = (
            (1 if widget is not None else 0)
            + len(card.get("widgets") or [])
            + (
                1
                if isinstance(widget, dict) and widget.get("enablePools") is True
                else 0
            )
        )
        if card["tab"] == "Home":
            if size > 0:
                overview.append(
                    {**copy.deepcopy(card), "group": "Overview", "weight": size}
                )
            card.pop("widget", None)
            card.pop("widgets", None)
            size = 0
        card["weight"] = -size
    cards.extend(overview)

    cards.sort(key=lambda c: (c["tab"], c["group"], c["weight"], c["name"].lower()))
    tabs = defaultdict(lambda: defaultdict(list))
    for card in cards:
        tab = card["tab"]
        group = card["group"]
        name = card["name"]
        payload = {k: v for k, v in card.items() if k not in {"name", "group", "tab"}}
        tabs[tab][group].append({name: payload})

    result = []
    for tab in sorted(tabs):
        groups = tabs[tab]
        if tab == "Servers":
            ordered_groups = sorted(groups)
        else:
            ordered_groups = (["Overview"] if "Overview" in groups else []) + sorted(
                g for g in groups if g != "Overview"
            )
        result.append({tab: [{g: groups[g]} for g in ordered_groups]})
    return result


def build_settings(base_settings, services):
    """Derive Homepage layout tabs and columns from rendered service groups."""
    settings = copy.deepcopy(base_settings)
    preferences = settings.get("layout") or {}
    by_tab = {}
    for entry in services:
        for tab, groups in entry.items():
            by_tab[tab] = groups

    layout = {}
    for tab in ("Home", "Clusters", "Servers"):
        groups = by_tab.get(tab) or []
        if not groups:
            continue
        tab_layout = {"columns": 1, "header": False, "style": "row", "tab": tab}
        for group_entry in groups:
            for group_name in group_entry:
                merged = {
                    "columns": 2 if tab == "Servers" else 4,
                    "style": "row",
                    **(preferences.get(group_name) or {}),
                }
                merged.pop("tab", None)
                tab_layout[group_name] = merged
        layout[tab] = tab_layout
    if "Providers" in preferences:
        layout["Providers"] = preferences["Providers"]
    settings["layout"] = {
        tab: layout[tab]
        for tab in ("Home", "Clusters", "Providers", "Servers")
        if tab in layout
    }
    return settings


def fetch_local_routes(kubectl, cluster):
    """Query enabled HTTPRoutes and resolve their live pod node placements."""
    raw = subprocess.check_output(
        [kubectl, "get", "httproutes", "--all-namespaces", "--output", "json"],
        text=True,
    )
    items = json.loads(raw)["items"]
    routes = []
    for item in items:
        metadata = item.get("metadata") or {}
        anns = metadata.get("annotations") or {}
        if anns.get("gethomepage.dev/enabled") != "true":
            continue
        filtered = {
            k: v
            for k, v in anns.items()
            if k.startswith(("gethomepage.dev/", "monitoring.excloo.dev/"))
        }
        route = {
            "annotations": filtered,
            "hostnames": (item.get("spec") or {}).get("hostnames") or [],
            "labels": metadata.get("labels") or {},
            "name": metadata["name"],
            "namespace": metadata["namespace"],
        }
        # Minilab prefixes its route names, which the Home group already states.
        if filtered.get("gethomepage.dev/group") == "Minilab":
            filtered["gethomepage.dev/group"] = "Mini"
            route["homeName"] = re.sub(
                r"^[^:]*: ", "", filtered["gethomepage.dev/name"]
            )
        routes.append(route)
    if not routes:
        raise RuntimeError("No enabled HTTPRoutes found")

    selectors = {}
    for route in routes:
        anns = route["annotations"]
        selector = anns.get("gethomepage.dev/pod-selector") or (
            "app.kubernetes.io/name="
            + (
                anns.get("gethomepage.dev/app")
                or route["labels"].get("app.kubernetes.io/name")
                or route["name"]
            )
        )
        route["_selector"] = selector
        selectors.setdefault((route["namespace"], selector), None)

    jsonpath = (
        'jsonpath={range .items[?(@.status.phase=="Running")]}{.spec.nodeName}{"\\n"}{end}'
        '{range .items[?(@.status.phase=="Pending")]}{.spec.nodeName}{"\\n"}{end}'
    )
    for namespace, selector in selectors:
        output = subprocess.check_output(
            [
                kubectl,
                "--namespace",
                namespace,
                "get",
                "pods",
                "--output",
                jsonpath,
                "--selector",
                selector,
            ],
            text=True,
        )
        nodes = sorted({line.strip() for line in output.splitlines() if line.strip()})
        selectors[(namespace, selector)] = nodes or ["unscheduled"]

    for route in routes:
        nodes = selectors[(route["namespace"], route.pop("_selector"))]
        route["clusterGroups"] = [f"{cluster}/{node}" for node in nodes]
    return routes


def fetch_remote_routes(cluster):
    """Fetch published routes from a peer cluster, returning None if unavailable."""
    template = os.environ.get("HOMEPAGE_REMOTE_ROUTES_URL", REMOTE_ROUTES_URL_TEMPLATE)
    url = template.format(cluster=cluster)
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            data = json.loads(response.read().decode("utf-8"))
        if isinstance(data, list) and data:
            return data
    except (OSError, ValueError, urllib.error.URLError):
        pass
    print(
        f"Skipping cluster {cluster}: its Homepage routes are unavailable",
        file=sys.stderr,
    )
    return None


def publish_file(target_dir, filename, content_bytes):
    target = Path(target_dir) / filename
    if target.exists() and target.read_bytes() == content_bytes:
        return
    fd, staged = tempfile.mkstemp(prefix=f"{filename}.", dir=target_dir)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content_bytes)
        os.chmod(staged, 0o644)
        os.replace(staged, target)
    except BaseException:
        if os.path.exists(staged):
            os.unlink(staged)
        raise


def require_env(name):
    value = os.environ.get(name, "")
    if not value:
        raise RuntimeError(f"{name} is required")
    return value


def render_dashboard(source_dir, output_dir, publish_dir):
    homelab_dir = require_env("HOMELAB_DIRECTORY")
    cluster = require_env("HOMEPAGE_CLUSTER")
    kubectl = require_env("KUBECTL")
    infra_file = require_env("HOMELAB_INFRASTRUCTURE_FILE")

    inventory = json.loads((Path(homelab_dir) / "inventory.json").read_text("utf-8"))
    infra = json.loads(Path(infra_file).read_text("utf-8"))
    local_routes = fetch_local_routes(kubectl, cluster)

    all_routes = [{**copy.deepcopy(r), "cluster": cluster} for r in local_routes]
    for peer in sorted(inventory.get("clusters") or {}):
        if peer == cluster:
            continue
        remote = fetch_remote_routes(peer)
        if remote is not None:
            all_routes.extend({**r, "cluster": peer} for r in remote)

    beszel_routes = [r for r in all_routes if r.get("namespace") == "beszel"]
    external_services = build_machine_services(inventory, infra, beszel_routes)
    services = build_dashboard_services(
        all_routes, external_services, inventory, cluster
    ) + build_provider_widgets(inventory)

    source = Path(source_dir)
    widgets = load_simple_yaml((source / "widgets.yaml").read_text("utf-8"))
    for widget in widgets:
        if isinstance(widget, dict) and "kubernetes" in widget:
            widget["kubernetes"]["cluster"]["label"] = cluster
    widgets = resolve_endpoints(widgets, inventory, infra)

    base_settings = load_simple_yaml((source / "settings.yaml").read_text("utf-8"))
    settings = build_settings(base_settings, services)

    custom_css = (
        (source / "custom.css").read_text("utf-8")
        + f'\n:root {{ --homepage-cluster: "{cluster}"; }}\n'
    ).encode("utf-8")

    staged_files = {
        "custom.css": custom_css,
        "custom.js": (source / "custom.js").read_bytes(),
        "docker.yaml": (source / "docker.yaml").read_bytes(),
        "kubernetes.yaml": (source / "kubernetes.yaml").read_bytes(),
        "widgets.yaml": (dump_yaml(widgets) + "\n").encode("utf-8"),
        "bookmarks.yaml": b"[]\n",
        "services.yaml": (dump_yaml(services) + "\n").encode("utf-8"),
        "settings.yaml": (dump_yaml(settings) + "\n").encode("utf-8"),
    }
    routes_json = (json.dumps(local_routes, ensure_ascii=False) + "\n").encode("utf-8")

    Path(output_dir).mkdir(parents=True, exist_ok=True)
    Path(publish_dir).mkdir(parents=True, exist_ok=True)
    # Homepage serves only public files present when it starts, so publish routes
    # before settings (whose presence gates the startup probe).
    publish_file(publish_dir, "routes.json", routes_json)
    for filename, payload in staged_files.items():
        publish_file(output_dir, filename, payload)


def revalidate(url):
    # Native page caching otherwise leaves new browsers on the image's layout.
    request = urllib.request.Request(url, headers={"Host": "localhost:3000"})
    for _ in range(30):
        try:
            with urllib.request.urlopen(request, timeout=5):
                return
        except (OSError, urllib.error.URLError):
            time.sleep(1)


def watch(source_dir, output_dir, publish_dir):
    revalidate_url = require_env("HOMEPAGE_REVALIDATE_URL")
    stop = False

    def handle_signal(_signum, _frame):
        nonlocal stop
        stop = True

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    while not stop:
        try:
            render_dashboard(source_dir, output_dir, publish_dir)
        except (
            KeyError,
            OSError,
            RuntimeError,
            subprocess.SubprocessError,
            ValueError,
        ) as error:
            print(
                f"Homepage refresh failed; retaining the last valid configuration: {error}",
                file=sys.stderr,
            )
        else:
            revalidate(revalidate_url)
        deadline = time.monotonic() + 300
        while not stop and time.monotonic() < deadline:
            time.sleep(1)


def render_services_only(output_path, inventory_path):
    infra_file = require_env("HOMELAB_INFRASTRUCTURE_FILE")
    beszel_file = require_env("HOMEPAGE_BESZEL_ROUTES")
    inventory = json.loads(Path(inventory_path).read_text("utf-8"))
    infra = json.loads(Path(infra_file).read_text("utf-8"))
    beszel_routes = json.loads(Path(beszel_file).read_text("utf-8"))
    services = build_machine_services(inventory, infra, beszel_routes)
    Path(output_path).write_text(dump_yaml(services) + "\n", encoding="utf-8")


def main(argv):
    if len(argv) >= 2 and argv[1] == "--services":
        if len(argv) != 4:
            raise SystemExit("Usage: render_dashboard.py --services output inventory")
        render_services_only(argv[2], argv[3])
        return
    if len(argv) >= 2 and argv[1] == "--watch":
        if len(argv) != 5:
            raise SystemExit("Usage: render_dashboard.py --watch source output publish")
        watch(argv[2], argv[3], argv[4])
        return
    if len(argv) != 4:
        raise SystemExit("Usage: render_dashboard.py source output publish")
    render_dashboard(argv[1], argv[2], argv[3])


if __name__ == "__main__":
    try:
        main(sys.argv)
    except (
        KeyError,
        OSError,
        RuntimeError,
        subprocess.SubprocessError,
        ValueError,
    ) as exc:
        print(exc, file=sys.stderr)
        sys.exit(1)
