"""A migration must stop on any mismatch and never delete or write to GitHub."""

import argparse
import contextlib
import copy
import io
import sys
import unittest

from support import ROOT

sys.path.insert(0, str(ROOT / "scripts"))
import migrate_forgejo

ISSUE = {
    "number": 7,
    "title": "Broken",
    "body": "See https://github.com/user-attachments/assets/1234 and https://github.com/a/b",
    "state": "closed",
    "created_at": "2026-12-24T03:50:59Z",
    "closed_at": "2026-12-25T12:55:50Z",
    "labels": [{"name": "bug"}],
    "milestone": None,
}
COMMENT = {"body": "Fixed", "created_at": "2026-12-25T12:55:50Z"}


class FakeApi:
    def __init__(self, repositories):
        self.repositories = repositories
        self.writes = []

    def call(self, path, body=None, method=None, missing_ok=False):
        if body is None:
            name = path.removeprefix("/repos/")
            return self.repositories.get(name, {}).get("details")
        self.writes.append((method or "POST", path, body))
        if path == "/repos/migrate":
            target = f"{body['repo_owner']}/{body['repo_name']}"
            self.repositories[target] = copy.deepcopy(self.source)
            self.repositories[target]["details"] = {"mirror": body["mirror"]}
        return {}

    def pages(self, path):
        owner, name, kind = path.removeprefix("/repos/").split("?")[0].split("/", 2)
        return self.repositories[f"{owner}/{name}"].get(kind, [])


class MigrateForgejoTests(unittest.TestCase):
    def run_migration(self, change=None, private=False, **options):
        source = {
            "details": {"description": None, "full_name": "me/app", "private": private},
            "issues": [ISSUE, {"number": 8, "pull_request": {"url": "x"}}],
            "issues/comments": [COMMENT | {"issue_url": "https://x/issues/7"}],
            "labels": [{"name": "bug"}],
            "branches": [{"name": "main", "commit": {"sha": "abc"}}],
        }
        github = FakeApi({"me/app": source})
        forgejo = FakeApi({})
        forgejo.source = copy.deepcopy(source)
        # Forgejo reports Sydney times and its own commit key.
        forgejo.source["issues"][0]["closed_at"] = "2026-12-25T23:55:50+11:00"
        forgejo.source["branches"][0]["commit"] = {"id": "abc"}
        if change:
            change(forgejo.source)
        output = io.StringIO()
        defaults = {
            "check": False,
            "mirrors": "mirrors",
            "organisation": "org",
            "owner": "me",
            "skip_mirrors": False,
        }
        try:
            with contextlib.redirect_stdout(output):
                migrate_forgejo.migrate(
                    github,
                    forgejo,
                    "secret-token",
                    "app",
                    argparse.Namespace(**defaults | options),
                )
        finally:
            self.assertEqual(github.writes, [])
            self.assertNotIn("DELETE", {method for method, _, _ in forgejo.writes})
            self.assertNotIn("secret-token", output.getvalue())
        return forgejo.writes, output.getvalue()

    def test_matching_repository_is_migrated_then_mirrored(self):
        writes, output = self.run_migration()
        self.assertEqual(
            [(body.get("repo_owner"), body.get("mirror")) for _, _, body in writes],
            [("org", False), ("mirrors", True), (None, None)],
        )
        self.assertIn("issues match: 0 open, 1 closed", output)
        self.assertIn(
            "issue 7: https://github.com/user-attachments/assets/1234", output
        )
        self.assertNotIn("https://github.com/a/b", output)

    def test_only_private_mirrors_store_the_token(self):
        for private in (False, True):
            with self.subTest(private=private):
                writes, _ = self.run_migration(private=private)
                self.assertEqual("auth_password" in writes[1][2], private)

    def test_any_mismatch_stops_before_the_mirror(self):
        changes = {
            "missing": lambda source: source["issues"].clear(),
            "title": lambda source: source["issues"][0].update(title="Other"),
            "closed": lambda source: source["issues"][0].update(closed_at=None),
            "comments": lambda source: source["issues/comments"].clear(),
            "labels": lambda source: source["labels"].clear(),
            "branches": lambda source: source["branches"].clear(),
        }
        for expected, change in changes.items():
            with (
                self.subTest(expected),
                self.assertRaisesRegex(migrate_forgejo.MigrationError, expected),
            ):
                self.run_migration(change)

    def test_check_creates_nothing(self):
        with self.assertRaisesRegex(migrate_forgejo.MigrationError, "does not exist"):
            self.run_migration(check=True)


if __name__ == "__main__":
    unittest.main()
