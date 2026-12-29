"""Check which changes skip the full checks and Homelab's monitoring refresh."""

import subprocess
import tempfile
import unittest
from pathlib import Path

from support import ROOT

RELEASE = """\
spec:
  values:
    controllers:
      main:
        containers:
          main:
            image:
              repository: ghcr.io/maxexcloo/studio
              tag: 2026.12.28.8389
            probes:
              readiness:
                path: /health
    route:
      main:
        hostnames:
          - studio.excloo.dev
"""
STUDIO = "apps/base/studio/helm-release.yaml"
TAG = "tag: 2026.12.28.8389"


class ImageTagsOnlyTests(unittest.TestCase):
    def tags_only(self, path, before, after):
        with tempfile.TemporaryDirectory() as directory:

            def git(*arguments):
                subprocess.run(
                    [
                        "git",
                        "-c",
                        "commit.gpgsign=false",
                        "-c",
                        "core.hooksPath=/dev/null",
                        "-c",
                        "user.email=test@example.com",
                        "-c",
                        "user.name=Test",
                        *arguments,
                    ],
                    cwd=directory,
                    check=True,
                    capture_output=True,
                )

            git("init")
            file = Path(directory, path)
            file.parent.mkdir(parents=True)
            for content in (before, after):
                if content is not None:
                    file.write_text(content)
                else:
                    file.unlink(missing_ok=True)
                git("add", "--all")
                git("commit", "--allow-empty", "--message", "Test")
            result = subprocess.run(
                [ROOT / "scripts/image_tags_only.sh", "HEAD^1", "HEAD"],
                cwd=directory,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.stderr, "")
            return result.returncode == 0

    def test_image_tag_changes_skip_checks(self):
        for tag in (
            "2026.12.28.8397",
            "2026.12.28-108",
            "v2.39.4",
            "8.12.2-alpine",
            "latest@sha256:" + "a" * 64,
        ):
            with self.subTest(tag=tag):
                self.assertTrue(
                    self.tags_only(STUDIO, RELEASE, RELEASE.replace(TAG, f"tag: {tag}"))
                )

    def test_other_changes_run_checks(self):
        bumped = RELEASE.replace(TAG, "tag: 2026.12.28.8397")
        for name, before, after in (
            ("added", None, RELEASE),
            ("deleted", RELEASE, None),
            ("empty", RELEASE, RELEASE),
            ("indentation", RELEASE, RELEASE.replace(TAG, f"  {TAG}\n")),
            ("number", RELEASE, RELEASE.replace(TAG, "tag: 1.10")),
            ("probe", RELEASE, bumped.replace("/health", "/ready")),
            ("removed tag", RELEASE, RELEASE.replace(f"              {TAG}\n", "")),
            ("repository", RELEASE, bumped.replace("ghcr.io", "docker.io")),
            ("route", RELEASE, bumped.replace("studio.excloo", "new.excloo")),
        ):
            with self.subTest(name):
                self.assertFalse(self.tags_only(STUDIO, before, after))

    def test_tags_outside_app_releases_run_checks(self):
        for path in (
            "apps/sources/immich.yaml",
            "platform/networking/cloudflared/helm-release.yaml",
        ):
            with self.subTest(path):
                self.assertFalse(
                    self.tags_only(
                        path, RELEASE, RELEASE.replace(TAG, "tag: 2026.12.28.8397")
                    )
                )


if __name__ == "__main__":
    unittest.main()
