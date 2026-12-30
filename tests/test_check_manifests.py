"""Check that manifest validation covers Kubelab's own composite resources."""

import copy
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import ROOT, repository_resources


class CompositeResourceTests(unittest.TestCase):
    def check(self, resources):
        with tempfile.TemporaryDirectory(prefix="kubelab-check.") as directory:
            (Path(directory) / "resources.yaml").write_text(
                "\n---\n".join(json.dumps(resource) for resource in resources)
            )
            return subprocess.run(
                [ROOT / "scripts/check_manifests.sh", directory],
                check=False,
                capture_output=True,
                text=True,
            )

    def test_misspelt_fields_fail_on_every_composite_kind(self):
        definitions = [
            resource
            for resource in repository_resources("clusters/syd/automation")
            if resource["kind"] == "CompositeResourceDefinition"
        ]
        applications = repository_resources("apps/overlays/syd")
        self.assertTrue(definitions)
        for definition in definitions:
            kind = definition["spec"]["names"]["kind"]
            with self.subTest(kind=kind):
                valid = next(
                    resource for resource in applications if resource["kind"] == kind
                )
                # Crossplane adds these to every composite.
                valid["spec"].setdefault("crossplane", {})["resourceRefs"] = []
                valid["status"] = {"conditions": [], "crossplane": {}}
                result = self.check([definition, valid])
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("Valid: 2,", result.stdout)

                misspelt = copy.deepcopy(valid)
                misspelt["spec"]["misspelt"] = True
                result = self.check([definition, misspelt])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"{kind} {valid['metadata']['name']}", result.stdout)
                self.assertIn("'misspelt' not allowed", result.stdout)


if __name__ == "__main__":
    unittest.main()
