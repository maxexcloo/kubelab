"""Check DNS publishing validation against rendered manifests."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from support import ROOT, _rendered_manifests, read_resources


class ServiceInventoryTests(unittest.TestCase):
    def test_dns_publishing_follows_public_and_private_route_transitions(self):
        with tempfile.TemporaryDirectory() as directory:
            manifests = Path(directory)
            shutil.copytree(_rendered_manifests(), manifests, dirs_exist_ok=True)
            source = manifests / "apps/overlays/syd.yaml"
            resources = read_resources(source)
            release = next(
                resource
                for resource in resources
                if resource["kind"] == "HelmRelease"
                and resource["metadata"]["name"] == "reactive-resume"
            )
            dns = next(
                resource
                for resource in resources
                if resource["kind"] == "PrivateDNSRecord"
                and resource["metadata"]["namespace"] == "reactive-resume"
            )
            routes = release["spec"]["values"]["route"]
            composition = dns["spec"]["crossplane"]["compositionRef"]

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

            private_message = (
                "use private-dns-record without controlDOnly: true "
                "to publish a private hostname in Cloudflare"
            )
            public_message = (
                "use private-dns-record with controlDOnly: true for a public hostname"
            )

            def assert_modes(cases):
                for name, control_d_only, message in cases:
                    with self.subTest(composition=name, controlDOnly=control_d_only):
                        composition["name"] = name
                        dns["spec"].pop("controlDOnly", None)
                        if control_d_only is not None:
                            dns["spec"]["controlDOnly"] = control_d_only
                        result = check()
                        if message is None:
                            self.assertEqual(result.returncode, 0, result.stderr)
                        else:
                            self.assertNotEqual(result.returncode, 0)
                            self.assertIn(message, result.stderr)

            legacy = "private-dns-record-control-d-only"
            public_cases = (
                ("private-dns-record", True, None),
                (legacy, None, public_message),
                (legacy, True, public_message),
                ("private-dns-record", None, public_message),
                ("private-dns-record", False, public_message),
            )
            assert_modes(public_cases)

            public = routes.pop("public")
            routes["private"]["annotations"] = public["annotations"]
            assert_modes(
                (
                    ("private-dns-record", None, None),
                    ("private-dns-record", False, None),
                    ("private-dns-record", True, private_message),
                    (legacy, None, private_message),
                    (legacy, True, private_message),
                )
            )

            del routes["private"]["annotations"]
            routes["public"] = public
            assert_modes(public_cases)
