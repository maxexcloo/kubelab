import copy
import json
import os
import secrets
import ssl
import time
import urllib.error
import urllib.request
from collections import Counter

ANNOTATION_PREFIX = "onepassword.excloo.dev/"
# Credentials whose PushSecret is absent while OpenTofu can't read an adopted one back.
COMPOSITE_CREDENTIALS = {
    "pocketidclients": "oidc-client-secret",
}
KUBERNETES_HOST = "https://kubernetes.default.svc"
KUBERNETES_SERVICE_ACCOUNT = "/var/run/secrets/kubernetes.io/serviceaccount"
SECRET_WORDS = {"key", "password", "secret", "token"}
# Sections by the first word of a field's label; anything else is Application.
SECTIONS = {
    "database": "Database",
    "oauth2": "Authentication",
    "oidc": "Authentication",
    "provider": "Providers",
    "virtual": "Virtual Keys",
}
MANAGED_SECTIONS = {"Application", *SECTIONS.values()}
SIGN_IN_FIELDS = {"password", "username"}
# Temporary: items titled before these prefixes are renamed in place rather than
# recreated with new secrets. Remove once every cluster vault uses them.
TITLE_PREFIXES = ("App: ", "Platform: ")


def request(url, *, token, body=None, context=None, method="GET"):
    data = None if body is None else json.dumps(body).encode()
    headers = {"Authorization": f"Bearer {token}"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    api_request = urllib.request.Request(
        url,
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(
            api_request, context=context, timeout=30
        ) as response:
            content = response.read()
            return None if not content else json.loads(content)
    except urllib.error.HTTPError as error:
        # Connect error bodies can echo submitted credentials.
        error.close()
        raise RuntimeError(f"{method} {url} returned {error.code}") from error
    except urllib.error.URLError as error:
        raise RuntimeError(f"{method} {url} failed: {error.reason}") from error


def kubernetes_request(path):
    with open(
        f"{KUBERNETES_SERVICE_ACCOUNT}/token",
        encoding="utf-8",
    ) as token_file:
        token = token_file.read()
    context = ssl.create_default_context(cafile=f"{KUBERNETES_SERVICE_ACCOUNT}/ca.crt")
    return request(
        f"{KUBERNETES_HOST}{path}",
        token=token,
        context=context,
    )


def kubernetes_list(path):
    return kubernetes_request(path).get("items", [])


def connect(path, *, body=None, method="GET"):
    host = os.environ["OP_CONNECT_HOST"].rstrip("/")
    token = os.environ["OP_CONNECT_TOKEN"]
    return request(
        f"{host}/v1{path}",
        token=token,
        body=body,
        method=method,
    )


def annotations(resource):
    return resource.get("metadata", {}).get("annotations", {})


def field_list(values, name):
    return set(filter(None, values.get(f"{ANNOTATION_PREFIX}{name}", "").split(",")))


def item_configuration(resource):
    values = annotations(resource)
    defaults = json.loads(values.get(f"{ANNOTATION_PREFIX}defaults", "{}"))
    owner_email_fields = field_list(values, "owner-email-fields")
    if owner_email_fields:
        owner_email = os.environ["OWNER_EMAIL"]
        defaults.update(dict.fromkeys(owner_email_fields, owner_email))
    return {
        "concealed": field_list(values, "concealed-fields"),
        "constants": json.loads(values.get(f"{ANNOTATION_PREFIX}constants", "{}")),
        "defaults": defaults,
        "formats": json.loads(values.get(f"{ANNOTATION_PREFIX}field-formats", "{}")),
        "generate": field_list(values, "generate-fields"),
    }


def new_item():
    return {
        "concealed": set(),
        "constants": {},
        "defaults": {},
        "fields": set(),
        "formats": {},
        "generate": set(),
        "login": False,
        "pushed": set(),
        "urls": set(),
    }


def flux_resource_ready(resource):
    status = resource.get("status", {})
    return (
        any(
            condition.get("type") == "Ready" and condition.get("status") == "True"
            for condition in status.get("conditions", [])
        )
        and not resource.get("spec", {}).get("suspend", False)
        and status.get("observedGeneration")
        == resource.get("metadata", {}).get("generation")
    )


def kustomization_ready(resource):
    source_reference = resource.get("spec", {}).get("sourceRef", {})
    source_plural = {
        "GitRepository": "gitrepositories",
        "OCIRepository": "ocirepositories",
    }.get(source_reference.get("kind"))
    if source_plural is None:
        return False
    source_namespace = source_reference.get(
        "namespace", resource.get("metadata", {}).get("namespace")
    )
    source = kubernetes_request(
        f"/apis/source.toolkit.fluxcd.io/v1/namespaces/{source_namespace}/"
        f"{source_plural}/{source_reference.get('name')}"
    )
    source_revision = source.get("status", {}).get("artifact", {}).get("revision")
    return (
        flux_resource_ready(resource)
        and not source.get("spec", {}).get("suspend", False)
        and bool(source_revision)
        and resource.get("status", {}).get("lastAppliedRevision") == source_revision
    )


def flux_ready():
    # Credential consumers come from several Kustomizations.
    kustomizations = kubernetes_list(
        "/apis/kustomize.toolkit.fluxcd.io/v1/namespaces/flux-system/kustomizations"
    )
    if not kustomizations or not all(map(kustomization_ready, kustomizations)):
        return False
    # Charts render ExternalSecrets, so an upgrade in progress can hide references.
    releases = kubernetes_list("/apis/helm.toolkit.fluxcd.io/v2/helmreleases")
    return all(map(flux_resource_ready, releases))


def is_dry_run():
    return os.environ.get("DRY_RUN", "false") == "true"


def discover_items():
    desired = {}
    routes = kubernetes_list("/apis/gateway.networking.k8s.io/v1/httproutes")
    namespace_items = {}
    for route in routes:
        reference = annotations(route).get(f"{ANNOTATION_PREFIX}item")
        if reference:
            namespace_items.setdefault(route["metadata"]["namespace"], set()).add(
                reference
            )
    resources = kubernetes_list(
        "/apis/external-secrets.io/v1/externalsecrets"
    ) + kubernetes_list("/apis/external-secrets.io/v1alpha1/pushsecrets")
    for resource in resources:
        namespace = resource["metadata"]["namespace"]
        values = annotations(resource)
        spec = resource.get("spec", {})
        pushed = resource["kind"] == "PushSecret"
        stores = spec.get("secretStoreRefs") or [spec.get("secretStoreRef", {})]
        if not any(store.get("name") == "onepassword" for store in stores):
            continue
        if pushed:
            remotes = [data["match"]["remoteRef"] for data in spec.get("data", [])]
            references = [
                (remote["remoteKey"], remote.get("property")) for remote in remotes
            ]
        else:
            remotes = [data["remoteRef"] for data in spec.get("data", [])]
            references = [(remote["key"], remote.get("property")) for remote in remotes]
        titles = {title for title, _ in references}
        owning_items = titles & namespace_items.get(namespace, set())
        owner_title = values.get(f"{ANNOTATION_PREFIX}item")
        if owner_title and owner_title not in titles:
            raise RuntimeError(
                "1Password secret owner must be one of its item references"
            )
        if not owner_title:
            candidates = owning_items or titles
            if len(candidates) == 1:
                owner_title = next(iter(candidates))
        if not owner_title and any(key.startswith(ANNOTATION_PREFIX) for key in values):
            raise RuntimeError(
                f"1Password settings on {namespace}/{resource['metadata']['name']} "
                "match no single item"
            )
        for title, field in references:
            item = desired.setdefault(title, new_item())
            if field:
                item["fields"].add(field)
                if pushed:
                    item["pushed"].add(field)
        if owner_title:
            for key, value in item_configuration(resource).items():
                desired[owner_title][key].update(value)
    for plural, field in COMPOSITE_CREDENTIALS.items():
        for resource in kubernetes_list(
            f"/apis/automation.excloo.dev/v1alpha1/{plural}"
        ):
            # Public clients have no item because they have no secret.
            title = resource["spec"].get("item")
            if title:
                item = desired.setdefault(title, new_item())
                item["fields"].add(field)
                item["pushed"].add(field)
    # Split public and private routes of one app share their item's URLs.
    app_hostnames = {}
    for route in routes:
        app = route["metadata"].get("labels", {}).get("app.kubernetes.io/name")
        app_hostnames.setdefault((route["metadata"]["namespace"], app), set()).update(
            route.get("spec", {}).get("hostnames", [])
        )
    # References are item titles in the cluster vault.
    for route in routes:
        namespace = route["metadata"]["namespace"]
        title = annotations(route).get(f"{ANNOTATION_PREFIX}item")
        if not title:
            continue
        hostnames = set(route.get("spec", {}).get("hostnames", []))
        app = route["metadata"].get("labels", {}).get("app.kubernetes.io/name")
        if app:
            hostnames |= app_hostnames[(namespace, app)]
        urls = {f"https://{hostname}" for hostname in hostnames}
        if not urls:
            raise RuntimeError(
                f"1Password route {namespace}/{route['metadata']['name']} has no URL"
            )
        item = desired.setdefault(title, new_item())
        item["login"] = True
        item["urls"].update(urls)
    return desired


def field_label(field):
    return field.get("label") or field.get("id")


# Any key, password, secret or token word conceals a field unless it names an
# identifier; concealed-fields covers secrets with neutral names, such as URLs.
def field_type(label, concealed):
    words = label.split("-")
    secret = words[-1] != "id" and not SECRET_WORDS.isdisjoint(words)
    if secret or label in concealed or label == "certificate-base64":
        return "CONCEALED"
    return "STRING"


def generated_value(field_format=None):
    if field_format == "bifrost":
        # Bifrost accepts virtual keys only with its own prefix.
        return {"value": "sk-bf-" + secrets.token_hex(24)}
    character_sets = ["DIGITS", "LETTERS"]
    if field_format != "alphanumeric":
        character_sets.append("SYMBOLS")
    return {
        "generate": True,
        "recipe": {"characterSets": character_sets, "length": 48},
    }


def reconcile_urls(item, desired, *, allow_removal):
    existing = item.setdefault("urls", [])
    if not desired:
        if allow_removal:
            item["urls"] = []
        return
    urls = {url["href"]: copy.deepcopy(url) for url in existing if url.get("href")}
    reconciled = [urls.get(href, {"href": href}) for href in sorted(desired)]
    if not allow_removal:
        reconciled.extend(url for href, url in urls.items() if href not in desired)
    primary = next((url for url in reconciled if url.get("primary")), reconciled[0])
    for url in reconciled:
        if url is primary:
            url["primary"] = True
        else:
            url.pop("primary", None)
    item["urls"] = reconciled


def section_name(label):
    return SECTIONS.get(label.split("-")[0], "Application")


def ensure_section(item, label):
    name = section_name(label)
    sections = item["sections"] = item.get("sections") or []
    section = next((entry for entry in sections if entry.get("label") == name), None)
    if section is None:
        section = {"id": name.lower().replace(" ", "-"), "label": name}
        sections.append(section)
    return section


def place_fields(item):
    for field in item["fields"]:
        label = field_label(field)
        if (
            field.get("section")
            or field.get("purpose")
            or field.get("id") == "notesPlain"
            or label in {"password", "username"}
        ):
            continue
        field["section"] = dict(ensure_section(item, label))


def prune_sections(item, pushed):
    """Drop empty managed sections, except those awaiting a PushSecret's field."""
    present = {field_label(field) for field in item["fields"]}
    used = {(field.get("section") or {}).get("id") for field in item["fields"]}
    pending = {section_name(label) for label in pushed - present - SIGN_IN_FIELDS}
    item["sections"] = [
        section
        for section in item.get("sections") or []
        if section.get("id") in used
        or section.get("label") not in MANAGED_SECTIONS - pending
    ]


def section_order(section):
    label = section.get("label") or section.get("id") or ""
    managed = label in MANAGED_SECTIONS
    return (not managed, label.casefold(), section.get("id") or "")


def sort_item(item):
    sections = item.get("sections") or []
    sections.sort(key=section_order)
    positions = {section.get("id"): index for index, section in enumerate(sections)}
    sign_in = ["username", "password"]

    def field_order(field):
        label = field_label(field) or ""
        section = field.get("section")
        return (
            field.get("id") == "notesPlain",
            sign_in.index(label) if label in sign_in else len(sign_in),
            positions.get(section.get("id"), len(positions)) if section else -1,
            label.casefold(),
            field.get("id") or "",
        )

    item["fields"].sort(key=field_order)


def required_labels(desired):
    return (
        desired["fields"]
        | desired["generate"]
        | set(desired["constants"])
        | set(desired["defaults"])
    )


def blank_sign_in(field, required):
    """Whether a field is a sign-in placeholder that nothing references."""
    label = field_label(field)
    return (
        label in SIGN_IN_FIELDS
        and label not in required
        and not field.get("value")
        and not field.get("generate")
    )


def normalise_item(current, title, desired, vault_id, *, allow_removal=False):
    required_fields = required_labels(desired)
    if set(desired["formats"].values()) - {"alphanumeric", "bifrost"}:
        raise RuntimeError(f"1Password item {title} has unsupported field formats")
    current["category"] = "LOGIN" if desired["login"] else "SERVER"
    current.setdefault("tags", ["Kubelab"])
    current.setdefault("vault", {"id": vault_id})
    reconcile_urls(current, desired["urls"], allow_removal=allow_removal)
    fields = current.setdefault("fields", [])
    if allow_removal:
        # Unreferenced credentials go once every consumer is current; sign-in
        # details, notes and specialised fields, such as one-time passwords, remain.
        fields[:] = [
            field
            for field in fields
            if field_label(field) in required_fields
            or field.get("purpose")
            or field.get("id") == "notesPlain"
            or field_label(field).casefold() in {"password", "username"}
            or field.get("type", "STRING") not in {"CONCEALED", "STRING"}
        ]
    # Retain only real or referenced sign-in credentials.
    fields[:] = [field for field in fields if not blank_sign_in(field, required_fields)]
    by_label = {field_label(field): field for field in fields}
    for label in sorted(required_fields):
        field = by_label.get(label)
        if field is None and label in desired["pushed"]:
            # An empty placeholder would reach consumers before the PushSecret's value.
            continue
        if label in desired["constants"]:
            replacement = {"value": desired["constants"][label]}
        elif field and (field.get("value") or field.get("generate")):
            continue
        elif label in desired["defaults"]:
            replacement = {"value": desired["defaults"][label]}
        elif label in desired["generate"]:
            replacement = generated_value(desired["formats"].get(label))
        elif field is not None:
            # Connect omits empty values, so an existing placeholder stays as stored.
            continue
        else:
            # Referenced external credentials get a placeholder, never a random value.
            replacement = {"value": ""}
        if field is None:
            field = {"id": label, "label": label, "type": "STRING"}
            fields.append(field)
        # Preserve IDs, sections and presentation of existing fields.
        field.update(replacement)
    for field in fields:
        label = field_label(field)
        # Specialised field types, such as one-time passwords, keep their type.
        if field.get("id") != "notesPlain" and field.get("type", "STRING") in {
            "CONCEALED",
            "STRING",
        }:
            field["type"] = field_type(label, desired["concealed"])
        if label in {"username", "password"}:
            if desired["login"]:
                field["purpose"] = label.upper()
            else:
                field.pop("purpose", None)
    place_fields(current)
    if allow_removal:
        prune_sections(current, desired["pushed"])
    sort_item(current)
    return current


def match_titles(declared_titles, stored_titles):
    """Pair titles that differ only by gaining or losing their prefix.

    Returns stored titles by the declared title that replaces them, and titles
    whose match is unclear, which must be neither filled nor removed.
    """
    renames = {}
    unclear = set()
    for title in declared_titles | stored_titles:
        prefix = next(filter(title.startswith, TITLE_PREFIXES), "")
        bare = title.removeprefix(prefix)
        variants = {bare, *(prefix + bare for prefix in TITLE_PREFIXES)}
        declared = variants & declared_titles
        stored = variants & stored_titles
        # The same subject under both prefixes is two separate items.
        if not declared or bare not in declared | stored or declared | stored == {bare}:
            continue
        if len(declared) == len(stored) == 1:
            renames[next(iter(declared))] = next(iter(stored))
        else:
            unclear |= declared | stored
    return renames, unclear


def create_item(vault_id, item):
    path = f"/vaults/{vault_id}/items"

    def matching_ids():
        return {
            summary["id"]
            for summary in connect(path)
            if summary["title"] == item["title"]
        }

    if matching_ids():
        return False
    created = connect(path, body=item, method="POST")["id"]
    # Connect lists new items after a delay, in which a PushSecret can create the
    # same title. Duplicates break every reference, so keep the PushSecret's item.
    for _ in range(10):
        ids = matching_ids()
        if created in ids:
            break
        time.sleep(1)
    if ids - {created}:
        connect(f"{path}/{created}", method="DELETE")
        return False
    return True


def comparable(item, required=frozenset()):
    ignored = {"createdAt", "lastEditedBy", "updatedAt", "version"}
    result = {key: value for key, value in item.items() if key not in ignored}
    fields = result.get("fields") or []
    if item.get("category") == "LOGIN":
        # Connect restores blank sign-in fields that a login's write omits, so their
        # presence alone must not cause a rewrite on every run.
        fields = [field for field in fields if not blank_sign_in(field, required)]
    # Connect always returns notes ahead of sectioned fields, whatever was written.
    result["fields"] = sorted(fields, key=lambda field: field.get("id") == "notesPlain")
    # Connect lists sections alphabetically; the order of their fields shows the real one.
    result["sections"] = sorted(result.get("sections") or [], key=section_order)
    result["urls"] = result.get("urls") or []
    return result


def main():
    dry_run = is_dry_run()
    vaults = connect("/vaults")
    if len(vaults) != 1:
        raise RuntimeError(
            f"Connect token must expose exactly one vault; found {len(vaults)}"
        )
    vault_id = vaults[0]["id"]
    desired = discover_items()
    summaries = connect(f"/vaults/{vault_id}/items")
    ids = {summary["title"]: summary["id"] for summary in summaries}
    duplicate_titles = {
        title
        for title, count in Counter(item["title"] for item in summaries).items()
        if count > 1
    }
    renames, unclear = match_titles(set(desired), set(ids))
    try:
        archive_ready = flux_ready()
    except RuntimeError as error:
        archive_ready = False
        print(f"skipped removals because Flux readiness could not be read: {error}")
    else:
        if not archive_ready:
            print("skipped removals because Flux resources are not fully reconciled")
    changed = 0
    failed = [
        f"duplicate 1Password item title: {title}" for title in sorted(duplicate_titles)
    ]
    failed += [f"unclear 1Password item title: {title}" for title in sorted(unclear)]
    prefix = "would be " if dry_run else ""
    for title, configuration in sorted(desired.items()):
        if (
            title in duplicate_titles | unclear
            or renames.get(title) in duplicate_titles
        ):
            continue
        if title in renames:
            previous = renames[title]
            if not archive_ready:
                print(f"{previous} waits for Flux before its rename to {title}")
                continue
            path = f"/vaults/{vault_id}/items/{ids[previous]}"
            current = connect(path)
            if "Homelab" in current.get("tags", []):
                failed.append(f"{previous} needs its rename to {title} in Homelab")
                continue
            if not dry_run:
                connect(path, body={**current, "title": title}, method="PUT")
            changed += 1
            print(f"{previous} {prefix}renamed to {title}")
            continue
        if title not in ids:
            # PushSecrets create SERVER items, so provide the right category and
            # sections first and leave them only their own fields to add.
            wanted = normalise_item({"title": title}, title, configuration, vault_id)
            for label in configuration["pushed"] - SIGN_IN_FIELDS:
                ensure_section(wanted, label)
            sort_item(wanted)
            if not dry_run and not create_item(vault_id, wanted):
                print(f"{title} was created elsewhere; left for the next run")
                continue
            changed += 1
            print(f"{title} {prefix}created")
            continue
        current = connect(f"/vaults/{vault_id}/items/{ids[title]}")
        # Homelab owns its items' fields, except on items Kubelab publishes into.
        if "Homelab" in current.get("tags", []) and not configuration["pushed"]:
            continue
        expected_category = "LOGIN" if configuration["login"] else "SERVER"
        category = current.get("category")
        category_matches = category == expected_category
        if not category_matches:
            message = f"{title} has the wrong category: expected {expected_category}, found {category}"
            if (
                category != "SERVER"
                or expected_category != "LOGIN"
                or not configuration["pushed"]
            ):
                failed.append(message)
                continue
            # ESO can create a SERVER item first. Keep its category while
            # providing the fields and URLs its app needs.
            print(message)
            configuration = {**configuration, "login": False}
        wanted = normalise_item(
            copy.deepcopy(current),
            title,
            configuration,
            vault_id,
            allow_removal=archive_ready and category_matches,
        )
        required = required_labels(configuration)
        if comparable(current, required) == comparable(wanted, required):
            continue
        if not dry_run:
            # Connect replaces the whole item; leave concurrent edits for the next run.
            latest = connect(f"/vaults/{vault_id}/items/{ids[title]}")
            if latest.get("version") != current.get("version"):
                print(f"{title} changed during reconciliation; skipped")
                continue
            connect(
                f"/vaults/{vault_id}/items/{ids[title]}",
                body=wanted,
                method="PUT",
            )
        changed += 1
        print(f"{title} {prefix}updated")
    if archive_ready:
        for title, item_id in sorted(ids.items(), key=lambda entry: entry[0].lower()):
            if title in {*desired, *duplicate_titles, *unclear, *renames.values()}:
                continue
            current = connect(f"/vaults/{vault_id}/items/{item_id}")
            if current.get("tags") != ["Kubelab"]:
                continue
            if not dry_run:
                connect(f"/vaults/{vault_id}/items/{item_id}", method="DELETE")
            changed += 1
            print(f"{title} {prefix}archived")
    print(f"reconciled {len(desired)} items; changed {changed}")
    if failed:
        raise RuntimeError("; ".join(failed))


if __name__ == "__main__":
    main()
