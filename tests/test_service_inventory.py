"""Check route label validation against rendered manifests."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import ROOT, _rendered_manifests, read_resources


class ServiceInventoryTests(unittest.TestCase):
    def test_automation_labels_match_their_routes(self):
        with tempfile.TemporaryDirectory() as directory:
            manifests = Path(directory)
            shutil.copytree(_rendered_manifests(), manifests, dirs_exist_ok=True)
            source = manifests / "apps/overlays/syd.yaml"
            resources = read_resources(source)
            routes = next(
                resource["spec"]["values"]["route"]
                for resource in resources
                if resource["kind"] == "HelmRelease"
                and resource["metadata"]["name"] == "reactive-resume"
            )

            def check():
                source.write_text(
                    "\n---\n".join(json.dumps(resource) for resource in resources)
                )
                return subprocess.run(
                    ["scripts/check_service_metadata.sh", str(manifests)],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )

            result = check()
            self.assertEqual(result.returncode, 0, result.stderr)
            private, public = routes["private"], routes["public"]

            hostnames = private["hostnames"]
            private["hostnames"] = hostnames[1:]
            self.assertIn("only cluster hostnames", check().stderr)
            private["hostnames"] = hostnames

            public["labels"]["automation.excloo.dev/private-dns"] = "true"
            self.assertIn("without the private gateway", check().stderr)
            del public["labels"]["automation.excloo.dev/private-dns"]

            del public["labels"]["automation.excloo.dev/cloudflare-access"]
            self.assertIn("must be set together", check().stderr)
