"""Migrate GitHub repositories and their issues to Forgejo, checking each against GitHub.

Reads repository names, one per line, from a file or standard input. Each goes to the
organisation that owns repositories, with a code-only pull mirror beside it. Stops at the first
mismatch and never deletes anything, so a fixed run can resume with the same list. GitHub is only
read. Credentials come from the cluster's Secrets and are never printed.
"""

import argparse
import base64
import json
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ATTACHMENT = re.compile(
    r"https://(?:github\.com/user-attachments/"
    r"|github\.com/[\w.-]+/[\w.-]+/(?:assets|files)/"
    r"|(?:private-)?user-images\.githubusercontent\.com/)[^\s)>\]\"']+"
)
NAME = re.compile(r"[A-Za-z0-9._-]+")


class MigrationError(Exception):
    """A problem that must stop the run."""


class Api:
    def __init__(self, url, authorization, page_size):
        self.url = url
        self.authorization = authorization
        self.page_size = page_size

    def call(self, path, body=None, method=None, missing_ok=False):
        request = urllib.request.Request(
            self.url + path,
            data=None if body is None else json.dumps(body).encode(),
            headers={
                "Accept": "application/json",
                "Authorization": self.authorization,
                "Content-Type": "application/json",
                "User-Agent": "forgejo-migration",
            },
            method=method,
        )
        try:
            # Forgejo answers a migration only once it has finished.
            with urllib.request.urlopen(request, timeout=1800) as response:
                return json.loads(response.read() or b"null")
        except urllib.error.HTTPError as error:
            # Error bodies can echo submitted credentials.
            error.close()
            if error.code == 404 and missing_ok:
                return None
            raise MigrationError(
                f"{request.method} {self.url}{path} returned {error.code}"
            ) from None
        except (TimeoutError, urllib.error.URLError) as error:
            raise MigrationError(
                f"{request.method} {self.url}{path} failed: {error}"
            ) from None

    def pages(self, path):
        separator = "&" if "?" in path else "?"
        size = f"limit={self.page_size}&per_page={self.page_size}"
        page = 1
        items = []
        while batch := self.call(f"{path}{separator}{size}&page={page}"):
            items += batch
            page += 1
        return items


def secret(context, name):
    data = json.loads(
        subprocess.check_output(
            ["kubectl", "--context", context, "--namespace", "forgejo"]
            + ["get", "secret", name, "--output", "json"],
            text=True,
        )
    )["data"]
    return {key: base64.b64decode(value).decode() for key, value in data.items()}


def timestamp(value):
    return value and datetime.fromisoformat(value).timestamp()


def text(value):
    return (value or "").replace("\r\n", "\n").strip()


def issue_number(comment):
    # Pull request comments have no issue URL in Forgejo.
    url = comment.get("issue_url")
    return int(url.rsplit("/", 1)[1]) if url else None


def read_issues(api, repository):
    """Return each issue with its comments, leaving out pull requests."""
    comments = {}
    for comment in api.pages(f"/repos/{repository}/issues/comments"):
        comments.setdefault(issue_number(comment), []).append(
            (timestamp(comment["created_at"]), text(comment["body"]))
        )
    return {
        issue["number"]: {
            "title": issue["title"],
            "body": text(issue["body"]),
            "state": issue["state"],
            "created": timestamp(issue["created_at"]),
            "closed": timestamp(issue["closed_at"]),
            "labels": sorted(label["name"] for label in issue["labels"] or []),
            "milestone": (issue["milestone"] or {}).get("title"),
            "comments": sorted(comments.get(issue["number"], [])),
        }
        for issue in api.pages(f"/repos/{repository}/issues?state=all")
        if not issue.get("pull_request")
    }


def read_names(api, repository, kind):
    query = "?state=all" if kind == "milestones" else ""
    key = "title" if kind == "milestones" else "name"
    return {item[key] for item in api.pages(f"/repos/{repository}/{kind}{query}")}


def read_commits(api, repository, kind):
    """Map each branch or tag to its commit."""
    return {
        item["name"]: item["commit"].get("sha") or item["commit"]["id"]
        for item in api.pages(f"/repos/{repository}/{kind}")
    }


def compare_issues(expected, actual):
    """Describe every difference; issues opened in Forgejo since are not one."""
    problems = []
    for number, issue in sorted(expected.items()):
        if number not in actual:
            problems.append(f"issue {number} is missing")
            continue
        problems += [
            f"issue {number}: {field} differs"
            for field, value in issue.items()
            if actual[number][field] != value
        ]
    return problems


def compare_maps(kind, expected, actual):
    return [
        f"{kind} {name} differs or is missing"
        for name, value in sorted(expected.items())
        if actual.get(name) != value
    ]


def attachments(issues):
    return [
        (number, url)
        for number, issue in sorted(issues.items())
        for content in (issue["body"], *(body for _, body in issue["comments"]))
        for url in ATTACHMENT.findall(content)
    ]


def compare_code(github, forgejo, source, target):
    return [
        problem
        for kind in ("branches", "tags")
        for problem in compare_maps(
            f"{target} {kind}",
            read_commits(github, source, kind),
            read_commits(forgejo, target, kind),
        )
    ]


def migrate(github, forgejo, token, name, options):
    source = f"{options.owner}/{name}"
    target = f"{options.organisation}/{name}"
    mirror = f"{options.mirrors}/{name}"
    print(f"== {source}", flush=True)
    details = github.call(f"/repos/{source}")
    if details["full_name"].lower() != source.lower():
        raise MigrationError(f"{source} has moved to {details['full_name']}")
    clone = {
        "clone_addr": f"https://github.com/{source}.git",
        "private": True,
        "repo_name": name,
    }

    existing = forgejo.call(f"/repos/{target}", missing_ok=True)
    if existing and existing["mirror"]:
        raise MigrationError(f"{target} is a mirror, so it can't hold issues")
    if options.check and not existing:
        raise MigrationError(f"{target} does not exist")
    if not existing:
        forgejo.call(
            "/repos/migrate",
            clone
            | {
                "auth_token": token,
                "description": details["description"] or "",
                "issues": True,
                "labels": True,
                "lfs": True,
                "milestones": True,
                "mirror": False,
                "pull_requests": False,
                "releases": False,
                "repo_owner": options.organisation,
                "service": "github",
                "wiki": False,
            },
        )

    expected = read_issues(github, source)
    actual = read_issues(forgejo, target)
    problems = compare_issues(expected, actual)
    for kind in ("labels", "milestones"):
        absent = read_names(github, source, kind) - read_names(forgejo, target, kind)
        problems += [f"{kind}: {item} is missing" for item in sorted(absent)]
    # Work moves on in an existing repository, so only a new one must match GitHub's code.
    if not existing:
        problems += compare_code(github, forgejo, source, target)
    if problems:
        raise MigrationError(f"{target} does not match:\n  " + "\n  ".join(problems))

    opened = sum(issue["state"] == "open" for issue in expected.values())
    print(f"   {'checked' if existing else 'migrated'} {target}")
    print(f"   issues match: {opened} open, {len(expected) - opened} closed")
    if extra := sorted(set(actual) - set(expected)):
        print(f"   issues only in Forgejo: {', '.join(map(str, extra))}")
    for number, url in attachments(expected):
        print(f"   GitHub attachment in issue {number}: {url}")

    if options.skip_mirrors:
        return
    existing = forgejo.call(f"/repos/{mirror}", missing_ok=True)
    if existing and not existing["mirror"]:
        raise MigrationError(f"{mirror} is not a mirror")
    if options.check and not existing:
        raise MigrationError(f"{mirror} does not exist")
    if not existing:
        # Forgejo keeps this credential, encrypted, so give it only to private mirrors.
        login = {"auth_password": token, "auth_username": "x-access-token"}
        forgejo.call(
            "/repos/migrate",
            clone
            | (login if details["private"] else {})
            | {
                "lfs": True,
                "mirror": True,
                "repo_owner": options.mirrors,
                "service": "git",
            },
        )
        forgejo.call(
            f"/repos/{mirror}",
            {
                f"has_{unit}": False
                for unit in (
                    "issues",
                    "packages",
                    "projects",
                    "pull_requests",
                    "releases",
                    "wiki",
                )
            },
            method="PATCH",
        )
        if problems := compare_code(github, forgejo, source, mirror):
            raise MigrationError("\n  ".join(problems))
    print(f"   {'found' if existing else 'created'} {mirror}")


def read_list(path):
    content = sys.stdin.read() if path == "-" else Path(path).read_text("utf-8")
    names = [line.split("#")[0].strip() for line in content.splitlines()]
    names = list(dict.fromkeys(filter(None, names)))
    if invalid := [name for name in names if not NAME.fullmatch(name)]:
        raise MigrationError(f"Invalid repository names: {', '.join(invalid)}")
    if not names:
        raise MigrationError("The list names no repositories")
    return names


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("list", help="file of repository names, or - for stdin")
    parser.add_argument("--check", action="store_true", help="compare, create nothing")
    parser.add_argument("--context", required=True, help="kubeconfig context")
    parser.add_argument("--mirrors", default="mirrors")
    parser.add_argument("--organisation", default="excloo")
    parser.add_argument("--owner", default="maxexcloo", help="GitHub account")
    parser.add_argument("--skip-mirrors", action="store_true")
    parser.add_argument("--url", default="https://git.excloo.com")
    options = parser.parse_args()
    try:
        names = read_list(options.list)
        token = secret(options.context, "forgejo-github").get("token")
        if not token:
            raise MigrationError("provider-github-read-token is empty in 1Password")
        # Only an administrator can migrate into an organisation.
        admin = secret(options.context, "forgejo-credentials")
        login = base64.b64encode(f"{admin['username']}:{admin['password']}".encode())
        github = Api("https://api.github.com", f"Bearer {token}", 100)
        forgejo = Api(
            urllib.parse.urljoin(options.url, "/api/v1"), f"Basic {login.decode()}", 50
        )
        # Find unreadable repositories before changing anything.
        for name in names:
            github.call(f"/repos/{options.owner}/{name}")
        for name in names:
            migrate(github, forgejo, token, name, options)
    except subprocess.CalledProcessError:
        sys.exit("Stopped: could not read a credentials Secret")
    except MigrationError as error:
        sys.exit(f"Stopped: {error}")
    print(
        "All repositories match. Releases, wikis and pull requests were not migrated."
    )


if __name__ == "__main__":
    main()
