"""Shared app policy and derived settings must survive native composition."""

import http.client
import json
import os
import runpy
import socket
import subprocess
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from support import CLUSTERS, ROOT, read_resources, read_yaml, repository_resources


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
                if chart == "sure":
                    workloads = {name: values[name] for name in ("web", "worker")}
                elif release["spec"].get("chartRef", {}).get("name") in (
                    "forgejo",
                    "pocket-id",
                ):
                    workloads = {"pod": values}
                else:
                    workloads = {"defaultPodOptions": values["defaultPodOptions"]}
                for workload, options in workloads.items():
                    rules = options["affinity"]["podAffinity"][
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


class BifrostRoutingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # The gateway sections are patches, so only the render holds the whole release.
        values = next(
            resource["spec"]["values"]
            for resource in repository_resources("apps/overlays/syd")
            if resource["kind"] == "HelmRelease"
            and resource["metadata"]["name"] == "bifrost"
        )
        cls.containers = values["extraContainers"]
        cls.governance = values["bifrost"]["governance"]
        cls.mcp = values["bifrost"]["mcp"]
        cls.overrides = values["bifrost"]["datasheetOverrides"]
        cls.providers = values["bifrost"]["providers"]
        cls.cloud = {
            entry["model"]: entry["pricing_patch"]
            for entry in cls.overrides
            if entry["provider"] == "cloud"
        }
        cls.librechat = read_yaml(ROOT / "apps/base/librechat/librechat.yaml")
        cls.token_config = next(
            endpoint["tokenConfig"]
            for endpoint in cls.librechat["endpoints"]["custom"]
            if endpoint["name"] == "Cloud"
        )
        cls.bifrost_secret = next(
            resource
            for resource in read_resources(
                ROOT / "apps/base/bifrost/external-secrets.yaml"
            )
            if resource["kind"] == "ExternalSecret"
            and resource["metadata"]["name"] == "bifrost"
        )

    def test_advertised_cloud_models_each_have_one_route(self):
        (key,) = self.providers["cloud"]["keys"]
        self.assertCountEqual(key["models"], self.cloud)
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

    def test_router_lists_the_models_the_local_auto_rules_serve(self):
        router = next(item for item in self.containers if item["name"] == "router")
        environment = {item["name"]: item["value"] for item in router["env"]}
        served = {
            rule["id"]: rule["targets"][0]["model"]
            for rule in self.governance["routingRules"]
        }
        self.assertEqual(environment["LOCAL_AUTO"], served["local-auto"])
        self.assertEqual(
            environment["LOCAL_AUTO_UNCENSORED"], served["local-auto-uncensored"]
        )

    def test_cloud_routes_are_allowed_by_client_keys(self):
        for key in self.governance["virtualKeys"]:
            grants = {
                entry["provider"]: entry for entry in key.get("provider_configs", [])
            }
            if "cloud" not in grants:
                continue
            cloud_models = set(grants["cloud"]["allowed_models"])
            if "*" in cloud_models:
                cloud_models = set(self.cloud)
            routed_models = {}
            for rule in self.governance["routingRules"]:
                if not rule["enabled"] or not any(
                    eval(
                        rule["cel_expression"].replace("&&", "and"),
                        {"__builtins__": {}},
                        {"provider": "cloud", "model": model},
                    )
                    for model in cloud_models
                ):
                    continue
                for target in rule["targets"] + rule.get("fallbacks", []):
                    # An auto alias chains to another alias, whose own route is checked.
                    if rule.get("chain_rule"):
                        self.assertIn(target["model"], cloud_models)
                        continue
                    routed_models.setdefault(target["provider"], set()).add(
                        target["model"]
                    )
            for provider, models in routed_models.items():
                grant = grants[provider]
                allowed = set(grant["allowed_models"])
                with self.subTest(key=key["id"], provider=provider):
                    if "*" in allowed:
                        continue
                    self.assertTrue(models.issubset(allowed))
                    extras = allowed - models
                    if provider == "openrouter":
                        extras.discard("openrouter/auto")
                    self.assertEqual(extras, set())

    def test_cloud_prices_follow_datasheet_overrides(self):
        configured = {
            model.removeprefix("cloud/")
            for model in self.token_config
            if model.startswith("cloud/")
        }
        self.assertEqual(configured, set(self.cloud))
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

    def test_librechat_bifrost_mcp_servers_are_configured_and_granted(self):
        slugs_to_names = {
            client["endpointSlug"]: client["name"]
            for client in self.mcp["clientConfigs"]
        }
        owner = next(
            key for key in self.governance["virtualKeys"] if key["id"] == "owner"
        )
        owner_clients = {entry["mcp_client_name"] for entry in owner["mcp_configs"]}
        prefix = "http://bifrost.bifrost.svc.cluster.local:8080/mcp/"
        for name, server in self.librechat["mcpServers"].items():
            url = server["url"]
            if not url.startswith(prefix):
                continue
            slug = url.removeprefix(prefix)
            with self.subTest(server=name, slug=slug):
                self.assertIn(slug, slugs_to_names)
                self.assertIn(slugs_to_names[slug], owner_clients)

    def test_bifrost_virtual_keys_match_external_secret(self):
        annotations = self.bifrost_secret["metadata"]["annotations"]
        generated = set(
            annotations["onepassword.excloo.dev/generate-fields"].split(",")
        )
        formats = json.loads(annotations["onepassword.excloo.dev/field-formats"])
        secret_map = {
            item["secretKey"]: item["remoteRef"]["property"]
            for item in self.bifrost_secret["spec"]["data"]
        }
        expected_envs = {
            key["value"].removeprefix("env.")
            for key in self.governance["virtualKeys"]
            if key["value"].startswith("env.")
        }
        mapped_envs = {
            secret_key
            for secret_key in secret_map
            if secret_key.startswith("VIRTUAL_KEY_")
        }
        self.assertEqual(mapped_envs, expected_envs)
        for env_name in sorted(expected_envs):
            prop = secret_map[env_name]
            with self.subTest(env=env_name, prop=prop):
                self.assertIn(prop, generated)
                self.assertEqual(formats.get(prop), "bifrost")

    def test_librechat_bifrost_context_adapts_fetched_models(self):
        for endpoint in self.librechat["endpoints"]["custom"]:
            if endpoint["name"] in ("Cloud", "OpenRouter"):
                self.assertIn("tokenConfig", endpoint)
            else:
                self.assertNotIn("tokenConfig", endpoint)
        script = """
const assert = require("node:assert/strict");
const { installBifrostContext } = require("./apps/base/librechat/bifrost-context.cjs");
const FetchTokenConfig = { openrouter: "openrouter" };
let augment;
const api = {
  createAppConfigService(deps) {
    augment = deps.augmentConfig;
    return {};
  },
};
const axios = {
  async get(url, config) {
    if (url.endsWith("/v1/models") && !url.endsWith("/openai/v1/models")) {
      return {
        data: {
          data: [
            {
              id: "deepseek/deepseek-flash",
              context_length: 1048576,
              pricing: { prompt: "0.0000003", completion: "0.0000012" },
            },
          ],
        },
      };
    }
    const provider = config?.headers?.["x-bf-model-provider"];
    if (provider === "local") {
      return {
        data: {
          data: [
            { id: "local/qwen4-35b-a3b", object: "model", context_window: 1048576 },
          ],
        },
      };
    }
    if (provider === "deepseek") {
      return {
        data: {
          data: [
            { id: "deepseek/deepseek-flash", object: "model", context_window: 1048576 },
          ],
        },
      };
    }
    if (provider === "deploy") {
      return {
        data: {
          data: [{ id: "deploy/deepseek-ai/deepseek-v4.1-flash-1214", object: "model" }],
        },
      };
    }
    return {
      data: {
        data: [{ id: "cloud/auto", object: "model", context_window: 1000000 }],
      },
    };
  },
};
installBifrostContext({ axios, FetchTokenConfig, api });
api.createAppConfigService({ augmentConfig: ({ appConfig }) => appConfig });
(async () => {
  await augment({
    appConfig: {
      endpoints: {
        custom: [
          {
            name: "Cloud",
            baseURL: "http://bifrost.bifrost.svc.cluster.local:8080/openai/v1",
            models: { fetch: true },
            tokenConfig: { "cloud/auto": { context: 131072, prompt: 0, completion: 0 } },
          },
          {
            name: "Local",
            baseURL: "http://bifrost.bifrost.svc.cluster.local:8080/openai/v1",
            models: { fetch: true },
          },
          {
            name: "OpenAI API",
            baseURL: "http://bifrost.bifrost.svc.cluster.local:8080/openai/v1",
            models: { fetch: true },
          },
        ],
      },
    },
  });
  assert.equal(FetchTokenConfig.cloud, undefined);
  assert.equal(FetchTokenConfig.local, "local");
  assert.equal(FetchTokenConfig["openai api"], "openai api");
  const local = await axios.get("http://bifrost:8080/openai/v1/models", {
    headers: { "x-bf-model-provider": "local" },
  });
  assert.deepEqual(local.data.data[0], {
    id: "local/qwen4-35b-a3b",
    object: "model",
    context_window: 1048576,
    context_length: 1048576,
    pricing: { prompt: "0", completion: "0" },
  });
  const deepseek = await axios.get("http://bifrost:8080/openai/v1/models", {
    headers: { Authorization: "Bearer vk", "x-bf-model-provider": "deepseek" },
  });
  assert.deepEqual(deepseek.data.data[0], {
    id: "deepseek/deepseek-flash",
    object: "model",
    context_window: 1048576,
    context_length: 1048576,
    pricing: { prompt: "0.0000003", completion: "0.0000012" },
  });
  const deploy = await axios.get("http://bifrost:8080/openai/v1/models", {
    headers: { Authorization: "Bearer vk", "x-bf-model-provider": "deploy" },
  });
  assert.deepEqual(deploy.data.data[0], {
    id: "deploy/deepseek-ai/deepseek-v4.1-flash-1214",
    object: "model",
    context_length: 131072,
    pricing: { prompt: "0", completion: "0" },
  });
  const cloud = await axios.get("http://bifrost:8080/openai/v1/models", {
    headers: { "x-bf-model-provider": "cloud" },
  });
  assert.equal(cloud.data.data[0].context_length, undefined);
})();
"""
        subprocess.run(["node", "-e", script], cwd=ROOT, check=True)

    def test_librechat_admin_mcp_grants_restricted_bifrost_servers_only_to_admins(self):
        script = """
const assert = require("node:assert/strict");
const { installAdminMcp } = require("./apps/base/librechat/admin-mcp.cjs");
let captured;
const api = {
  createAppConfigService(deps) {
    captured = deps.augmentConfig;
    return {};
  },
};
installAdminMcp({ api, env: { BIFROST_OWNER_API_KEY: "owner-vk" } });
api.createAppConfigService({ augmentConfig: ({ appConfig }) => appConfig });
const base = {
  mcpConfig: {
    github: {
      chatMenu: false,
      url: "http://bifrost.bifrost.svc.cluster.local:8080/mcp/github",
      customUserVars: { GITHUB_API_KEY: { sensitive: true } },
      headers: { "x-bf-vk": "{{GITHUB_API_KEY}}" },
    },
    studio: {
      url: "http://studio.studio.svc.cluster.local:8787/mcp",
      customUserVars: { STUDIO_TOKEN: { sensitive: true } },
      headers: { Authorization: "Bearer {{STUDIO_TOKEN}}" },
    },
  },
};
(async () => {
  const admin = await captured({ appConfig: base, options: { role: "ADMIN" } });
  assert.equal(admin.mcpConfig.github.chatMenu, true);
  assert.equal(admin.mcpConfig.github.customUserVars, undefined);
  assert.equal(admin.mcpConfig.github.headers["x-bf-vk"], "owner-vk");
  assert.deepEqual(admin.mcpConfig.studio, base.mcpConfig.studio);
  const user = await captured({ appConfig: base, options: { role: "USER" } });
  assert.equal(user, base);
  assert.equal(base.mcpConfig.github.chatMenu, false);
})();
"""
        subprocess.run(["node", "-e", script], cwd=ROOT, check=True)


# Deliberate differences between Bifrost's sidecar and the oauth2-proxy component.
# Bifrost's /metrics serves in-cluster scrapes, so only its proxy skips sign-in there.
SIDECAR_EXTRA_ARGS = ["--skip-auth-route=GET=^/metrics$"]
# The sidecar states what the component's pods inherit from their pod defaults.
SIDECAR_EXTRA_SECURITY_CONTEXT = {"runAsNonRoot": True}


class BifrostSidecarTests(unittest.TestCase):
    def test_sidecar_matches_the_oauth2_proxy_component(self):
        source = "apps/base/bifrost/helm-release.yaml"
        component_source = "apps/components/oauth2-proxy/helm-release.yaml"
        sidecar = next(
            container
            for container in read_yaml(ROOT / source)["spec"]["values"][
                "extraContainers"
            ]
            if container["name"] == "oauth2-proxy"
        )
        component = read_yaml(ROOT / component_source)["spec"]["values"]["controllers"][
            "main"
        ]["containers"]["oauth2-proxy"]
        ports = {port["name"]: port["containerPort"] for port in sidecar["ports"]}
        # Kubernetes and app-template default these alike when a probe omits them.
        defaults = {"failureThreshold": 3, "periodSeconds": 10, "timeoutSeconds": 1}

        def sidecar_probe(name):
            probe = defaults | sidecar[f"{name}Probe"]
            request = probe["httpGet"]
            port = ports.get(request["port"], request["port"])
            return probe | {"httpGet": request | {"port": port}}

        def component_probe(name):
            probe = component["probes"][name]
            self.assertEqual((probe["enabled"], probe["type"]), (True, "HTTP"))
            request = {"path": probe["path"], "port": probe["port"]}
            return defaults | probe["spec"] | {"httpGet": request}

        image = component["image"]
        pairs = {
            "args": (
                sorted(sidecar["args"]),
                sorted(component["args"] + SIDECAR_EXTRA_ARGS),
            ),
            "image": (sidecar["image"], f"{image['repository']}:{image['tag']}"),
            "securityContext": (
                sidecar["securityContext"],
                component["securityContext"] | SIDECAR_EXTRA_SECURITY_CONTEXT,
            ),
        } | {
            f"{name} probe": (sidecar_probe(name), component_probe(name))
            for name in ("liveness", "readiness", "startup")
        }
        for field, (actual, expected) in pairs.items():
            with self.subTest(field=field):
                self.assertEqual(
                    actual,
                    expected,
                    f"oauth2-proxy {field} in {source} differs from {component_source}",
                )


class BifrostRouterTests(unittest.TestCase):
    def test_refused_upstream_is_answered_with_502(self):
        # A bound socket that never listens refuses connections and keeps its port.
        with socket.socket() as refused:
            refused.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{refused.getsockname()[1]}"
            environment = {
                "CLIPROXY_URL": url,
                "LOCAL_AUTO": "",
                "LOCAL_AUTO_UNCENSORED": "",
                "PORT": "0",
                "RADIANCE_URL": url,
            }
            with mock.patch.dict(os.environ, environment):
                router = runpy.run_path(ROOT / "apps/base/bifrost/router.py")
            handler = router["Handler"]
            server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
            self.addCleanup(server.server_close)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.shutdown)
            for path in ("/cliproxy/v1/models", "/local/v1/models"):
                with (
                    self.subTest(path=path),
                    mock.patch.object(handler, "log_message"),
                ):
                    client = http.client.HTTPConnection(
                        *server.server_address, timeout=5
                    )
                    self.addCleanup(client.close)
                    client.request("GET", path)
                    response = client.getresponse()
                    self.assertEqual(response.status, 502)
                    self.assertEqual(
                        json.load(response),
                        {"error": {"message": "The upstream is unavailable"}},
                    )


if __name__ == "__main__":
    unittest.main()
