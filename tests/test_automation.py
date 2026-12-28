"""Plan each Composition's module with mocked providers, independently of live services."""

import json
import re
import subprocess
import tempfile
import unittest
from functools import cache
from pathlib import Path

from support import ROOT, read_yaml, repository_resources


@cache
def resources():
    return repository_resources("clusters/syd/automation")


def named(kind, name, api_version=""):
    return next(
        resource
        for resource in resources()
        if resource["kind"] == kind
        and resource["metadata"]["name"] == name
        and resource["apiVersion"].startswith(api_version)
    )


def template(composition):
    pipeline = named("Composition", composition)["spec"]["pipeline"]
    return pipeline[0]["input"]["inline"]["template"]


def module(composition):
    # The module is a block scalar, so it ends at the first line indented less.
    lines = template(composition).split("    module: |\n", 1)[1].splitlines()
    body = []
    for line in lines:
        if line and not line.startswith(" " * 6):
            break
        body.append(line[6:])
    return "\n".join(body)


class ModuleTests(unittest.TestCase):
    def plan_module(self, source, config, tests, files=None):
        configuration = named("ClusterProviderConfig", config, "opentofu.m.upbound.io")[
            "spec"
        ]["configuration"]
        configuration = re.sub(
            r'  backend "kubernetes" \{.*?\n  \}\n', "", configuration, flags=re.DOTALL
        )
        with tempfile.TemporaryDirectory(prefix="kubelab-tofu.") as directory:
            root = Path(directory)
            (root / "main.tf").write_text(source)
            (root / "provider.tf").write_text(configuration)
            (root / "main.tftest.hcl").write_text(tests)
            for name, content in (files or {}).items():
                (root / name).write_text(content)
            for command in (["init", "-backend=false"], ["test"]):
                result = subprocess.run(
                    ["tofu", command[0], "-no-color", *command[1:]],
                    check=False,
                    cwd=root,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def plan(self, composition, config, tests, files=None):
        self.plan_module(module(composition), config, tests, files)

    def test_access_idp_wires_oidc_policy_and_app_launcher(self):
        workspace = read_yaml(
            ROOT / "platform/identity/cloudflare-access/workspace.yaml"
        )
        self.assertEqual(
            workspace["spec"]["managementPolicies"],
            ["Create", "LateInitialize", "Observe", "Update"],
        )
        source = workspace["spec"]["forProvider"]["module"]
        self.assertEqual(source.count("prevent_destroy = true"), 2)
        self.plan_module(
            source,
            "cloudflare-access",
            """
            mock_provider "cloudflare" {
              override_data {
                target = data.cloudflare_zero_trust_access_applications.existing
                values = { result = [] }
              }
              override_data {
                target = data.cloudflare_zero_trust_access_identity_providers.existing
                values = { result = [] }
              }
              override_data {
                target = data.cloudflare_zero_trust_access_policies.existing
                values = { result = [] }
              }
            }
            variables {
              name               = "Excloo ID"
              oidc_client_id     = "cloudflare-access-excloo_id"
              oidc_client_secret = "secret"
              oidc_issuer_url    = "https://id.example.com"
            }
            run "configured" {
              command = plan
              assert {
                condition     = cloudflare_zero_trust_access_identity_provider.pocket_id.config.auth_url == "https://id.example.com/authorize"
                error_message = "IdP must point at the issuer authorize URL."
              }
              assert {
                condition     = cloudflare_zero_trust_access_policy.pocket_id.decision == "allow" && cloudflare_zero_trust_access_policy.pocket_id.name == "Excloo ID"
                error_message = "Login policy must allow Excloo ID."
              }
              assert {
                condition     = cloudflare_zero_trust_access_application.app_launcher.type == "app_launcher" && cloudflare_zero_trust_access_application.app_launcher.landing_page_design.title == "Welcome!"
                error_message = "App launcher must preserve its landing page design."
              }
            }
            run "missing_secret" {
              command = plan
              variables { oidc_client_secret = "" }
              expect_failures = [cloudflare_zero_trust_access_identity_provider.pocket_id]
            }
            """,
            {
                "api-token": "token",
                "inventory.json": json.dumps({"account_id": "account"}),
            },
        )

    def test_access_applications_choose_policies_from_paths(self):
        policies = {"bypass": "bypass", "excloo_id": "login", "gatus": "gatus"}
        self.plan(
            "cloudflare-access-application",
            "cloudflare-access",
            """
            mock_provider "cloudflare" {
              override_data {
                target = data.cloudflare_zero_trust_access_applications.existing
                values = { result = [] }
              }
            }
            variables {
              hostname         = "app.example.com"
              name             = "App"
              paths            = []
              session_duration = "24h"
            }
            run "login" {
              command = plan
              assert {
                condition     = cloudflare_zero_trust_access_application.main.policies[*].id == tolist(["login", "gatus"])
                error_message = "A hostname needs the login and Gatus policies."
              }
            }
            run "bypass" {
              command = plan
              variables { paths = ["api/*", "feed"] }
              assert {
                condition     = cloudflare_zero_trust_access_application.main.policies[*].id == tolist(["bypass"])
                error_message = "Paths need only the bypass policy."
              }
              assert {
                condition     = cloudflare_zero_trust_access_application.main.destinations[*].uri == tolist(["app.example.com/api/*", "app.example.com/feed"])
                error_message = "Each path needs its own destination."
              }
            }
            """,
            {
                "api-token": "token",
                "inventory.json": json.dumps(
                    {"account_id": "account", "access_policies": policies}
                ),
            },
        )

    def test_firewall_rules_of_other_owners_keep_their_place(self):
        # Mocked rules need every provider attribute, so evaluate the module's
        # own expressions on plain values instead.
        source = module("cloudflare-waf-policy")
        existing = re.search(r"  existing_rules = .*\n", source)[0]
        rules = re.search(r"  rules = \[\n.*?\n  \]\n", source, re.DOTALL)[0]
        final = re.search(r"  rules +(= \[for rule in distinct.*)\n", source)[1]
        expressions = (existing + rules).replace(
            "data.cloudflare_ruleset.existing", "var.existing"
        )
        own = {"action": "block", "expression": "new", "ref": "app"}
        other = {"action": "skip", "expression": "true", "ref": "other"}
        last = {"action": "log", "expression": "true", "ref": "last"}
        for current, expected in [
            ([], [own]),
            ([other], [other, own]),
            ([other, {**own, "expression": "old"}, last], [other, own, last]),
        ]:
            with (
                self.subTest(current=current),
                tempfile.TemporaryDirectory(prefix="kubelab-tofu.") as directory,
            ):
                root = Path(directory)
                (root / "main.tf").write_text(
                    'variable "existing" {}\nvariable "rule" {}\n'
                    f"locals {{\n{expressions}  final {final}\n}}\n"
                )
                observed = [
                    {**rule, "id": "id", "categories": None, "logging": None}
                    for rule in current
                ]
                (root / "terraform.tfvars.json").write_text(
                    json.dumps({"existing": [{"rules": observed}], "rule": own})
                )
                result = subprocess.run(
                    ["tofu", "console", "-no-color"],
                    cwd=root,
                    input="jsonencode(local.final)\n",
                    check=True,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(json.loads(json.loads(result.stdout)), expected)

    def test_storage_retention_hides_uploads_the_day_before_deletion(self):
        account = {
            "accountId": "account",
            "apiInfo": {
                "storageApi": {
                    "apiUrl": "https://api.example",
                    "s3ApiUrl": "https://s3.example",
                }
            },
            "authorizationToken": "token",
        }

        def response(target, body):
            return f"""
              override_data {{
                target = data.http.{target}
                values = {{ status_code = 200, response_body = {json.dumps(json.dumps(body))} }}
              }}
            """

        self.plan(
            "b2-object-storage",
            "b2",
            f"""
            mock_provider "b2" {{}}
            mock_provider "http" {{
              {response("authorisation", account)}
              {response('existing["b2_list_buckets"]', {"buckets": []})}
              {response('existing["b2_list_keys"]', {"keys": [], "nextApplicationKeyId": None})}
            }}
            variables {{
              bucket_name = "bucket"
              key_name    = "key"
            }}
            run "kept" {{
              command = plan
              assert {{
                condition     = b2_bucket.main.lifecycle_rules[0].days_from_uploading_to_hiding == null
                error_message = "Uploads must stay without a retention."
              }}
            }}
            run "expiring" {{
              command = plan
              variables {{ retention_days = 14 }}
              assert {{
                condition     = b2_bucket.main.lifecycle_rules[0].days_from_uploading_to_hiding == 13
                error_message = "Hiding must leave a day before deletion."
              }}
            }}
            """,
            {"application-key": "key", "application-key-id": "id"},
        )

    def test_private_dns_uses_the_public_addresses_of_the_target(self):
        lookup = """
            override_data {
              target = data.http.target["%s"]
              values = { status_code = 200, response_body = "{\\"Status\\":0,\\"Answer\\":[%s]}" }
            }
        """
        answer = '{\\"type\\":%d,\\"data\\":\\"%s\\"}'
        cname = answer % (5, "target.example")
        self.plan(
            "private-dns-record",
            "control-d",
            """
            mock_provider "controld" {}
            mock_provider "http" {
              override_data {
                target = data.http.rules
                values = { status_code = 200, response_body = "{\\"body\\":{\\"rules\\":[]}}" }
              }
            }
            variables {
              hostname     = "app.example.com"
              ipv6_enabled = true
              profile_id   = "profile"
              target       = "target.example"
            }
            run "both_families" {
              command = plan
            """
            + lookup % ("A", cname + "," + answer % (1, "100.64.0.1"))
            + lookup % ("AAAA", answer % (28, "fd00::1"))
            + """
              assert {
                condition     = controld_custom_rule.main.via == "100.64.0.1" && controld_custom_rule.main.via_v6 == "fd00::1"
                error_message = "The rule needs both of the target's addresses."
              }
            }
            run "no_ipv6" {
              command = plan
            """
            + lookup % ("A", answer % (1, "100.64.0.1"))
            + lookup % ("AAAA", cname)
            + """
              assert {
                condition     = controld_custom_rule.main.via_v6 == "::"
                error_message = "A target without IPv6 must suppress it."
              }
            }
            run "ambiguous" {
              command = plan
            """
            + lookup
            % ("A", answer % (1, "100.64.0.1") + "," + answer % (1, "100.64.0.2"))
            + lookup % ("AAAA", "")
            + """
              expect_failures = [controld_custom_rule.main]
            }
            """,
            {"api-token": "token"},
        )

    def test_pocket_id_icons_become_logos_and_clients_stay_restricted(self):
        client = {
            "accessTokenDurationMinutes": 60,
            "callbackURLs": ["https://app.example.com/callback"],
            "id": "app",
            "isGroupRestricted": True,
            "isPublic": False,
            "launchURL": "https://app.example.com",
            "logoutCallbackURLs": [],
            "name": "App",
            "notes": "",
            "pkceEnabled": False,
            "refreshTokenDurationMinutes": 43200,
            "requiresPushedAuthorizationRequests": False,
            "requiresReauthentication": False,
            "skipConsent": False,
        }
        dashboard = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/"
        cases = {
            "": (None, None),
            "mdi-home": (None, None),
            "app": (dashboard + "app.png", None),
            "app-light": (dashboard + "app.png", dashboard + "app-light.png"),
            "sh-app": ("https://cdn.jsdelivr.net/gh/selfhst/icons/png/app.png", None),
            "https://example.com/a.svg": ("https://example.com/a.svg", None),
        }
        runs = "".join(
            f"""
            run "icon_{index}" {{
              command = plan
              variables {{ client = {json.dumps({**client, "icon": icon})} }}
              assert {{
                condition     = jsonencode([pocketid_client.main.logo_url, pocketid_client.main.dark_logo_url]) == jsonencode({json.dumps(logos)})
                error_message = "Wrong logos for the icon."
              }}
            }}
            """
            for index, (icon, logos) in enumerate(cases.items())
        )
        self.plan(
            "pocket-id-client",
            "pocket-id",
            """
            mock_provider "pocketid" {
              override_data {
                target = data.pocketid_clients.all
                values = { clients = [] }
              }
              override_data {
                target = data.pocketid_groups.all
                values = { groups = [{ created_at = null, custom_claims = null, friendly_name = "All Apps", id = "all", ldap_id = null, name = "all_apps" }] }
              }
            }
            variables { group = "app" }
            """
            + runs
            + f"""
            run "restricted" {{
              variables {{ client = {json.dumps(client)} }}
              assert {{
                condition     = pocketid_client.main.allowed_user_groups == toset(["all", pocketid_group.main.id])
                error_message = "A restricted client admits all_apps and its own group."
              }}
            }}
            """,
            {"api-token": "token"},
        )


class CompositionTests(unittest.TestCase):
    def test_workspaces_of_different_namespaces_never_share_state(self):
        for composition in (
            resource for resource in resources() if resource["kind"] == "Composition"
        ):
            name = composition["metadata"]["name"]
            with self.subTest(composition=name):
                external_name = re.search(
                    r"crossplane.io/external-name: (\S.*)", template(name)
                )[1]
                self.assertTrue(
                    external_name.startswith(
                        "pocket-id."
                        if name == "pocket-id-client"
                        else "{{ $metadata.namespace }}."
                    )
                )

    def test_management_policies_match_resource_ownership(self):
        orphaned = {
            "b2-object-storage",
            "cloudflare-waf-policy",
            "private-dns-record",
            "private-dns-record-control-d-only",
        }
        for composition in (
            resource for resource in resources() if resource["kind"] == "Composition"
        ):
            name = composition["metadata"]["name"]
            expected = (
                "managementPolicies: [Create, LateInitialize, Observe, Update]"
                if name in orphaned
                else 'managementPolicies: ["*"]'
            )
            with self.subTest(composition=name):
                self.assertIn(expected, template(name))

    def test_storage_can_never_be_replaced_or_deleted(self):
        text = template("b2-object-storage")
        self.assertIn(
            "managementPolicies: [Create, LateInitialize, Observe, Update]", text
        )
        self.assertEqual(text.count("prevent_destroy = true"), 2)


if __name__ == "__main__":
    unittest.main()
