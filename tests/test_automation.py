"""Exercise API comparisons with responses, independently of live services."""

import copy
import json
import re
import subprocess
import unittest

from support import CLUSTERS, ROOT, read_resources, repository_resources


def composition_resource(path, name, *, base=True):
    result = subprocess.run(
        [
            "yq",
            "-o=json",
            'select(.kind == "Composition") | .spec.pipeline[0].input.resources[] '
            f'| select(.name == "{name}")' + (" | .base" if base else ""),
            ROOT / path,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def evaluate(expression, data):
    result = subprocess.run(
        ["jq", "-c", expression],
        input=json.dumps(data),
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


class PocketIDClientTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resource = composition_resource(
            "platform/automation/pocket-id/composition/composition.yaml",
            "client",
            base=False,
        )
        cls.parameters = cls.resource["base"]["spec"]["forProvider"]

    def test_creation_retains_the_registered_client_id_and_callbacks(self):
        client = {
            "id": "headlamp",
            "name": "Headlamp",
            "isPublic": True,
            "pkceEnabled": True,
            "callbackURLs": ["https://dashboard.example/oidc-callback"],
        }
        mapping = next(
            m for m in self.parameters["mappings"] if m["action"] == "CREATE"
        )
        self.assertEqual(
            evaluate(mapping["body"], {"payload": {"body": client}}), client
        )

    def test_homepage_icons_become_logo_urls(self):
        mappings = [
            m
            for m in self.parameters["mappings"]
            if m["action"] in {"CREATE", "UPDATE"}
        ]
        selfhst = "https://cdn.jsdelivr.net/gh/selfhst/icons/png/"
        dashboard = "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/"
        for icon, logos in [
            ("sh-immich", {"logoUrl": selfhst + "immich.png"}),
            (
                "sh-karakeep-light",
                {
                    "logoUrl": selfhst + "karakeep.png",
                    "darkLogoUrl": selfhst + "karakeep-light.png",
                },
            ),
            ("bookorbit", {"logoUrl": dashboard + "bookorbit.png"}),
            (
                "https://example.com/logo.png",
                {"logoUrl": "https://example.com/logo.png"},
            ),
            ("mdi-image-#ffffff", {}),
        ]:
            for mapping in mappings:
                with self.subTest(icon=icon, action=mapping["action"]):
                    body = {"icon": icon, "name": "App"}
                    if mapping["action"] == "UPDATE":
                        body["id"] = "app"
                    self.assertEqual(
                        evaluate(mapping["body"], {"payload": {"body": body}}),
                        {"name": "App", **logos},
                    )

    def test_secret_is_created_until_a_create_succeeds(self):
        secret = composition_resource(
            "platform/automation/pocket-id/composition/composition.yaml",
            "client-secret",
            base=False,
        )
        mapping = next(
            m
            for m in secret["base"]["spec"]["forProvider"]["mappings"]
            if m["action"] == "OBSERVE"
        )
        payload = {"baseUrl": "https://id.example/api/admin/clients/app/secrets"}
        for response, url in [
            ({}, None),
            ({"statusCode": 404}, None),
            ({"statusCode": 201}, payload["baseUrl"]),
            ({"statusCode": 200}, payload["baseUrl"]),
        ]:
            with self.subTest(response=response):
                self.assertEqual(
                    evaluate(
                        mapping["url"], {"payload": payload, "response": response}
                    ),
                    url,
                )

    def test_public_client_response_detects_callback_and_pkce_drift(self):
        client = {
            "accessTokenDurationMinutes": 60,
            "callbackURLs": ["https://dashboard.example/oidc-callback"],
            "description": "Kubernetes Dashboard",
            "isGroupRestricted": True,
            "isPublic": True,
            "launchURL": "https://dashboard.example",
            "logoutCallbackURLs": [],
            "name": "Headlamp",
            "pkceEnabled": True,
            "refreshTokenDurationMinutes": 43200,
            "requiresPushedAuthorizationRequests": False,
            "requiresReauthentication": False,
            "skipConsent": False,
        }
        data = {
            "payload": {"body": client},
            "response": {"statusCode": 200, "body": dict(client, id="headlamp")},
        }
        expression = self.parameters["expectedResponseCheck"]["logic"]
        self.assertTrue(evaluate(expression, data))
        for key, value in (
            ("callbackURLs", []),
            ("pkceEnabled", False),
            ("isPublic", False),
        ):
            changed = copy.deepcopy(data)
            changed["response"]["body"][key] = value
            self.assertFalse(evaluate(expression, changed))

    def test_client_group_is_found_by_name_and_publishes_its_id(self):
        group = composition_resource(
            "platform/automation/pocket-id/composition/composition.yaml",
            "group",
            base=False,
        )
        logic = group["base"]["spec"]["forProvider"]["expectedResponseCheck"]["logic"]
        response_jq = next(
            p["transforms"][0]["string"]["fmt"]
            for p in group["patches"]
            if p.get("toFieldPath", "").endswith("responseJQ")
        ).replace("%s", "studio")
        listed = {
            "data": [{"id": "1", "name": "all_services"}, {"id": "2", "name": "studio"}]
        }
        payload = {"body": {"friendlyName": "Studio", "name": "studio"}}
        for body, exists, group_id in [
            ({"id": "2", "name": "studio"}, True, ["2"]),
            (listed, True, ["2"]),
            ({"data": listed["data"][:1]}, False, []),
            ({"error": "already exists"}, False, []),
        ]:
            with self.subTest(body=body):
                self.assertEqual(
                    evaluate(logic, {"payload": payload, "response": {"body": body}}),
                    exists,
                )
                self.assertEqual(evaluate(f"[{response_jq}]", {"body": body}), group_id)

    def test_client_group_is_removed_only_when_a_listing_omits_it(self):
        group = composition_resource(
            "platform/automation/pocket-id/composition/composition.yaml", "group"
        )
        logic = group["spec"]["forProvider"]["isRemovedCheck"]["logic"]
        payload = {"body": {"friendlyName": "Studio", "name": "studio"}}
        for response, removed in [
            ({"statusCode": 200, "body": {"data": [{"name": "all_services"}]}}, True),
            ({"statusCode": 200, "body": {"data": [{"name": "studio"}]}}, False),
            ({"statusCode": 201, "body": {"id": "2", "name": "studio"}}, False),
            ({"statusCode": 500, "body": {"error": "internal_error"}}, False),
        ]:
            with self.subTest(response=response):
                self.assertEqual(
                    evaluate(logic, {"payload": payload, "response": response}), removed
                )


class PrivateDNSTargetDiscoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        resource = next(
            resource
            for resource in read_resources(
                ROOT / "platform/automation/private-dns/target-discovery/requests.yaml"
            )
            if resource["metadata"]["name"] == "private.${cluster_name}.excloo.dev-ipv6"
        )
        cls.parameters = resource["spec"]["forProvider"]

    def test_absent_and_present_ipv6_answers_have_defined_targets(self):
        mapping = self.parameters["secretInjectionConfigs"][0]["keyMappings"][0][
            "responseJQ"
        ]
        for answers, target in [
            ([], "::"),
            ([{"type": 5, "data": "target.example"}], "::"),
            ([{"type": 28, "data": "fd00::1"}], "fd00::1"),
        ]:
            with self.subTest(answers=answers):
                body = {"Answer": answers, "Status": 0}
                response = {"response": {"body": body, "statusCode": 200}}
                self.assertTrue(
                    evaluate(
                        self.parameters["expectedResponseCheck"]["logic"], response
                    )
                )
                self.assertEqual(evaluate(mapping, {"body": body}), target)

    def test_failed_and_ambiguous_dns_responses_are_rejected(self):
        expression = self.parameters["expectedResponseCheck"]["logic"]
        for response in [
            {"body": {"Status": 0}, "statusCode": 503},
            {"body": {"Status": 3}, "statusCode": 200},
            {
                "body": {
                    "Answer": [
                        {"type": 28, "data": "fd00::1"},
                        {"type": 28, "data": "fd00::2"},
                    ],
                    "Status": 0,
                },
                "statusCode": 200,
            },
        ]:
            with self.subTest(response=response):
                self.assertFalse(evaluate(expression, {"response": response}))


class PrivateDNSComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        resource = composition_resource(
            "platform/automation/private-dns/composition/composition.yaml",
            "control-d-rule",
            base=False,
        )
        cls.format = next(
            patch["combine"]["string"]["fmt"]
            for patch in resource["patches"]
            if patch["toFieldPath"] == "spec.forProvider.expectedResponseCheck.logic"
        )
        cls.expression = cls.expression_for(
            "private.syd.excloo.dev", "100.64.0.1", "fd00::1"
        )

    @classmethod
    def expression_for(cls, target, ipv4, ipv6):
        # The provider resolves placeholders in the expression, not in payload.
        return (
            cls.format.replace("%[1]s", target)
            .replace(f"{{{{ {target}-ipv4:crossplane-system:address }}}}", ipv4)
            .replace(f"{{{{ {target}-ipv6:crossplane-system:address }}}}", ipv6)
        )

    def setUp(self):
        self.data = {
            "payload": {
                "body": {
                    "hostname": "reader.example.com",
                    "ipv6Enabled": True,
                    "ipv4": "{{ private.syd.excloo.dev-ipv4:crossplane-system:address }}",
                    "ipv6": "{{ private.syd.excloo.dev-ipv6:crossplane-system:address }}",
                },
            },
            "response": {
                "statusCode": 200,
                "body": {
                    "body": {
                        "rules": [
                            {
                                "PK": "reader.example.com",
                                "action": {
                                    "do": 2,
                                    "status": 1,
                                    "via": "100.64.0.1",
                                    "via_v6": "fd00::1",
                                },
                            },
                        ],
                    },
                },
            },
        }

    def test_matching_rule_is_in_sync(self):
        self.assertTrue(evaluate(self.expression, self.data))

    def test_external_target_matches_both_external_ip_families(self):
        expression = self.expression_for(
            "private-external.syd.excloo.dev", "100.64.0.2", "fd00::2"
        )
        action = self.data["response"]["body"]["body"]["rules"][0]["action"]
        self.assertFalse(evaluate(expression, self.data))
        action.update(via="100.64.0.2", via_v6="fd00::2")
        self.assertTrue(evaluate(expression, self.data))
        self.assertFalse(evaluate(self.expression, self.data))

    def test_changed_rule_is_out_of_sync(self):
        for key, value in {
            "do": 0,
            "status": 0,
            "via": "100.64.0.2",
            "via_v6": "fd00::2",
        }.items():
            with self.subTest(key=key):
                data = copy.deepcopy(self.data)
                data["response"]["body"]["body"]["rules"][0]["action"][key] = value
                self.assertFalse(evaluate(self.expression, data))

    def test_missing_duplicate_and_unrelated_rules_are_out_of_sync(self):
        rules = self.data["response"]["body"]["body"]["rules"]
        for replacement in [[], rules * 2, [dict(rules[0], PK="another.example.com")]]:
            with self.subTest(rules=replacement):
                data = copy.deepcopy(self.data)
                data["response"]["body"]["body"]["rules"] = replacement
                self.assertFalse(evaluate(self.expression, data))

    def test_ipv4_only_rule_requires_blocked_ipv6_target(self):
        self.data["payload"]["body"]["ipv6Enabled"] = False
        action = self.data["response"]["body"]["body"]["rules"][0]["action"]
        self.assertFalse(evaluate(self.expression, self.data))
        for incorrect in [None, "", "2606:4700::1"]:
            action["via_v6"] = incorrect
            self.assertFalse(evaluate(self.expression, self.data))
        action["via_v6"] = "::"
        self.assertTrue(evaluate(self.expression, self.data))
        action["via"] = "100.64.0.2"
        self.assertFalse(evaluate(self.expression, self.data))

    def test_missing_rule_is_created_only_after_successful_listing(self):
        resource = composition_resource(
            "platform/automation/private-dns/composition/composition.yaml",
            "control-d-rule",
        )
        expression = resource["spec"]["forProvider"]["isRemovedCheck"]["logic"]
        self.data["response"]["body"]["success"] = True
        self.assertFalse(evaluate(expression, self.data))
        self.data["response"]["body"]["body"]["rules"] = []
        self.assertTrue(evaluate(expression, self.data))
        for response in [
            {"statusCode": 403, "body": {"success": False}},
            {"statusCode": 200, "body": {"success": False, "body": {"rules": []}}},
            {"statusCode": 200, "body": {"success": True, "body": {}}},
        ]:
            self.data["response"] = response
            self.assertFalse(evaluate(expression, self.data))

    def test_create_and_update_use_matching_bodies_and_distinct_methods(self):
        resource = composition_resource(
            "platform/automation/private-dns/composition/composition.yaml",
            "control-d-rule",
        )
        mappings = {m["action"]: m for m in resource["spec"]["forProvider"]["mappings"]}
        self.assertEqual(mappings["CREATE"]["method"], "POST")
        self.assertEqual(mappings["UPDATE"]["method"], "PUT")
        for enabled in [False, True]:
            self.data["payload"]["body"]["ipv6Enabled"] = enabled
            created = evaluate(mappings["CREATE"]["body"], self.data)
            updated = evaluate(mappings["UPDATE"]["body"], self.data)
            self.assertEqual(created, updated)
            self.assertEqual(
                created["via_v6"],
                self.data["payload"]["body"]["ipv6"] if enabled else "::",
            )
            self.assertEqual(created["hostnames"], ["reader.example.com"])

    def test_api_error_is_out_of_sync(self):
        self.data["response"] = {"statusCode": 403, "body": {"error": "forbidden"}}
        self.assertFalse(evaluate(self.expression, self.data))


class PrivateDNSCompositionTests(unittest.TestCase):
    def test_each_cluster_discovers_its_own_tailscale_addresses(self):
        for cluster in CLUSTERS:
            with self.subTest(cluster=cluster):
                requests = [
                    resource["spec"]["forProvider"]["payload"]["baseUrl"]
                    for resource in repository_resources(
                        f"clusters/{cluster}/automation"
                    )
                    if resource["kind"] == "Request"
                ]
                self.assertEqual(
                    set(requests),
                    {
                        f"https://cloudflare-dns.com/dns-query?name={ingress}.{cluster}.excloo.dev&type={record_type}"
                        for ingress in ["private", "private-external"]
                        for record_type in ["A", "AAAA"]
                    },
                )


class CloudflareZoneTests(unittest.TestCase):
    def test_app_updates_preserve_the_home_assistant_mtls_rule(self):
        resource = composition_resource(
            "platform/automation/cloudflare/composition.yaml", "waf"
        )
        expression = next(
            mapping["body"]
            for mapping in resource["spec"]["forProvider"]["mappings"]
            if mapping["action"] == "UPDATE"
        )
        mtls = next(
            resource["spec"]["rule"]
            for resource in repository_resources("apps/overlays/syd")
            if resource["kind"] == "CloudflareWAFPolicy"
            and resource["metadata"]["namespace"] == "home-assistant"
        )
        other = {
            "action": "js_challenge",
            "enabled": True,
            "expression": "false",
            "ref": "other-app",
        }
        for current, wanted in ((mtls, other), (other, mtls)):
            with self.subTest(updating=wanted["ref"]):
                result = evaluate(
                    expression,
                    {
                        "payload": {"body": wanted},
                        "response": {
                            "body": {
                                "result": {
                                    "rules": [
                                        dict(current, id="existing", version="1")
                                    ],
                                }
                            }
                        },
                    },
                )
                self.assertEqual(result["rules"], [current, wanted])

    def test_creation_appends_to_a_known_ruleset_and_never_replaces_one(self):
        resource = composition_resource(
            "platform/automation/cloudflare/composition.yaml", "waf", base=False
        )
        create = next(
            mapping
            for mapping in resource["base"]["spec"]["forProvider"]["mappings"]
            if mapping["action"] == "CREATE"
        )
        # The provider leaves the response empty on a first create.
        rulesets = "https://api.cloudflare.com/client/v4/zones/zone/rulesets"
        rule = {"action": "block", "ref": "app"}
        data = {
            "payload": {
                "baseUrl": f"{rulesets}/phases/http_request_firewall_custom/entrypoint",
                "body": rule,
            },
            "response": {},
        }
        self.assertEqual(create["method"], "POST")
        self.assertEqual(evaluate(create["url"], data), rulesets)
        self.assertEqual(evaluate(create["body"], data)["rules"], [rule])
        known = {
            patch["toFieldPath"].rsplit(".", 1)[1]: patch["transforms"][0]["string"][
                "fmt"
            ]
            % "ruleset"
            for patch in resource["patches"]
            if ".mappings[0]." in patch["toFieldPath"]
        }
        self.assertEqual(evaluate(known["url"], data), f"{rulesets}/ruleset/rules")
        self.assertEqual(evaluate(known["body"], data), rule)

    def test_zone_lookup_requires_one_successful_matching_result(self):
        resource = composition_resource(
            "platform/automation/cloudflare/composition.yaml", "zone"
        )
        expression = resource["spec"]["forProvider"]["expectedResponseCheck"]["logic"]
        data = {
            "payload": {"body": {"zoneName": "example.com"}},
            "response": {
                "statusCode": 200,
                "body": {
                    "success": True,
                    "result": [{"id": "zone-id", "name": "example.com"}],
                },
            },
        }
        self.assertTrue(evaluate(expression, data))
        for response in [
            {"statusCode": 500, "body": {"success": False, "result": None}},
            {"statusCode": 200, "body": {"success": True, "result": []}},
            {
                "statusCode": 200,
                "body": {"success": True, "result": [{"name": "other.com"}]},
            },
            {
                "statusCode": 200,
                "body": {"success": True, "result": [{"name": "example.com"}] * 2},
            },
        ]:
            with self.subTest(response=response):
                self.assertFalse(evaluate(expression, dict(data, response=response)))


class B2ComparisonTests(unittest.TestCase):
    def test_bucket_lifecycle_accepts_null_api_defaults_but_detects_changes(self):
        resource = composition_resource(
            "platform/automation/b2/composition.yaml", "bucket"
        )
        expression = resource["spec"]["forProvider"]["expectedResponseCheck"]["logic"]
        rule = {"daysFromHidingToDeleting": 1, "fileNamePrefix": ""}
        bucket = {
            "bucketType": "allPrivate",
            "defaultServerSideEncryption": {
                "isClientAuthorizedToRead": True,
                "value": {"algorithm": "AES256", "mode": "SSE-B2"},
            },
            "lifecycleRules": [rule],
        }
        for listed in [False, True]:
            data = {
                "response": {
                    "statusCode": 200,
                    "body": {"buckets": [bucket]} if listed else bucket,
                }
            }
            with self.subTest(listed=listed):
                self.assertTrue(evaluate(expression, data))
                for key in [
                    "daysFromUploadingToHiding",
                    "daysFromStartingToCancelingUnfinishedLargeFiles",
                ]:
                    rule[key] = None
                    self.assertTrue(evaluate(expression, data))
                    rule[key] = 2
                    self.assertFalse(evaluate(expression, data))
                    del rule[key]

    def test_retention_hides_uploads_the_day_before_deletion(self):
        parameters = composition_resource(
            "platform/automation/b2/composition.yaml", "bucket"
        )["spec"]["forProvider"]
        mappings = {m["action"]: m["body"] for m in parameters["mappings"]}
        logic = parameters["expectedResponseCheck"]["logic"]
        for retention, hide in [(None, None), (14, 13)]:
            body = {"accountId": "account", "bucketName": "bucket"}
            data = {"payload": {"body": dict(body)}, "response": {"statusCode": 200}}
            if retention:
                data["payload"]["body"]["retentionDays"] = retention
            with self.subTest(retention=retention):
                self.assertEqual(evaluate(mappings["OBSERVE"], data), body)
                created = evaluate(mappings["CREATE"], data)
                self.assertNotIn("retentionDays", created)
                self.assertEqual(
                    created["lifecycleRules"][0]["daysFromUploadingToHiding"], hide
                )
                created["defaultServerSideEncryption"] = {
                    "isClientAuthorizedToRead": True,
                    "value": created["defaultServerSideEncryption"],
                }
                data["response"]["body"] = created
                self.assertTrue(evaluate(logic, data))
                data["payload"]["body"]["retentionDays"] = 30
                self.assertFalse(evaluate(logic, data))

    def test_bucket_updates_never_recreate_an_existing_bucket(self):
        parameters = composition_resource(
            "platform/automation/b2/composition.yaml", "bucket"
        )["spec"]["forProvider"]
        update = next(m for m in parameters["mappings"] if m["action"] == "UPDATE")
        bucket = {"bucketId": "id"}
        for response, call, identity in [
            (None, "b2_create_bucket", {"bucketName": "bucket"}),
            ({"buckets": []}, "b2_create_bucket", {"bucketName": "bucket"}),
            ({"buckets": [bucket]}, "b2_update_bucket", bucket),
            (bucket, "b2_update_bucket", bucket),
            (
                {"code": "duplicate_bucket_name", "status": 400},
                "b2_list_buckets",
                {"bucketName": "bucket"},
            ),
        ]:
            data = {
                "payload": {
                    "baseUrl": "https://api.example.com",
                    "body": {
                        "accountId": "account",
                        "bucketName": "bucket",
                        "retentionDays": 14,
                    },
                },
                "response": {"body": response},
            }
            with self.subTest(response=response):
                self.assertEqual(
                    evaluate(update["url"], data),
                    "https://api.example.com/b2api/v4/" + call,
                )
                body = evaluate(update["body"], data)
                rules = body.pop("lifecycleRules", None)
                self.assertEqual(rules is None, call == "b2_list_buckets")
                for key in ["bucketType", "defaultServerSideEncryption"]:
                    body.pop(key, None)
                self.assertEqual(body, {"accountId": "account", **identity})

    @classmethod
    def setUpClass(cls):
        cls.resource = composition_resource(
            "platform/automation/b2/composition.yaml", "application-key", base=False
        )
        comparison = next(
            patch
            for patch in cls.resource["patches"]
            if patch["toFieldPath"] == "spec.forProvider.expectedResponseCheck.logic"
        )
        cls.expression = comparison["combine"]["string"]["fmt"] % ("app", "beszel")
        cls.expression = cls.expression.replace(
            "{{ app-b2-bucket:beszel:bucket-id }}", "bucket-id"
        )

    def setUp(self):
        self.key = {
            "applicationKeyId": "key-id",
            "keyName": "kubelab-syd-beszel",
            "bucketIds": ["bucket-id"],
            "capabilities": ["readFiles", "writeFiles"],
        }
        self.data = {
            "payload": {
                "body": dict(
                    self.key, bucketIds=["{{ app-b2-bucket:beszel:bucket-id }}"]
                )
            },
            "response": {"statusCode": 200, "body": {"keys": [self.key]}},
        }

    def test_authorisation_publishes_only_the_public_api_url(self):
        resource = composition_resource(
            "platform/automation/b2/composition.yaml", "authorisation", base=False
        )
        patch = next(
            patch
            for patch in resource["patches"]
            if patch["type"] == "ToCompositeFieldPath"
        )
        expression = patch["transforms"][0]["string"]["regexp"]
        response = {
            "accountId": "account",
            "authorizationToken": "private-token",
            "apiInfo": {"storageApi": {"apiUrl": "https://api005.backblazeb2.com"}},
        }
        self.assertEqual(patch["toFieldPath"], "status.apiUrl")
        for indent in [None, 2]:
            body = json.dumps(response, indent=indent)
            match = re.search(expression["match"], body)
            self.assertEqual(
                match.group(expression["group"]), "https://api005.backblazeb2.com"
            )

    def test_existing_and_created_key_are_in_sync(self):
        self.assertTrue(evaluate(self.expression, self.data))
        self.data["response"]["body"] = self.key
        self.assertTrue(evaluate(self.expression, self.data))

    def test_duplicate_name_or_wrong_scope_is_out_of_sync(self):
        wrong_bucket = dict(self.key, bucketIds=["another-bucket"])
        wrong_permissions = dict(self.key, capabilities=["deleteBuckets"])
        for keys in [[], [self.key, wrong_bucket], [wrong_bucket], [wrong_permissions]]:
            with self.subTest(keys=keys):
                self.data["response"]["body"]["keys"] = keys
                self.assertFalse(evaluate(self.expression, self.data))

    def test_existing_name_cannot_create_another_key(self):
        mappings = self.resource["base"]["spec"]["forProvider"]["mappings"]
        expression = next(
            mapping["body"] for mapping in mappings if mapping["action"] == "UPDATE"
        )
        with self.assertRaises(subprocess.CalledProcessError):
            evaluate(expression, self.data)
        self.data["response"]["body"]["keys"] = []
        self.assertEqual(evaluate(expression, self.data), self.data["payload"]["body"])


class ResendKeyTests(unittest.TestCase):
    def setUp(self):
        self.parameters = composition_resource(
            "platform/automation/resend/composition.yaml", "api-key"
        )["spec"]["forProvider"]
        self.mappings = {m["action"]: m for m in self.parameters["mappings"]}
        self.data = {
            "payload": {
                "baseUrl": "https://api.resend.com/api-keys",
                "body": {"name": "cluster-syd-romm", "permission": "sending_access"},
            },
            "response": {
                "statusCode": 200,
                "body": {
                    "data": [
                        {"id": "other", "name": "cluster-syd-immich"},
                        {"id": "first", "name": "cluster-syd-romm"},
                        {"id": "second", "name": "cluster-syd-romm"},
                    ],
                    "has_more": False,
                },
            },
        }

    def test_key_is_missing_only_when_a_complete_successful_list_omits_it(self):
        expression = self.parameters["isRemovedCheck"]["logic"]
        self.assertFalse(evaluate(expression, self.data))
        self.data["response"]["body"]["data"] = self.data["response"]["body"]["data"][
            :1
        ]
        self.assertTrue(evaluate(expression, self.data))
        self.data["response"]["body"]["has_more"] = True
        self.assertFalse(evaluate(expression, self.data))
        for response in [
            {"statusCode": 429, "body": {"message": "rate limited"}},
            {"statusCode": 200, "body": {}},
        ]:
            self.data["response"] = response
            self.assertFalse(evaluate(expression, self.data))

    def test_keys_are_created_once_and_deleted_by_name(self):
        self.assertEqual(self.mappings["CREATE"]["method"], "POST")
        self.assertNotIn("UPDATE", self.mappings)
        self.assertEqual(
            evaluate(self.mappings["CREATE"]["body"], self.data),
            self.data["payload"]["body"],
        )
        self.assertEqual(self.mappings["REMOVE"]["method"], "DELETE")
        self.assertEqual(
            evaluate(self.mappings["REMOVE"]["url"], self.data),
            "https://api.resend.com/api-keys/first",
        )


class PrivateDNSRemovalTests(unittest.TestCase):
    def test_rule_is_deleted_by_hostname(self):
        mappings = {
            m["action"]: m
            for m in composition_resource(
                "platform/automation/private-dns/composition/composition.yaml",
                "control-d-rule",
            )["spec"]["forProvider"]["mappings"]
        }
        data = {
            "payload": {
                "baseUrl": "https://api.controld.com/profiles/profile/rules",
                "body": {"hostname": "reader.example.com"},
            }
        }
        self.assertEqual(mappings["REMOVE"]["method"], "DELETE")
        self.assertEqual(
            evaluate(mappings["REMOVE"]["url"], data),
            "https://api.controld.com/profiles/profile/rules/reader.example.com",
        )


if __name__ == "__main__":
    unittest.main()


ACCESS_ALLOW = [
    "{{ cloudflare-access:crossplane-system:excloo-id }}",
    "{{ cloudflare-access:crossplane-system:gatus }}",
]
ACCESS_BYPASS = ["{{ cloudflare-access:crossplane-system:bypass }}"]


class CloudflareAccessApplicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.resource = composition_resource(
            "platform/automation/cloudflare-access/composition.yaml",
            "application",
            base=False,
        )
        cls.mappings = {
            m["action"]: m
            for m in cls.resource["base"]["spec"]["forProvider"]["mappings"]
        }
        cls.check = next(
            patch["transforms"][1]["string"]["fmt"]
            for patch in cls.resource["patches"]
            if patch["toFieldPath"] == "spec.forProvider.expectedResponseCheck.logic"
        )

    def data(self, spec, apps):
        return {
            "payload": {
                "baseUrl": "https://api.cloudflare.com/client/v4/accounts/account/access/apps",
                "body": spec,
            },
            "response": {
                "statusCode": 200,
                "body": {"success": True, "result": apps},
            },
        }

    def application(self, spec, policies, **changes):
        uris = [f"{spec['hostname']}/{path}" for path in spec.get("paths", [])] or [
            spec["hostname"]
        ]
        app = {
            "id": "app-id",
            "name": spec["name"],
            "type": "self_hosted",
            "destinations": [{"type": "public", "uri": uri} for uri in uris],
            "app_launcher_visible": not spec.get("paths"),
            "auto_redirect_to_identity": True,
            "session_duration": spec.get("sessionDuration", "24h"),
            "policies": [
                {"id": policy, "precedence": index + 1, "decision": "allow"}
                for index, policy in enumerate(policies)
            ],
        }
        return dict(app, **changes)

    def in_sync(self, spec, apps):
        return evaluate(self.check % json.dumps(spec), self.data(spec, apps))

    def test_matching_applications_are_in_sync(self):
        login = {"name": "BookOrbit", "hostname": "books.example.com"}
        bypass = dict(login, name="BookOrbit: Clients", paths=["api/v1/opds*"])
        other = self.application(login, ACCESS_ALLOW, id="other", name="Other")
        self.assertTrue(
            self.in_sync(login, [other, self.application(login, ACCESS_ALLOW)])
        )
        self.assertTrue(self.in_sync(bypass, [self.application(bypass, ACCESS_BYPASS)]))

    def test_drift_duplicates_and_errors_are_out_of_sync(self):
        spec = {"name": "RoMM", "hostname": "games.example.com"}
        app = self.application(spec, ACCESS_ALLOW)
        for apps in [
            [],
            [app, app],
            [self.application(spec, ACCESS_ALLOW[::-1])],
            [self.application(spec, ACCESS_BYPASS)],
            [
                self.application(
                    spec, ACCESS_ALLOW, destinations=[{"uri": "other.example.com"}]
                )
            ],
            [self.application(spec, ACCESS_ALLOW, app_launcher_visible=False)],
            [self.application(spec, ACCESS_ALLOW, session_duration="720h")],
        ]:
            with self.subTest(apps=apps):
                self.assertFalse(self.in_sync(spec, apps))
        data = self.data(spec, [app])
        data["response"] = {
            "statusCode": 403,
            "body": {"success": False, "result": None},
        }
        self.assertFalse(evaluate(self.check % json.dumps(spec), data))

    def test_bodies_choose_policies_from_paths(self):
        login = {"name": "Immich", "hostname": "photos.example.com"}
        bypass = dict(login, name="Immich: Share", paths=["share", "api/v1/opds*"])
        self.assertEqual(
            self.mappings["CREATE"]["body"], self.mappings["UPDATE"]["body"]
        )
        body = evaluate(self.mappings["CREATE"]["body"], self.data(login, []))
        self.assertEqual(body["domain"], "photos.example.com")
        self.assertEqual([p["id"] for p in body["policies"]], ACCESS_ALLOW)
        self.assertTrue(body["app_launcher_visible"])
        self.assertEqual(body["session_duration"], "24h")
        lasting = dict(login, sessionDuration="720h")
        body = evaluate(self.mappings["CREATE"]["body"], self.data(lasting, []))
        self.assertEqual(body["session_duration"], "720h")
        body = evaluate(self.mappings["CREATE"]["body"], self.data(bypass, []))
        self.assertEqual(
            [d["uri"] for d in body["destinations"]],
            ["photos.example.com/share", "photos.example.com/api/v1/opds*"],
        )
        self.assertEqual([p["id"] for p in body["policies"]], ACCESS_BYPASS)
        self.assertFalse(body["app_launcher_visible"])

    def test_applications_are_found_and_removed_by_name(self):
        spec = {"name": "Reactive Resume: Public", "hostname": "resume.example.com"}
        other = self.application(spec, ACCESS_ALLOW, id="other", name="Reactive Resume")
        data = self.data(spec, [other, self.application(spec, ACCESS_BYPASS)])
        self.assertEqual(
            evaluate(self.mappings["OBSERVE"]["url"], data),
            data["payload"]["baseUrl"] + "?name=Reactive%20Resume%3A%20Public",
        )
        for action in ["REMOVE", "UPDATE"]:
            self.assertEqual(
                evaluate(self.mappings[action]["url"], data),
                data["payload"]["baseUrl"] + "/app-id",
            )
        removed = self.resource["base"]["spec"]["forProvider"]["isRemovedCheck"][
            "logic"
        ]
        self.assertFalse(evaluate(removed, data))
        data["response"]["body"]["result"] = [other]
        self.assertTrue(evaluate(removed, data))
        data["response"] = {"statusCode": 429, "body": {"success": False}}
        self.assertFalse(evaluate(removed, data))
