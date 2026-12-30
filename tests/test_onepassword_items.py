"""Tests for the 1Password item reconciler."""

import contextlib
import copy
import importlib.util
import io
import unittest
import urllib.error
from unittest.mock import Mock, patch

from support import CLUSTERS, ROOT, repository_resources

RECONCILER_PATH = ROOT / "platform/secrets/onepassword-items/reconcile.py"
SPEC = importlib.util.spec_from_file_location("onepassword_items", RECONCILER_PATH)
RECONCILER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RECONCILER)


def item_configuration(**overrides):
    return RECONCILER.new_item() | overrides


def discover(*, routes=(), secrets=(), composites=None):
    def kubernetes_list(path):
        if "httproutes" in path:
            return list(routes)
        if "automation.excloo.dev" in path:
            return (composites or {}).get(path.rsplit("/", 1)[-1], [])
        return list(secrets) if path.endswith("/externalsecrets") else []

    with patch.object(RECONCILER, "kubernetes_list", side_effect=kubernetes_list):
        return RECONCILER.discover_items()


def reconcile(desired, connect, *, ready=True):
    """Run the reconciler against a fake Connect, returning its output."""
    with (
        patch.object(RECONCILER, "connect", connect),
        patch.object(RECONCILER, "discover_items", return_value=desired),
        patch.object(RECONCILER, "flux_ready", return_value=ready),
        contextlib.redirect_stdout(io.StringIO()) as output,
    ):
        RECONCILER.main()
    return output.getvalue()


class FakeConnect:
    """An in-memory vault; on_post runs just before a POST is stored."""

    def __init__(self, items=(), on_post=None):
        self.items = {item["id"]: dict(item) for item in items}
        self.on_post = on_post
        self.writes = []

    def __call__(self, path, *, body=None, method="GET"):
        if path == "/vaults":
            return [{"id": "vault"}]
        item_id = path.removeprefix("/vaults/vault/items").strip("/")
        if method == "GET":
            return copy.deepcopy(
                self.items[item_id] if item_id else list(self.items.values())
            )
        self.writes.append((method, copy.deepcopy(body) if body else item_id))
        if method == "DELETE":
            return self.items.pop(item_id) and None
        if method == "POST":
            if self.on_post:
                self.on_post(self.items)
            item_id = "created"
        # Connect returns notes ahead of sectioned fields, lists sections by label
        # and omits empty values.
        stored = copy.deepcopy(body) | {"id": item_id}
        stored.get("sections", []).sort(key=lambda section: section.get("label", ""))
        stored["fields"].sort(
            key=lambda field: (bool(field.get("section")), field["id"] != "notesPlain")
        )
        for field in stored["fields"]:
            if field.get("value") == "":
                del field["value"]
        self.items[item_id] = stored
        return copy.deepcopy(stored)


class ReconcilerTests(unittest.TestCase):
    def test_sections_and_fields_sort_once(self):
        def field(label, section=None):
            entry = {"id": label, "label": label, "value": "keep"}
            return entry | ({"section": {"id": section}} if section else {})

        sections = [
            {"id": "z", "label": "Weather"},
            {"id": "v", "label": "Virtual Keys"},
            {"id": "h", "label": "Air Quality"},
            {"id": "p", "label": "Providers"},
            {"id": "a", "label": "Application"},
        ]
        connect = FakeConnect(
            [
                {
                    "category": "LOGIN",
                    "fields": [
                        field("notesPlain"),
                        field("password"),
                        field("weather-b", "z"),
                        field("weather-a", "z"),
                        field("virtual-key-a", "v"),
                        field("air-a", "h"),
                        field("provider-b-api-key", "p"),
                        field("provider-a-api-key", "p"),
                        field("token", "a"),
                        field("username"),
                    ],
                    "id": "item",
                    "sections": sections,
                    "tags": ["Kubelab"],
                    "title": "App",
                }
            ]
        )
        desired = {"App": item_configuration(login=True)}
        reconcile(desired, connect, ready=False)
        [(method, updated)] = connect.writes
        self.assertEqual(method, "PUT")
        self.assertEqual(
            [section["label"] for section in updated["sections"]],
            ["Application", "Providers", "Virtual Keys", "Air Quality", "Weather"],
        )
        self.assertEqual(
            [entry["label"] for entry in updated["fields"]],
            [
                "username",
                "password",
                "token",
                "provider-a-api-key",
                "provider-b-api-key",
                "virtual-key-a",
                "air-a",
                "weather-a",
                "weather-b",
                "notesPlain",
            ],
        )
        self.assertEqual({entry["value"] for entry in updated["fields"]}, {"keep"})
        reconcile(desired, connect, ready=False)
        self.assertEqual(len(connect.writes), 1)

    def test_missing_pushed_items_are_created_without_their_pushed_fields(self):
        for login, category in ((True, "LOGIN"), (False, "SERVER")):
            with self.subTest(category=category):
                desired = {
                    "App": item_configuration(
                        fields={"oidc-client-secret", "provider-api-key"},
                        login=login,
                        pushed={"oidc-client-secret"},
                    )
                }
                connect = FakeConnect()
                reconcile(desired, connect, ready=False)
                [(method, created)] = connect.writes
                self.assertEqual((method, created["category"]), ("POST", category))
                self.assertEqual(
                    [section["label"] for section in created["sections"]],
                    ["Authentication", "Providers"],
                )
                # Consumers must keep waiting rather than read an empty secret.
                self.assertEqual(
                    [field["label"] for field in created["fields"]],
                    ["provider-api-key"],
                )
                reconcile(desired, connect, ready=False)
                self.assertEqual(len(connect.writes), 1)
                # The PushSecret appends its field, which then joins its section.
                connect.items["created"]["fields"].append(
                    {
                        "id": "x",
                        "label": "oidc-client-secret",
                        "type": "CONCEALED",
                        "value": "pushed",
                    }
                )
                reconcile(desired, connect, ready=False)
                self.assertEqual(len(connect.writes), 2)
                field = connect.items["created"]["fields"][0]
                self.assertEqual(field["value"], "pushed")
                self.assertEqual(field["section"]["label"], "Authentication")

    def test_creation_never_leaves_a_duplicate_of_a_pushed_item(self):
        pushed = {
            "category": "SERVER",
            "fields": [{"id": "x", "label": "oidc-client-secret", "value": "pushed"}],
            "id": "pushed",
            "title": "App",
        }
        connect = FakeConnect(on_post=lambda items: items.update(pushed=pushed))
        desired = {
            "App": item_configuration(
                fields={"oidc-client-secret"},
                login=True,
                pushed={"oidc-client-secret"},
            )
        }
        output = reconcile(desired, connect, ready=False)
        self.assertEqual(list(connect.items), ["pushed"])
        self.assertIn("App was created elsewhere", output)

        # An item that appears after the initial listing is never duplicated.
        connect = FakeConnect([pushed])
        with patch.object(RECONCILER, "connect", connect):
            self.assertFalse(RECONCILER.create_item("vault", {"title": "App"}))
        self.assertEqual(connect.writes, [])

    def test_kustomization_readiness_tracks_git_and_oci_source_revisions(self):
        for kind, plural, revision in (
            ("GitRepository", "gitrepositories", "main@sha1:abc"),
            ("OCIRepository", "ocirepositories", "main@sha256:abc"),
        ):
            with self.subTest(kind=kind):
                resource = {
                    "metadata": {"namespace": "flux-system", "generation": 1},
                    "spec": {"sourceRef": {"kind": kind, "name": "apps"}},
                    "status": {
                        "conditions": [{"type": "Ready", "status": "True"}],
                        "observedGeneration": 1,
                        "lastAppliedRevision": revision,
                    },
                }
                source = {"status": {"artifact": {"revision": revision}}}
                with patch.object(
                    RECONCILER, "kubernetes_request", return_value=source
                ) as request:
                    self.assertTrue(RECONCILER.kustomization_ready(resource))
                    request.assert_called_once_with(
                        "/apis/source.toolkit.fluxcd.io/v1/namespaces/flux-system/"
                        f"{plural}/apps"
                    )
                    resource["status"]["lastAppliedRevision"] = "older"
                    self.assertFalse(RECONCILER.kustomization_ready(resource))
                    resource["status"]["lastAppliedRevision"] = revision
                    source["spec"] = {"suspend": True}
                    self.assertFalse(RECONCILER.kustomization_ready(resource))

    def test_secret_ownership_preserves_generation_for_multiple_items(self):
        owner, shared = "Application", "Shared"
        secret = {
            "kind": "ExternalSecret",
            "metadata": {
                "name": "app",
                "namespace": "app",
                "annotations": {"onepassword.excloo.dev/generate-fields": "password"},
            },
            "spec": {
                "secretStoreRef": {"name": "onepassword"},
                "data": [
                    {"remoteRef": {"key": owner, "property": "password"}},
                    {"remoteRef": {"key": shared, "property": "token"}},
                ],
            },
        }
        route = {
            "metadata": {
                "name": "app",
                "namespace": "app",
                "annotations": {
                    "gethomepage.dev/name": owner,
                    "onepassword.excloo.dev/item": owner,
                },
            },
            "spec": {"hostnames": ["app.example.net"]},
        }
        desired = discover(routes=[route], secrets=[secret])
        self.assertEqual(desired[owner]["generate"], {"password"})
        self.assertEqual(desired[shared]["generate"], set())

    def test_items_are_found_by_title_and_keep_it(self):
        current = {
            "category": "LOGIN",
            "fields": [
                {"id": "password", "label": "password", "value": "keep-password"}
            ],
            "id": "item-id",
            "tags": ["Kubelab"],
            "title": "Application",
            "urls": [
                {"href": "https://old.example.net", "label": "Sign In", "primary": True}
            ],
            "vault": {"id": "vault"},
        }
        desired = {
            "Application": item_configuration(
                fields={"password"},
                login=True,
                urls={"https://app.example.net"},
            )
        }
        writes = []

        def connect(path, *, body=None, method="GET"):
            if path == "/vaults":
                return [{"id": "vault"}]
            if path == "/vaults/vault/items":
                return [{key: current[key] for key in ["id", "title"]}]
            self.assertEqual(path, "/vaults/vault/items/item-id")
            if method == "PUT":
                writes.append(copy.deepcopy(body))
                current.clear()
                current.update(copy.deepcopy(body))
            else:
                self.assertEqual(method, "GET")
            return copy.deepcopy(current)

        reconcile(desired, connect)
        reconcile(desired, connect)
        self.assertEqual(len(writes), 1)
        self.assertEqual(current["id"], "item-id")
        self.assertEqual(current["title"], "Application")
        self.assertEqual(current["fields"][0]["value"], "keep-password")
        self.assertEqual(
            current["urls"], [{"href": "https://app.example.net", "primary": True}]
        )

    def test_prefixed_titles_rename_items_in_place(self):
        def item(item_id, title, *tags):
            return {
                "category": "SERVER",
                "fields": [
                    {"id": "a", "label": "provider-api-key", "value": "typed"},
                    {"id": "b", "label": "session-secret", "value": "generated"},
                    {"id": "c", "label": "unreferenced", "value": "extra"},
                ],
                "id": item_id,
                "tags": list(tags),
                "title": title,
            }

        configuration = item_configuration(
            fields={"provider-api-key", "session-secret"}, generate={"session-secret"}
        )
        # Reversing the manifests reverses the rename.
        for before, after in (
            ("Bifrost", "App: Bifrost"),
            ("App: Bifrost", "Bifrost"),
            ("Backblaze B2: Beszel", "Platform: Backblaze B2: Beszel"),
        ):
            with self.subTest(after=after):
                stored = item("original", before, "Kubelab")
                desired = {after: configuration}
                connect = FakeConnect([stored])
                # Nothing is created or removed while manifests are rolling out.
                output = reconcile(desired, connect, ready=False)
                self.assertEqual(connect.writes, [])
                self.assertIn(f"{before} waits for Flux", output)
                with patch.dict(RECONCILER.os.environ, {"DRY_RUN": "true"}):
                    output = reconcile(desired, connect)
                self.assertEqual(connect.writes, [])
                self.assertIn(f"{before} would be renamed to {after}", output)
                reconcile(desired, connect)
                self.assertEqual(connect.writes, [("PUT", stored | {"title": after})])
                self.assertEqual(list(connect.items), ["original"])

        # OpenTofu renames its own items; a placeholder must not take their place.
        connect = FakeConnect([item("homelab", "Resend", "Homelab")])
        with self.assertRaisesRegex(RuntimeError, "Resend needs its rename"):
            reconcile({"Platform: Resend": configuration}, connect)
        self.assertEqual(connect.writes, [])

    def test_unclear_prefixed_titles_are_left_alone(self):
        def stored(*titles):
            return [
                {"category": "SERVER", "fields": [], "id": title, "title": title}
                | {"tags": ["Kubelab"]}
                for title in titles
            ]

        configuration = item_configuration(generate={"session-secret"})
        old, new = "Bifrost", "App: Bifrost"
        for declared, existing in (
            # A PushSecret created the new title before the rename.
            ({new}, (old, new)),
            ({old}, (old, new)),
            # Manifests are part-way through a rollout.
            ({old, new}, (old,)),
            ({old, new}, (new,)),
            ({old, new}, (old, new)),
        ):
            with self.subTest(declared=declared, existing=existing):
                connect = FakeConnect(stored(*existing))
                with self.assertRaisesRegex(RuntimeError, "unclear 1Password item"):
                    reconcile(dict.fromkeys(declared, configuration), connect)
                self.assertEqual(connect.writes, [])

        # A duplicated old title can't be matched to one item.
        duplicates = stored(old, old)
        duplicates[1]["id"] = "second"
        connect = FakeConnect(duplicates)
        with self.assertRaisesRegex(RuntimeError, "duplicate 1Password item title"):
            reconcile({new: configuration}, connect)
        self.assertEqual(connect.writes, [])

        # One subject under both prefixes is two items.
        self.assertEqual(
            RECONCILER.match_titles(
                {"App: Resend", "Platform: Resend"}, {"Platform: Resend"}
            ),
            ({}, set()),
        )

    def test_repository_titles_carry_one_prefix(self):
        for cluster in CLUSTERS:
            titles = set()
            for path in (
                f"apps/overlays/{cluster}",
                f"clusters/{cluster}/automation",
                f"clusters/{cluster}/platform",
            ):
                for resource in repository_resources(path):
                    kind, spec = resource["kind"], resource.get("spec", {})
                    sources = [resource["metadata"]]
                    if kind == "ExternalSecret":
                        titles |= {
                            data["remoteRef"]["key"] for data in spec.get("data", [])
                        }
                    elif kind in {"PocketIDClient", "ResendKey"} and "item" in spec:
                        titles.add(spec["item"])
                    elif kind == "HelmRelease":
                        sources += (spec.get("values", {}).get("route") or {}).values()
                    for source in sources:
                        values = source.get("annotations") or {}
                        titles.add(values.get("onepassword.excloo.dev/item"))
            titles.discard(None)
            with self.subTest(cluster=cluster):
                self.assertTrue(titles)
                prefixes = RECONCILER.TITLE_PREFIXES
                self.assertEqual(
                    {title for title in titles if not title.startswith(prefixes)}, set()
                )
                # A reference with the wrong prefix would share its subject.
                subjects = [title.split(": ", 1)[1] for title in titles]
                self.assertEqual(len(subjects), len(set(subjects)))

    def test_route_urls_reconcile_and_preserve_existing_labels(self):
        current = {
            "urls": [
                {
                    "href": "https://app.mbk.internal.example.net",
                    "label": "Private",
                    "primary": True,
                },
                {"href": "https://app.excloo.com", "label": "Public"},
            ]
        }
        desired = item_configuration(
            urls={"https://app.syd.internal.example.net", "https://app.excloo.com"}
        )
        pending = RECONCILER.normalise_item(
            copy.deepcopy(current), "App", desired, "vault"
        )
        self.assertIn(
            "https://app.mbk.internal.example.net",
            [url["href"] for url in pending["urls"]],
        )
        result = RECONCILER.normalise_item(
            copy.deepcopy(current), "App", desired, "vault", allow_removal=True
        )
        self.assertEqual(
            result["urls"],
            [
                {"href": "https://app.excloo.com", "label": "Public", "primary": True},
                {"href": "https://app.syd.internal.example.net"},
            ],
        )
        repeated = RECONCILER.normalise_item(
            copy.deepcopy(result), "App", desired, "vault", allow_removal=True
        )
        self.assertEqual(result, repeated)
        without_route = item_configuration()
        removed = RECONCILER.normalise_item(
            copy.deepcopy(result), "App", without_route, "vault", allow_removal=True
        )
        self.assertEqual(removed["urls"], [])

    def test_server_category_removes_only_unused_empty_login_fields(self):
        current = {
            "fields": [
                {
                    "id": "username",
                    "label": "username",
                    "purpose": "USERNAME",
                    "value": "",
                },
                {
                    "id": "password",
                    "label": "password",
                    "purpose": "PASSWORD",
                    "value": "",
                },
                {"id": "token", "label": "provider-api-key", "value": "keep"},
            ]
        }
        result = RECONCILER.normalise_item(
            copy.deepcopy(current), "App", item_configuration(), "vault"
        )
        self.assertEqual(result["category"], "SERVER")
        self.assertEqual([field["id"] for field in result["fields"]], ["token"])
        current["fields"][1]["value"] = "real-password"
        result = RECONCILER.normalise_item(
            current, "App", item_configuration(fields={"username"}), "vault"
        )
        self.assertEqual(
            {field["id"] for field in result["fields"]},
            {"username", "password", "token"},
        )
        self.assertTrue(all("purpose" not in field for field in result["fields"]))

    def test_items_list_every_hostname_of_their_app(self):
        def route(name, namespace, app, hostnames, item=None):
            return {
                "metadata": {
                    "annotations": {"onepassword.excloo.dev/item": item}
                    if item
                    else {},
                    "labels": {"app.kubernetes.io/name": app},
                    "name": name,
                    "namespace": namespace,
                },
                "spec": {"hostnames": hostnames},
            }

        routes = [
            route("app", "app", "app", ["app.example.com"], item="App"),
            route("app-private", "app", "app", ["app.example.com", "app.example.net"]),
            route("other", "app", "other", ["other.example.net"]),
            route("app", "elsewhere", "app", ["elsewhere.example.net"]),
        ]
        self.assertEqual(
            discover(routes=routes)["App"]["urls"],
            {"https://app.example.com", "https://app.example.net"},
        )

    def test_absent_and_empty_sections_do_not_create_perpetual_drift(self):
        current = {"category": "LOGIN", "fields": [], "urls": []}
        wanted = dict(current, sections=[])
        self.assertEqual(RECONCILER.comparable(current), RECONCILER.comparable(wanted))
        current["sections"] = None
        self.assertEqual(RECONCILER.comparable(current), RECONCILER.comparable(wanted))
        wanted["sections"] = [{"id": "providers", "label": "Providers"}]
        self.assertNotEqual(
            RECONCILER.comparable(current), RECONCILER.comparable(wanted)
        )

    def test_external_credentials_get_empty_placeholders_without_overwriting_values(
        self,
    ):
        desired = item_configuration(
            fields={"certificate-base64", "external-token", "password"}
        )
        current = {
            "fields": [{"id": "password", "label": "password", "value": "keep-me"}]
        }
        result = RECONCILER.normalise_item(current, "Application", desired, "vault")
        fields = {field["label"]: field for field in result["fields"]}
        self.assertEqual(fields["password"]["value"], "keep-me")
        self.assertEqual(fields["external-token"]["value"], "")
        self.assertEqual(fields["external-token"]["type"], "CONCEALED")
        self.assertNotIn("generate", fields["external-token"])
        self.assertEqual(fields["certificate-base64"]["type"], "CONCEALED")
        # Connect returns a stored placeholder without a value; leave it unchanged.
        stored = copy.deepcopy(result)
        for field in stored["fields"]:
            if field.get("value") == "":
                del field["value"]
        again = RECONCILER.normalise_item(
            copy.deepcopy(stored), "Application", desired, "vault"
        )
        self.assertEqual(RECONCILER.comparable(again), RECONCILER.comparable(stored))

    def test_unsupported_field_formats_are_rejected(self):
        desired = item_configuration(
            fields={"app-key"}, formats={"app-key": "unsupported"}
        )
        with self.assertRaisesRegex(RuntimeError, "unsupported field formats"):
            RECONCILER.normalise_item({}, "Application", desired, "vault")

    def test_bifrost_virtual_key_is_generated_once_with_its_prefix(self):
        desired = item_configuration(
            fields={"virtual-key"},
            formats={"virtual-key": "bifrost"},
            generate={"virtual-key"},
        )
        current = RECONCILER.normalise_item({}, "Bifrost", desired, "vault")
        self.assertRegex(current["fields"][0]["value"], r"^sk-bf-[0-9a-f]{48}$")
        repeated = RECONCILER.normalise_item(
            copy.deepcopy(current), "Bifrost", desired, "vault"
        )
        self.assertEqual(repeated, current)

    def test_unreferenced_fields_are_pruned_only_when_ready(self):
        desired = item_configuration(fields={"provider-api-key"}, login=True)
        current = {
            "fields": [
                {"id": "notesPlain", "label": "notesPlain", "purpose": "NOTES"},
                {"id": "username", "label": "username", "purpose": "USERNAME"},
                {"id": "password", "label": "password", "purpose": "PASSWORD"},
                {"id": "otp", "label": "one-time password", "type": "OTP"},
                {"id": "kept", "label": "provider-api-key", "value": "keep"},
                {"id": "old", "label": "retired-api-key", "value": "old"},
                {"id": "note", "label": "retired-note", "type": "STRING"},
            ]
        }
        pending = RECONCILER.normalise_item(
            copy.deepcopy(current), "Application", desired, "vault"
        )
        self.assertEqual(len(pending["fields"]), 5)
        ready = RECONCILER.normalise_item(
            copy.deepcopy(current),
            "Application",
            desired,
            "vault",
            allow_removal=True,
        )
        self.assertEqual(
            {field["id"] for field in ready["fields"]},
            {"kept", "notesPlain", "otp"},
        )

    def test_empty_managed_sections_are_pruned_once_ready(self):
        def section(name):
            return {"id": name.lower(), "label": name}

        connect = FakeConnect(
            [
                {
                    "category": "LOGIN",
                    "fields": [
                        {
                            "id": "old",
                            "label": "retired-token",
                            "section": section("Application"),
                            "value": "old",
                        },
                        {
                            "id": "kept",
                            "label": "database-password",
                            "section": {"id": "database"},
                            "type": "CONCEALED",
                            "value": "keep",
                        },
                    ],
                    "id": "item",
                    "sections": [
                        section("Application"),
                        section("Authentication"),
                        section("Database"),
                        section("Providers"),
                        section("Weather"),
                        {"id": "unlabelled"},
                    ],
                    "tags": ["Kubelab"],
                    "title": "App",
                }
            ]
        )
        desired = {
            "App": item_configuration(
                fields={"database-password", "oidc-client-secret"},
                login=True,
                pushed={"oidc-client-secret", "password"},
            )
        }

        def section_ids():
            return {entry["id"] for entry in connect.items["item"]["sections"]}

        reconcile(desired, connect, ready=False)
        self.assertEqual(len(section_ids()), 6)
        connect.writes.clear()
        reconcile(desired, connect)
        # The PushSecret has yet to publish into Authentication.
        self.assertEqual(
            section_ids(), {"authentication", "database", "unlabelled", "weather"}
        )
        reconcile(desired, connect)
        self.assertEqual(len(connect.writes), 1)
        # Nothing needs Authentication once its field is no longer pushed.
        desired["App"]["pushed"].clear()
        desired["App"]["fields"].remove("oidc-client-secret")
        reconcile(desired, connect)
        self.assertEqual(section_ids(), {"database", "unlabelled", "weather"})
        reconcile(desired, connect)
        self.assertEqual(len(connect.writes), 2)

    def test_logins_drop_blank_sign_in_fields_without_perpetual_writes(self):
        def sign_in(label, **extra):
            return {
                "id": label,
                "label": label,
                "purpose": label.upper(),
                "type": "CONCEALED" if label == "password" else "STRING",
            } | extra

        class LoginConnect(FakeConnect):
            """Restores blank sign-in fields on every update, as Connect does."""

            def __call__(self, path, *, body=None, method="GET"):
                result = super().__call__(path, body=body, method=method)
                for item in self.items.values() if method == "PUT" else ():
                    labels = {field["label"] for field in item["fields"]}
                    item["fields"] += [
                        sign_in(label)
                        for label in ("username", "password")
                        if label not in labels
                    ]
                return result

        def item(*fields):
            return {
                "category": "LOGIN",
                "fields": list(fields),
                "id": "item",
                "tags": ["Kubelab"],
                "title": "App",
                "vault": {"id": "vault"},
            }

        blank = item(sign_in("username"), sign_in("password"))
        desired = {"App": item_configuration(login=True)}
        connect = LoginConnect([blank])
        reconcile(desired, connect)
        self.assertEqual(connect.writes, [])

        # Another change drops them from the write, and their return is no drift.
        desired["App"]["urls"] = {"https://app.example.net"}
        reconcile(desired, connect)
        reconcile(desired, connect)
        [(method, updated)] = connect.writes
        self.assertEqual((method, updated["fields"]), ("PUT", []))
        self.assertEqual(len(connect.items["item"]["fields"]), 2)

        # Real values stay, as do blank fields that a manifest references.
        result = RECONCILER.normalise_item(
            item(sign_in("username", value="owner"), sign_in("password")),
            "App",
            item_configuration(fields={"password"}, login=True),
            "vault",
            allow_removal=True,
        )
        self.assertEqual(
            [field["label"] for field in result["fields"]], ["username", "password"]
        )

        # A missing referenced field still gets its placeholder.
        connect = FakeConnect([item()])
        desired = {"App": item_configuration(fields={"password"}, login=True)}
        reconcile(desired, connect)
        reconcile(desired, connect)
        self.assertEqual(len(connect.writes), 1)

    def test_sectionless_fields_join_the_section_for_their_first_word(self):
        providers = {"id": "existing", "label": "Providers"}
        current = {
            "fields": [
                {"id": "a", "label": "provider-a-api-key", "section": providers},
                {"id": "b", "label": "provider-b-api-key", "value": "keep"},
                {"id": "c", "label": "app-one", "section": {"id": "custom"}},
                {"id": "d", "label": "cookie-secret"},
                {"id": "e", "label": "oidc-client-id"},
                {"id": "f", "label": "oauth2-proxy-cookie-secret"},
                {"id": "notesPlain", "label": "notesPlain"},
                {"id": "username", "label": "username", "value": "keep"},
            ],
            "sections": [providers, {"id": "custom"}],
        }
        result = RECONCILER.normalise_item(
            current, "App", item_configuration(fields={"app-two"}), "vault"
        )
        fields = {field["label"]: field for field in result["fields"]}
        self.assertEqual(fields["provider-b-api-key"]["section"], providers)
        self.assertEqual(fields["provider-b-api-key"]["value"], "keep")
        self.assertEqual(fields["app-one"]["section"], {"id": "custom"})
        application = {"id": "application", "label": "Application"}
        self.assertEqual(fields["app-two"]["section"], application)
        self.assertEqual(fields["cookie-secret"]["section"], application)
        authentication = {"id": "authentication", "label": "Authentication"}
        self.assertEqual(fields["oidc-client-id"]["section"], authentication)
        self.assertEqual(
            fields["oauth2-proxy-cookie-secret"]["section"], authentication
        )
        self.assertNotIn("section", fields["notesPlain"])
        self.assertNotIn("section", fields["username"])
        self.assertEqual(result["sections"].count(application), 1)
        repeated = RECONCILER.normalise_item(
            copy.deepcopy(result),
            "App",
            item_configuration(fields={"app-two"}),
            "vault",
        )
        self.assertEqual(repeated, result)

    def test_http_errors_do_not_expose_response_credentials(self):
        error = urllib.error.HTTPError(
            "http://connect/v1/items",
            400,
            "Bad Request",
            {},
            io.BytesIO(b'{"password": "private-value"}'),
        )
        with (
            patch.object(RECONCILER.urllib.request, "urlopen", side_effect=error),
            self.assertRaisesRegex(RuntimeError, "returned 400$") as caught,
        ):
            RECONCILER.request("http://connect/v1/items", token="private-token")
        self.assertNotIn("private-value", str(caught.exception))
        self.assertTrue(error.closed)

    def test_category_change_skips_a_non_pushed_item(self):
        item_id = "a" * 26
        current = {
            "category": "SERVER",
            "fields": [
                {"id": "password", "label": "password", "value": "preserve-me"},
                {"id": "oidc-client-id", "label": "oidc-client-id", "value": "pushed"},
            ],
            "id": item_id,
            "tags": ["Kubelab"],
            "title": "Application",
        }
        connect = Mock(
            side_effect=[
                [{"id": "vault"}],
                [{"id": item_id, "title": "Application"}],
                current,
            ]
        )
        with self.assertRaisesRegex(RuntimeError, "wrong category"):
            reconcile({"Application": item_configuration(login=True)}, connect)
        self.assertEqual(connect.call_count, 3)

    def test_pushed_server_item_receives_fields_without_category_change(self):
        current = {
            "category": "SERVER",
            "fields": [
                {"id": "notesPlain", "label": "notesPlain", "type": "STRING"},
                {"id": "x", "label": "oidc-client-secret", "value": "pushed"},
                {"id": "y", "label": "manual-token", "value": "keep"},
            ],
            "id": "old",
            "tags": ["Kubelab"],
            "title": "Application",
            "vault": {"id": "vault"},
            "version": 2,
        }
        calls = []

        def connect(path, *, body=None, method="GET"):
            calls.append((method, path, copy.deepcopy(body)))
            if path == "/vaults":
                return [{"id": "vault"}]
            if path == "/vaults/vault/items" and method == "GET":
                return [{"id": "old", "title": "Application"}]
            if path == "/vaults/vault/items/old" and method == "GET":
                return copy.deepcopy(current)
            if method == "PUT":
                return None
            self.fail(f"unexpected Connect request: {method} {path}")

        desired = item_configuration(
            fields={"auth-secret", "oidc-client-secret"},
            generate={"auth-secret"},
            login=True,
            pushed={"oidc-client-secret"},
            urls={"https://app.excloo.com"},
        )
        output = reconcile({"Application": desired}, connect)
        writes = [call for call in calls if call[0] != "GET"]
        [(method, path, updated)] = writes
        self.assertEqual((method, path), ("PUT", "/vaults/vault/items/old"))
        self.assertEqual(updated["category"], "SERVER")
        self.assertEqual(updated["urls"][0]["href"], "https://app.excloo.com")
        fields = {field["label"]: field for field in updated["fields"]}
        self.assertEqual(fields["oidc-client-secret"]["value"], "pushed")
        self.assertEqual(fields["manual-token"]["value"], "keep")
        self.assertTrue(fields["auth-secret"]["generate"])
        self.assertIn("expected LOGIN, found SERVER", output)

    def test_archival_only_removes_unreferenced_exclusively_managed_items(self):
        items = {
            "stale": {"title": "Stale", "tags": ["Kubelab"]},
            "shared": {"title": "Shared", "tags": ["Kubelab", "Personal"]},
            "homelab": {"title": "Homelab", "tags": ["Homelab"]},
        }
        archived = []

        def connect(path, *, method="GET", body=None):
            if path == "/vaults":
                return [{"id": "vault"}]
            if path == "/vaults/vault/items":
                return [dict(item, id=item_id) for item_id, item in items.items()]
            item_id = path.rsplit("/", 1)[-1]
            if method == "DELETE":
                archived.append(item_id)
                return None
            return copy.deepcopy(items[item_id])

        reconcile({}, connect)
        self.assertEqual(archived, ["stale"])

    def test_duplicate_titles_do_not_block_unique_items(self):
        summaries = [
            {"id": "first", "title": "Application"},
            {"id": "second", "title": "Application"},
            {"id": "third", "title": "Stale"},
            {"id": "fourth", "title": "Stale"},
        ]
        desired = {
            "Application": item_configuration(login=True),
            "Healthy": item_configuration(),
        }
        connect = FakeConnect(summaries)
        with self.assertRaisesRegex(
            RuntimeError, "duplicate 1Password item title: Application"
        ):
            reconcile(desired, connect)
        [(method, created)] = connect.writes
        self.assertEqual((method, created["title"]), ("POST", "Healthy"))

    def test_missing_items_are_created_with_empty_placeholders(self):
        desired = {"Application": item_configuration(fields={"external-token"})}
        connect = FakeConnect()
        reconcile(desired, connect, ready=False)
        [(method, created)] = connect.writes
        self.assertEqual(method, "POST")
        self.assertEqual(created["title"], "Application")
        self.assertEqual(created["tags"], ["Kubelab"])
        self.assertEqual(
            [(field["label"], field["value"]) for field in created["fields"]],
            [("external-token", "")],
        )

    def test_main_leaves_externally_owned_existing_item_unchanged(self):
        existing = {
            "category": "LOGIN",
            "fields": [
                {"id": "password", "label": "password", "value": "preserve-me"},
            ],
            "id": "existing-id",
            "sections": [],
            "tags": ["Homelab"],
            "title": "Pocket ID",
        }
        calls = []

        def connect(path, *, body=None, method="GET"):
            calls.append((method, path, body))
            if path == "/vaults":
                return [{"id": "vault"}]
            if path == "/vaults/vault/items":
                return [{"id": "existing-id", "title": existing["title"]}]
            if path == "/vaults/vault/items/existing-id" and method == "GET":
                return dict(existing)
            self.fail(f"unexpected Connect request: {method} {path}")

        desired = item_configuration(
            fields={"password"},
            login=True,
            urls={"https://id.excloo.com"},
        )
        reconcile({"Pocket ID": desired}, connect, ready=False)
        self.assertFalse(
            any(method in {"DELETE", "POST", "PUT"} for method, _, _ in calls)
        )

        # Items Kubelab publishes into are still tidied.
        existing["category"] = "SERVER"
        existing["fields"] = [
            {"id": "x", "label": "oidc-client-id", "type": "CONCEALED", "value": "id"}
        ]
        with self.assertRaisesRegex(AssertionError, "PUT"):
            reconcile(
                {
                    "Pocket ID": item_configuration(
                        fields={"oidc-client-id"}, pushed={"oidc-client-id"}
                    )
                },
                connect,
                ready=False,
            )

    def test_items_edited_during_reconciliation_are_skipped(self):
        current = {
            "category": "SERVER",
            "fields": [],
            "id": "item-id",
            "tags": ["Kubelab"],
            "title": "Application",
            "version": 1,
        }
        writes = []

        def connect(path, *, body=None, method="GET"):
            if path == "/vaults":
                return [{"id": "vault"}]
            if path == "/vaults/vault/items":
                return [{"id": "item-id", "title": "Application"}]
            if method == "PUT":
                writes.append(body)
                return body
            # A person saves the item between the reconciler's read and write.
            item = copy.deepcopy(current)
            current["version"] += 1
            return item

        desired = {"Application": item_configuration(generate={"api-key"})}
        output = reconcile(desired, connect, ready=False)
        self.assertEqual(writes, [])
        self.assertIn("Application changed during reconciliation; skipped", output)

    def test_owner_email_fields_default_to_the_owner_email(self):
        resource = {
            "metadata": {
                "annotations": {
                    "onepassword.excloo.dev/defaults": '{"token":""}',
                    "onepassword.excloo.dev/owner-email-fields": "email,username",
                },
                "namespace": "app",
            }
        }
        with patch.dict(RECONCILER.os.environ, {"OWNER_EMAIL": "owner@example.net"}):
            configuration = RECONCILER.item_configuration(resource)
        self.assertEqual(
            configuration["defaults"],
            {
                "email": "owner@example.net",
                "token": "",
                "username": "owner@example.net",
            },
        )
        with (
            patch.dict(RECONCILER.os.environ, clear=True),
            self.assertRaisesRegex(KeyError, "OWNER_EMAIL"),
        ):
            RECONCILER.item_configuration(resource)

    def test_discovery_uses_secret_owner_and_explicit_route_item(self):
        resources = [
            {
                "kind": "ExternalSecret",
                "metadata": {
                    "annotations": {
                        "onepassword.excloo.dev/generate-fields": "api-key,password",
                    },
                    "name": "comfy-control",
                    "namespace": "comfy-control",
                },
                "spec": {
                    "data": [
                        {
                            "remoteRef": {
                                "key": "Comfy Control",
                                "property": "password",
                            }
                        },
                        {
                            "remoteRef": {
                                "key": "CLIProxyAPI",
                                "property": "api-key",
                            }
                        },
                    ],
                    "secretStoreRef": {"name": "onepassword"},
                },
            }
        ]
        routes = [
            {
                "metadata": {
                    "annotations": {
                        "gethomepage.dev/enabled": "true",
                        "gethomepage.dev/href": "https://comfy.excloo.com",
                        "gethomepage.dev/name": "Renamed Dashboard Card",
                        "onepassword.excloo.dev/item": "Comfy Control",
                    },
                    "name": "comfy-control",
                    "namespace": "comfy-control",
                },
                "spec": {"hostnames": ["comfy.excloo.com"]},
            }
        ]
        desired = discover(routes=routes, secrets=resources)
        self.assertEqual(desired["Comfy Control"]["urls"], {"https://comfy.excloo.com"})
        self.assertTrue(desired["Comfy Control"]["login"])
        self.assertFalse(desired["CLIProxyAPI"]["login"])

    def test_secret_settings_apply_to_its_only_item(self):
        secret = {
            "kind": "ExternalSecret",
            "metadata": {
                "annotations": {
                    "onepassword.excloo.dev/generate-fields": "cookie-secret"
                },
                "name": "app",
                "namespace": "app",
            },
            "spec": {
                "data": [{"remoteRef": {"key": "App", "property": "cookie-secret"}}],
                "secretStoreRef": {"name": "onepassword"},
            },
        }
        self.assertEqual(
            discover(secrets=[secret])["App"]["generate"], {"cookie-secret"}
        )
        secret["spec"]["data"].append(
            {"remoteRef": {"key": "Shared", "property": "token"}}
        )
        with self.assertRaisesRegex(RuntimeError, "app/app match no single item"):
            discover(secrets=[secret])

    def test_discovery_seeds_only_annotated_routes_and_ignores_dashboard_settings(self):
        route = {
            "metadata": {
                "annotations": {
                    "gethomepage.dev/enabled": "false",
                    "gethomepage.dev/name": "Papra (SYD)",
                    "gethomepage.dev/href": "https://unrelated.example.net",
                    "onepassword.excloo.dev/item": "Papra",
                },
                "name": "renamed-route",
                "namespace": "papra",
            },
            "spec": {"hostnames": ["papra.example.net"]},
        }
        # Routes without an item annotation seed nothing.
        unmanaged = {
            "metadata": {"name": "beszel-agent", "namespace": "beszel-agent"},
            "spec": {"hostnames": ["beszel-agent.example.net"]},
        }
        desired = discover(routes=[route, unmanaged])
        self.assertEqual(set(desired), {"Papra"})
        self.assertTrue(desired["Papra"]["login"])
        self.assertEqual(desired["Papra"]["urls"], {"https://papra.example.net"})

    def test_composite_credentials_survive_without_their_push_secret(self):
        current = {
            "category": "SERVER",
            "fields": [
                {
                    "id": "oidc-client-secret",
                    "label": "oidc-client-secret",
                    "type": "CONCEALED",
                    "value": "existing",
                }
            ],
            "id": "item",
            "sections": [],
            "tags": [],
            "title": "App",
            "urls": [],
        }
        desired = discover(
            composites={
                "pocketidclients": [
                    {"spec": {"item": "App"}},
                    {"spec": {"client": {"isPublic": True}}},
                ],
            }
        )
        self.assertEqual(set(desired), {"App"})
        result = RECONCILER.normalise_item(
            current, "App", desired["App"], "vault", allow_removal=True
        )
        self.assertEqual(
            {field["label"]: field["value"] for field in result["fields"]},
            {"oidc-client-secret": "existing"},
        )

    def test_explicit_route_item_requires_a_url(self):
        route = {
            "metadata": {
                "annotations": {"onepassword.excloo.dev/item": "Application"},
                "name": "application",
                "namespace": "application",
            }
        }
        with self.assertRaisesRegex(RuntimeError, "has no URL"):
            discover(routes=[route])

    def test_main_skips_archival_until_applications_are_current(self):
        calls = []

        def connect(path, *, body=None, method="GET"):
            calls.append((method, path, body))
            if path == "/vaults":
                return [{"id": "vault"}]
            if path == "/vaults/vault/items":
                return [{"id": "stale", "title": "Stale"}]
            if path == "/vaults/vault/items/stale":
                return {"id": "stale", "tags": ["Kubelab"], "title": "Stale"}
            self.fail(f"unexpected Connect request: {method} {path}")

        reconcile({}, connect, ready=False)
        self.assertFalse(any(method == "DELETE" for method, _, _ in calls))

    def test_normalisation_preserves_existing_item_and_credentials(self):
        current = {
            "category": "SERVER",
            "id": "existing-id",
            "tags": ["Kubelab", "Personal"],
            "urls": [{"href": "https://old.example.com", "primary": True}],
            "fields": [
                {"id": "password", "label": "password", "value": "edited"},
                {"id": "token", "label": "token", "value": "preserved"},
            ],
            "sections": [],
        }
        desired = item_configuration(
            constants={"database-username": "application"},
            defaults={"username": "admin"},
            fields={
                "api-key",
                "database-password",
                "database-username",
                "password",
                "token",
                "username",
            },
            generate={"api-key", "database-password", "password", "token"},
            login=True,
            urls={"https://application.excloo.com"},
        )
        result = RECONCILER.normalise_item(current, "Application", desired, "vault")
        fields = {field["label"]: field for field in result["fields"]}
        self.assertEqual(result["category"], "LOGIN")
        self.assertEqual(result["id"], "existing-id")
        self.assertEqual(result["tags"], ["Kubelab", "Personal"])
        self.assertEqual(
            result["urls"],
            [
                {"href": "https://application.excloo.com"},
                {"href": "https://old.example.com", "primary": True},
            ],
        )
        self.assertEqual(fields["password"]["value"], "edited")
        self.assertEqual(fields["token"]["value"], "preserved")
        self.assertEqual(fields["username"]["value"], "admin")
        self.assertEqual(fields["database-username"]["value"], "application")
        self.assertTrue(fields["api-key"]["generate"])
        self.assertEqual(
            [field["label"] for field in result["fields"]],
            [
                "username",
                "password",
                "api-key",
                "token",
                "database-password",
                "database-username",
            ],
        )
        repeated = RECONCILER.normalise_item(
            copy.deepcopy(result),
            "Application",
            desired,
            "vault",
        )
        self.assertEqual(RECONCILER.comparable(result), RECONCILER.comparable(repeated))


if __name__ == "__main__":
    unittest.main()
