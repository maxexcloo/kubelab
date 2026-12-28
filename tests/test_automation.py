"""Check the OpenTofu stacks against the manifests that run and publish them.

Each stack's own tests/ directory plans it with mocked providers.
"""

import json
import re
import subprocess
import tempfile
import unittest
from functools import cache
from pathlib import Path

from support import ROOT, read_yaml, repository_resources

STACKS = ROOT / "platform/automation/stacks"


@cache
def resources():
    return repository_resources("clusters/syd/automation")


def of_kind(kind):
    return [resource for resource in resources() if resource["kind"] == kind]


def variables(stack):
    return json.loads(
        subprocess.check_output(
            [
                "yq",
                "-p=hcl",
                "-o=json",
                str(ROOT / f"clusters/syd/automation/{stack}.tfvars"),
            ],
            text=True,
        )
    )


def published(prefix):
    """Map the source keys that a stack's PushSecrets publish to their remote fields."""
    return {
        data["match"]["secretKey"]: data["match"]["remoteRef"]
        for resource in of_kind("PushSecret")
        if resource["spec"]["selector"]["secret"]["name"] == f"{prefix}-outputs"
        for data in resource["spec"]["data"]
    }


class PublicationTests(unittest.TestCase):
    def test_every_confidential_client_publishes_both_credentials(self):
        catalogue = read_yaml(STACKS / "pocket-id/clients.yaml")
        self.assertEqual(
            set(published("pocket-id")),
            {
                f"{name}.{field}"
                for name in variables("pocket-id")["clients"]
                if not catalogue[name].get("is_public")
                for field in ("oidc-client-id", "oidc-client-secret")
            },
        )

    def test_every_bucket_and_sender_publishes_its_credentials(self):
        self.assertEqual(
            set(published("b2")) - {"endpoint"},
            {
                f"{name}.{field}"
                for name in variables("b2")["buckets"]
                for field in ("access-key-id", "secret-access-key")
            },
        )
        self.assertEqual(
            set(published("resend")), set(variables("resend")["namespaces"])
        )

    def test_unreadable_secrets_fail_after_the_fields_that_can_be_published(self):
        for resource in of_kind("PushSecret"):
            keys = [data["match"]["secretKey"] for data in resource["spec"]["data"]]
            with self.subTest(name=resource["metadata"]["name"]):
                for key in keys[:-1]:
                    self.assertFalse(key.endswith("secret-access-key"))
                    self.assertFalse(key.endswith("oidc-client-secret"))


class StackTests(unittest.TestCase):
    def test_each_stack_runs_its_own_module_with_its_own_state(self):
        stacks = {
            resource["metadata"]["name"]: resource["spec"]
            for resource in of_kind("Terraform")
        }
        self.assertEqual(
            set(stacks), {path.name for path in STACKS.iterdir() if path.is_dir()}
        )
        for name, spec in stacks.items():
            with self.subTest(stack=name):
                self.assertEqual(spec["path"], f"platform/automation/stacks/{name}")
                self.assertEqual(spec["backendConfig"]["secretSuffix"], name)
                self.assertFalse(spec["destroyResourcesOnDeletion"])
                for path in spec["tfVarsFiles"]:
                    self.assertTrue((ROOT / path).is_file(), path)

    def test_storage_can_never_be_replaced_or_deleted(self):
        source = (STACKS / "b2/main.tf").read_text()
        self.assertEqual(source.count("prevent_destroy = true"), 2)

    def test_external_records_match_the_apps_on_external_nodes(self):
        overlay = read_yaml(ROOT / "apps/overlays/syd/kustomization.yaml")
        placement = next(
            patch
            for patch in overlay["patches"]
            if patch.get("path") == "external-placement.yaml"
        )
        apps = placement["target"]["name"].strip("()").split("|")
        self.assertEqual(set(variables("private-dns")["external_records"]), set(apps))

    def test_firewall_rules_of_other_owners_keep_their_place(self):
        # Mocked rules need every provider attribute, so evaluate the stack's
        # own expressions on plain values instead.
        source = (STACKS / "cloudflare-waf/main.tf").read_text()
        existing = re.search(r"  existing_rules = .*\n", source)[0]
        rules = re.search(r"  rules = concat\(\n.*?\n  \)\n", source, re.DOTALL)[0]
        expressions = (
            (existing + rules)
            .replace("data.cloudflare_ruleset.existing", "var.existing")
            .replace("local.own_rules", "var.own")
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
                    'variable "existing" {}\nvariable "own" {}\n'
                    f"locals {{\n{expressions}}}\n"
                )
                observed = [
                    {**rule, "id": "id", "categories": None, "logging": None}
                    for rule in current
                ]
                (root / "terraform.tfvars.json").write_text(
                    json.dumps({"existing": [{"rules": observed}], "own": {"app": own}})
                )
                result = subprocess.run(
                    ["tofu", "console", "-no-color"],
                    cwd=root,
                    input="jsonencode([for rule in local.rules : jsondecode(rule)])\n",
                    check=True,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(json.loads(json.loads(result.stdout)), expected)


if __name__ == "__main__":
    unittest.main()
