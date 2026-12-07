"""Shared app policy and derived settings must survive native composition."""

import unittest

from support import CLUSTERS, ROOT, read_yaml, repository_resources


class AppSettingsTests(unittest.TestCase):
    def test_private_aliases_cover_routed_applications(self):
        for cluster in CLUSTERS:
            for path in (f"apps/overlays/{cluster}", f"clusters/{cluster}/platform"):
                resources = repository_resources(path)
                redirects = [
                    (resource["metadata"]["namespace"], host, destination["hostname"])
                    for resource in resources
                    if resource["kind"] == "HTTPRoute"
                    and any(
                        parent["name"] == "private"
                        for parent in resource["spec"].get("parentRefs", [])
                    )
                    for rule in resource["spec"].get("rules", [])
                    for item in rule.get("filters", [])
                    if (destination := item.get("requestRedirect", {})).get("hostname")
                    for host in resource["spec"].get("hostnames", [])
                ]
                for resource in resources:
                    if resource["kind"] == "HelmRelease":
                        values = resource["spec"].get("values", {})
                        routes = values.get("route", {})
                        if not routes:
                            continue
                        identity = resource["metadata"]["namespace"]
                        # Per-node instances can retain a deployed namespace identity.
                        if identity == "syncthing":
                            identity = "syncthing-saturn"
                        routes = [routes] if "hostnames" in routes else routes.values()
                    elif resource["kind"] == "HTTPRoute":
                        route = resource["spec"]
                        if any(
                            item.get("type") == "RequestRedirect"
                            for rule in route.get("rules", [])
                            for item in rule.get("filters", [])
                        ):
                            continue
                        identity = resource["metadata"]["name"].removesuffix("-private")
                        routes = [route]
                    else:
                        continue
                    alias = f"{identity}.{cluster}.excloo.dev"
                    for route in routes:
                        with self.subTest(cluster=cluster, identity=identity):
                            hosts = route.get("hostnames", [])
                            self.assertEqual(len(hosts), len(set(hosts)))
                            if any(
                                parent["name"] == "private"
                                for parent in route.get("parentRefs", [])
                            ):
                                namespace = resource["metadata"]["namespace"]
                                self.assertTrue(
                                    alias in hosts
                                    or any(
                                        (namespace, alias, host) in redirects
                                        for host in hosts
                                    ),
                                    f"{alias} does not reach {hosts}",
                                )
                            else:
                                self.assertNotIn(alias, hosts)

    def test_database_clients_require_colocation_with_the_primary(self):
        for cluster in CLUSTERS:
            resources = repository_resources(f"apps/overlays/{cluster}")
            databases = [item for item in resources if item["kind"] == "Cluster"]
            self.assertTrue(databases)
            for database in databases:
                namespace = database["metadata"]["namespace"]
                release = next(
                    item
                    for item in resources
                    if item["kind"] == "HelmRelease"
                    and item["metadata"]["namespace"] == namespace
                )
                values = release["spec"]["values"]
                chart = release["spec"].get("chart", {}).get("spec", {}).get("chart")
                workloads = (
                    ("web", "worker") if chart == "sure" else ("defaultPodOptions",)
                )
                for workload in workloads:
                    rules = values[workload]["affinity"]["podAffinity"][
                        "requiredDuringSchedulingIgnoredDuringExecution"
                    ]
                    with self.subTest(namespace=namespace, workload=workload):
                        self.assertTrue(
                            any(
                                rule["topologyKey"] == "kubernetes.io/hostname"
                                and rule["labelSelector"]["matchLabels"].get(
                                    "cnpg.io/instanceRole"
                                )
                                == "primary"
                                and "namespaces" not in rule
                                and "namespaceSelector" not in rule
                                for rule in rules
                            )
                        )

    def test_owned_probe_timing_policy(self):
        for cluster in CLUSTERS:
            resources = repository_resources(f"apps/overlays/{cluster}")
            checked = 0
            for resource in resources:
                if resource["kind"] == "HelmRelease":
                    if resource["metadata"]["name"] == "homepage":
                        continue
                    if (
                        resource["spec"].get("chart", {}).get("spec", {}).get("chart")
                        != "app-template"
                    ):
                        continue
                    probes = [
                        (name, probe.get("spec", {}))
                        for controller in resource["spec"]["values"]
                        .get("controllers", {})
                        .values()
                        for container in controller.get("containers", {}).values()
                        for name, probe in container.get("probes", {}).items()
                        if probe.get("enabled")
                    ]
                elif (
                    resource["kind"] == "DaemonSet"
                    and resource["metadata"]["name"] == "beszel-agent"
                ):
                    probes = [
                        (name.removesuffix("Probe"), probe)
                        for container in resource["spec"]["template"]["spec"][
                            "containers"
                        ]
                        for name, probe in container.items()
                        if name in ("livenessProbe", "readinessProbe", "startupProbe")
                    ]
                else:
                    continue
                for name, probe in probes:
                    with self.subTest(
                        cluster=cluster, app=resource["metadata"]["name"], probe=name
                    ):
                        self.assertEqual(
                            probe.get("periodSeconds", 10),
                            1 if name == "startup" else 10,
                        )
                        self.assertEqual(probe.get("timeoutSeconds", 1), 5)
                        self.assertEqual(
                            probe.get("failureThreshold", 3),
                            300 if name == "startup" else 3,
                        )
                    checked += 1
            self.assertGreater(checked, 0)


class BifrostRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        values = read_yaml(ROOT / "apps/base/bifrost/helm-release.yaml")["spec"][
            "values"
        ]
        cls.governance = values["bifrost"]["governance"]
        cls.overrides = values["bifrost"]["datasheetOverrides"]
        cls.providers = values["bifrost"]["providers"]
        cls.cloud = {
            entry["model"]: entry["pricing_patch"]
            for entry in cls.overrides
            if entry["provider"] == "cloud"
        }
        librechat = read_yaml(ROOT / "apps/base/librechat/librechat.yaml")
        cls.token_config = next(
            endpoint["tokenConfig"]
            for endpoint in librechat["endpoints"]["custom"]
            if endpoint["name"] == "Cloud"
        )

    def test_advertised_cloud_models_each_have_one_route(self):
        (key,) = self.providers["cloud"]["keys"]
        self.assertCountEqual(key["models"], self.cloud)
        studio = read_yaml(ROOT / "apps/base/studio/helm-release.yaml")
        models = [
            value
            for key, value in studio["spec"]["values"]["studio"].items()
            if key.startswith("assistant-") and value.startswith("cloud/")
        ]
        self.assertTrue(models)
        for model in models:
            self.assertIn(model.removeprefix("cloud/"), self.cloud)
        for model in self.cloud:
            with self.subTest(model=model):
                matched = [
                    rule
                    for rule in self.governance["routingRules"]
                    if rule["enabled"]
                    and eval(
                        rule["cel_expression"].replace("&&", "and"),
                        {"__builtins__": {}},
                        {"provider": "cloud", "model": model},
                    )
                ]
                self.assertEqual(len(matched), 1)

    def test_cloud_routes_are_allowed_by_client_keys(self):
        for key in self.governance["virtualKeys"]:
            grants = {
                entry["provider"]: entry for entry in key.get("provider_configs", [])
            }
            if "cloud" not in grants:
                continue
            for rule in self.governance["routingRules"]:
                if not rule["enabled"]:
                    continue
                for target in rule["targets"] + rule.get("fallbacks", []):
                    provider, model = target["provider"], target["model"]
                    with self.subTest(
                        key=key["id"], rule=rule["id"], provider=provider, model=model
                    ):
                        grant = grants[provider]
                        self.assertTrue(
                            "*" in grant["allowed_models"]
                            or model in grant["allowed_models"]
                        )

    def test_local_contexts_follow_radiance_max_model_len(self):
        radiance = read_yaml(ROOT / "apps/base/radiance/radiance.yaml")["models"]
        chat_models = {
            alias.removeprefix("chat/"): (name, entry["max-model-len"])
            for name, entry in radiance.items()
            for alias in entry.get("aliases", [])
            if alias.startswith("chat/")
        }
        self.assertGreater(len(chat_models), 0)
        (key,) = self.providers["local"]["keys"]
        self.assertCountEqual(key["models"], chat_models)
        self.assertEqual(
            key["aliases"],
            {alias: name for alias, (name, _) in chat_models.items() if alias != name},
        )
        contexts = {
            entry["model"]: entry["pricing_patch"]["context_length"]
            for entry in self.overrides
            if entry["provider"] == "local"
        }
        self.assertEqual(
            contexts, {alias: length for alias, (_, length) in chat_models.items()}
        )
        for name, length in contexts.items():
            with self.subTest(model=name):
                self.assertEqual(self.token_config[f"local/{name}"]["context"], length)

    def test_cloud_prices_follow_datasheet_overrides(self):
        for model, pricing in self.cloud.items():
            with self.subTest(model=model):
                tokens = self.token_config[f"cloud/{model}"]
                # LibreChat prices per million tokens.
                self.assertAlmostEqual(
                    tokens["prompt"], pricing["input_cost_per_token"] * 1e6
                )
                self.assertAlmostEqual(
                    tokens["completion"], pricing["output_cost_per_token"] * 1e6
                )

    def test_cloud_keys_permit_every_target_and_fallback(self):
        providers = {
            target["provider"]
            for rule in self.governance["routingRules"]
            if rule["enabled"]
            for target in rule["targets"] + rule.get("fallbacks", [])
        }
        for key in self.governance["virtualKeys"]:
            if key.get("allow_all_providers"):
                continue
            allowed = {item["provider"] for item in key.get("provider_configs", [])}
            if "cloud" in allowed:
                with self.subTest(key=key["id"]):
                    self.assertEqual(providers - allowed, set())


if __name__ == "__main__":
    unittest.main()
