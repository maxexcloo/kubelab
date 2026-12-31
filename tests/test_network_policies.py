"""Every in-cluster URL an app uses must be admitted by its target's ingress policies."""

import re
import unittest

from support import CLUSTERS, repository_resources

# Consumers whose URL is stored outside this repository: (namespace, release, host, port).
EXTERNAL_CONSUMERS = [
    # Kuroshiro keeps the Today plugin's polling URL in its database.
    ("kuroshiro", "kuroshiro", "today.today", 8080),
    # Studio's image defaults to Radiance's address.
    ("studio", "studio", "radiance.radiance", 8000),
]

# URLs no NetworkPolicy admits: (consumer namespace, host, port) to the reason.
EXCEPTIONS = {
    (
        "beszel-agent",
        "beszel.beszel",
        8090,
    ): "Host-network agents, admitted by a CiliumNetworkPolicy",
}

# Services from charts whose pod labels and ports are not in the release's values:
# (namespace, service) to the pod labels and each Service port's pod port.
CHART_SERVICES = {
    ("bifrost", "bifrost"): (
        {
            "app.kubernetes.io/component": "server",
            "app.kubernetes.io/instance": "bifrost",
            "app.kubernetes.io/name": "bifrost",
        },
        {8080: 8080},
    ),
    ("bifrost", "bifrost-oauth2-proxy"): (
        {
            "app.kubernetes.io/component": "server",
            "app.kubernetes.io/instance": "bifrost",
            "app.kubernetes.io/name": "bifrost",
        },
        {4180: 4180},
    ),
    ("immich", "immich-server"): (
        {"app.kubernetes.io/instance": "immich", "app.kubernetes.io/name": "server"},
        {2283: 2283},
    ),
    ("sure", "sure"): (
        {
            "app.kubernetes.io/component": "web",
            "app.kubernetes.io/instance": "sure",
            "app.kubernetes.io/name": "sure",
        },
        {80: 3000},
    ),
}

# Matches service.namespace, with .svc or .svc.cluster.local, a scheme and a port optional.
URL = re.compile(
    r"(?:([a-z]{2,10})://(?:[^\s/@]*@)?)?\b([a-z0-9-]{1,63})\.([a-z0-9-]{1,63})"
    r"(\.svc(?:\.cluster\.local)?)?(?::(\d+))?(?![\w.-])"
)


def strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, (dict, list)):
        for item in value.values() if isinstance(value, dict) else value:
            yield from strings(item)


def urls(resource, namespaces):
    for text in strings(resource):
        for scheme, service, namespace, suffix, port in URL.findall(text):
            if suffix or (scheme and namespace in namespaces):
                default = 443 if scheme == "https" else 80
                yield f"{service}.{namespace}", int(port or default)


def pod_labels(release, controller="main"):
    # The workload component names the main controller after its release.
    return {
        "app.kubernetes.io/controller": release if controller == "main" else controller,
        "app.kubernetes.io/instance": release,
        "app.kubernetes.io/name": release,
    }


def matches(selector, labels):
    if set(selector) - {"matchLabels"}:
        raise ValueError(f"Only matchLabels selectors are supported: {selector}")
    return selector.get("matchLabels", {}).items() <= labels.items()


def admits(rule, policy_namespace, namespace, labels, port):
    # An omitted list admits every port or peer; IP blocks never match pods here.
    return (
        "ports" not in rule
        or any(
            item.get("port", port) == port and item.get("protocol", "TCP") == "TCP"
            for item in rule["ports"]
        )
    ) and (
        "from" not in rule
        or any(
            "ipBlock" not in peer
            and (
                matches(
                    peer["namespaceSelector"],
                    {"kubernetes.io/metadata.name": namespace},
                )
                if "namespaceSelector" in peer
                else namespace == policy_namespace
            )
            and matches(peer.get("podSelector", {}), labels)
            for peer in rule["from"]
        )
    )


class NetworkPolicyTests(unittest.TestCase):
    def test_in_cluster_urls_are_admitted_by_their_target(self):
        for cluster in CLUSTERS:
            apps = repository_resources(f"apps/overlays/{cluster}")
            resources = apps + repository_resources(f"clusters/{cluster}/platform")
            namespaces = {
                item["metadata"]["name"]
                for item in resources
                if item["kind"] == "Namespace"
            }
            # Kubernetes creates this one, so no manifest declares it.
            namespaces.add("kube-system")
            policies = {}
            for item in resources:
                if item["kind"] == "NetworkPolicy" and "Ingress" in item["spec"].get(
                    "policyTypes", ["Ingress"]
                ):
                    policies.setdefault(item["metadata"]["namespace"], []).append(item)
            releases = {}
            services = dict(CHART_SERVICES)
            for item in apps:
                if item["kind"] != "HelmRelease":
                    continue
                name = item["metadata"]["name"]
                namespace = item["metadata"]["namespace"]
                releases.setdefault(namespace, []).append(name)
                chart = item["spec"].get("chart", {}).get("spec", {}).get("chart")
                if chart != "app-template":
                    continue
                chart_services = item["spec"]["values"].get("service", {})
                for key, service in chart_services.items():
                    # The chart adds the key to a Service's name only among several.
                    renamed = "forceRename" in service or len(chart_services) == 1
                    full_name = name if renamed else f"{name}-{key}"
                    services[namespace, full_name] = (
                        pod_labels(name, service["controller"]),
                        {
                            port["port"]: port.get("targetPort", port["port"])
                            for port in service["ports"].values()
                        },
                    )

            # URLs in ConfigMaps, Secrets and raw workloads belong to their namespace's
            # release, and every URL is treated as used by its main controller.
            consumers = {
                (namespace, release, host, port): "is configured outside the repository"
                for namespace, release, host, port in EXTERNAL_CONSUMERS
            }
            for item in apps:
                namespace = item["metadata"].get("namespace")
                for host, port in urls(item, namespaces):
                    for release in releases.get(namespace, [namespace]):
                        consumers.setdefault(
                            (namespace, release, host, port),
                            f"is in {item['kind']} {item['metadata']['name']}",
                        )

            blocked = set()
            for (namespace, release, host, port), origin in consumers.items():
                service, target = host.split(".")
                url = f"{namespace}/{release} to {host}:{port} ({origin})"
                with self.subTest(cluster=cluster, url=url):
                    self.assertIn(target, namespaces, f"{url}: unknown namespace")
                    if target not in policies:
                        continue
                    self.assertIn(
                        (target, service),
                        services,
                        f"{url}: add the Service's pod labels and ports to CHART_SERVICES",
                    )
                    labels, ports = services[target, service]
                    self.assertIn(port, ports, f"{url}: the Service lacks this port")
                    selecting = [
                        policy
                        for policy in policies[target]
                        if matches(policy["spec"]["podSelector"], labels)
                    ]
                    if not selecting or any(
                        admits(
                            rule, target, namespace, pod_labels(release), ports[port]
                        )
                        for policy in selecting
                        for rule in policy["spec"].get("ingress", [])
                    ):
                        continue
                    blocked.add((namespace, host, port))
                    if (namespace, host, port) not in EXCEPTIONS:
                        names = ", ".join(
                            policy["metadata"]["name"] for policy in selecting
                        )
                        self.fail(
                            f"{url}: no ingress rule in namespace {target} admits it on "
                            f"pod port {ports[port]} (NetworkPolicies: {names})"
                        )
            self.assertEqual(
                set(EXCEPTIONS) - blocked, set(), "Remove stale exceptions"
            )


if __name__ == "__main__":
    unittest.main()
