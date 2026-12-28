"""Check each OpenTofu stack with mocked providers, independently of live services."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from functools import cache
from pathlib import Path

from support import CLUSTERS, ROOT, repository_resources

LABEL = "automation.excloo.dev/"
AUTOMATION = ROOT / "platform/automation"
STACKS = tuple(sorted(path.parent.name for path in AUTOMATION.glob("*/terraform.yaml")))
# Runs that repository declarations fill in: the data source and its label.
DISCOVERIES = {
    "b2": {"buckets": f"{LABEL}stack=b2"},
    "cloudflare-access": {"protected": f"{LABEL}cloudflare-access=true"},
    "cloudflare-waf": {"rules": f"{LABEL}stack=cloudflare-waf"},
    "pocket-id": {"clients": f"{LABEL}stack=pocket-id"},
    "private-dns": {
        "private": f"{LABEL}private-dns=true",
        "public": "gateway.excloo.dev/public-access=true",
    },
    "resend": {"keys": f"{LABEL}stack=resend"},
}


def tofu(directory, *arguments, **options):
    cache_directory = (
        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        / "kubelab/tofu-plugins"
    )
    cache_directory.mkdir(parents=True, exist_ok=True)
    return subprocess.run(
        ["tofu", *arguments],
        check=False,
        cwd=directory,
        capture_output=True,
        env=os.environ | {"TF_PLUGIN_CACHE_DIR": str(cache_directory)},
        text=True,
        **options,
    )


def helm_routes(release):
    """The HTTPRoutes app-template renders from a HelmRelease's values."""
    name = release["spec"].get("releaseName", release["metadata"]["name"])
    for route in (release["spec"].get("values", {}).get("route") or {}).values():
        text = json.dumps(route).replace("{{ .Release.Name }}", name)
        values = json.loads(text)
        if values.get("enabled", True):
            yield {
                "metadata": {
                    "annotations": values.get("annotations", {}),
                    "labels": values.get("labels", {}),
                    "namespace": release["metadata"]["namespace"],
                },
                "spec": {
                    "hostnames": values["hostnames"],
                    "parentRefs": values["parentRefs"],
                },
            }


@cache
def discoverable(cluster):
    """Everything the stacks can discover in a cluster, as rendered by Flux."""
    objects = []
    for path in ("apps/overlays/{}", "clusters/{}/automation", "clusters/{}/platform"):
        for resource in repository_resources(path.format(cluster)):
            if resource["kind"] == "HelmRelease":
                objects.extend(helm_routes(resource))
            elif resource["kind"] in {"ConfigMap", "HTTPRoute"}:
                objects.append(resource)
    return objects


def discover(cluster, selector):
    label, value = selector.split("=")
    return [
        {key: found[key] for key in ("data", "metadata", "spec") if key in found}
        for found in discoverable(cluster)
        if found["metadata"].get("labels", {}).get(label) == value
    ]


class StackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory(prefix="kubelab-tofu.")
        cls.addClassCleanup(temporary.cleanup)
        cls.root = Path(temporary.name) / "automation"
        shutil.copytree(
            AUTOMATION, cls.root, ignore=shutil.ignore_patterns(".terraform*")
        )
        # The shared plugin cache does not support concurrent installs.
        for stack in STACKS:
            result = tofu(cls.root / stack, "init", "-backend=false", "-no-color")
            if result.returncode:
                raise AssertionError(result.stdout + result.stderr)

    def assert_each(self, check):
        with ThreadPoolExecutor(3) as executor:
            for stack, result in zip(STACKS, executor.map(check, STACKS), strict=True):
                with self.subTest(stack=stack):
                    self.assertEqual(
                        result.returncode, 0, result.stdout + result.stderr
                    )

    def test_configuration_is_formatted(self):
        result = tofu(AUTOMATION, "fmt", "-check", "-diff", "-recursive")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_configuration_is_valid(self):
        self.assert_each(lambda stack: tofu(self.root / stack, "validate", "-no-color"))

    def test_stacks_behave(self):
        self.assert_each(
            lambda stack: tofu(
                self.root / stack, "test", "-no-color", "-filter=tests/stack.tftest.hcl"
            )
        )

    def test_adopted_secrets_stay_in_1password(self):
        result = tofu(
            self.root / "pocket-id",
            "test",
            "-no-color",
            "-filter=tests/adoption.tftest.hcl",
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_repository_declarations_plan(self):
        # Reuse each stack's mocks, but discover what this repository declares.
        for cluster in CLUSTERS:
            for stack, discoveries in DISCOVERIES.items():
                mocks = (self.root / stack / "tests/stack.tftest.hcl").read_text()
                mocks = mocks.split('\nrun "', 1)[0]
                run = "command = plan\n"
                for name, selector in discoveries.items():
                    found = discover(cluster, selector)
                    self.assertTrue(found, f"{stack} discovers no {name} in {cluster}")
                    # HCL would otherwise expand the declarations' own templates.
                    objects = (
                        json.dumps(found).replace("${", "$${").replace("%{", "%%{")
                    )
                    run += (
                        f"override_data {{\ntarget = data.kubernetes_resources.{name}\n"
                        f"values = {{ objects = {objects} }}\n}}\n"
                    )
                variables = (self.root / stack / "variables.tf").read_text()
                if 'variable "cluster_name"' in variables:
                    run += f'variables {{ cluster_name = "{cluster}" }}\n'
                (self.root / stack / "tests/repository.tftest.hcl").write_text(
                    f'{mocks}\nrun "repository" {{\n{run}}}\n'
                )
            self.assert_each(
                lambda stack: tofu(
                    self.root / stack,
                    "test",
                    "-no-color",
                    "-filter=tests/repository.tftest.hcl",
                )
            )

    def test_firewall_rules_of_other_owners_keep_their_place(self):
        # Mocked rules need every provider attribute, so evaluate the stack's own
        # expression on plain values instead.
        source = (AUTOMATION / "cloudflare-waf/main.tf").read_text()
        rules = re.search(r"  rules = concat\(\n.*?\n  \)\n", source, re.DOTALL)[0]
        rules = rules.replace("local.declared_rules", "var.declared")
        rules = rules.replace("local.existing_rules", "var.existing")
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
                    f'variable "declared" {{}}\nvariable "existing" {{}}\nlocals {{\n{rules}}}\n'
                )
                observed = [
                    {**rule, "id": "id", "categories": None, "logging": None}
                    for rule in current
                ]
                (root / "terraform.tfvars.json").write_text(
                    json.dumps({"declared": {"app": own}, "existing": observed})
                )
                result = tofu(
                    root,
                    "console",
                    "-no-color",
                    input="jsonencode([for rule in local.rules : jsondecode(rule)])\n",
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(json.loads(json.loads(result.stdout)), expected)


class ManifestTests(unittest.TestCase):
    def test_deployed_stacks_keep_their_resources(self):
        for cluster in CLUSTERS:
            stacks = [
                resource
                for resource in repository_resources(f"clusters/{cluster}/automation")
                if resource["kind"] == "Terraform"
            ]
            self.assertTrue(stacks)
            for stack in stacks:
                name = stack["metadata"]["name"]
                with self.subTest(cluster=cluster, stack=name):
                    self.assertIn(name, STACKS)
                    self.assertEqual(
                        stack["spec"]["path"], f"./platform/automation/{name}"
                    )
                    self.assertFalse(stack["spec"]["destroyResourcesOnDeletion"])

    def test_stack_variables_are_declared_and_supplied(self):
        for resource in repository_resources(f"clusters/{CLUSTERS[0]}/automation"):
            if resource["kind"] != "Terraform":
                continue
            name = resource["metadata"]["name"]
            supplied = {variable["name"] for variable in resource["spec"]["vars"]}
            for source in resource["spec"]["varsFrom"]:
                supplied |= {key.split(":")[-1] for key in source["varsKeys"]}
            blocks = re.findall(
                r'^variable "(\w+)" \{\n(.*?)^\}',
                (AUTOMATION / name / "variables.tf").read_text(),
                re.DOTALL | re.MULTILINE,
            )
            required = {
                variable
                for variable, body in blocks
                if not re.search(r"^  default ", body, re.MULTILINE)
            }
            with self.subTest(stack=name):
                self.assertEqual(supplied, required)

    def test_backups_can_never_be_deleted(self):
        text = (AUTOMATION / "b2/main.tf").read_text()
        for lifecycle in ("destroy", "prevent_destroy"):
            value = "false" if lifecycle == "destroy" else "true"
            self.assertEqual(
                len(re.findall(rf"^    {lifecycle} += {value}$", text, re.MULTILINE)), 2
            )


if __name__ == "__main__":
    unittest.main()
