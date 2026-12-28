mock_provider "controld" {}

mock_provider "http" {
  override_data {
    target = data.http.rules
    values = { status_code = 200, response_body = "{\"body\":{\"rules\":[]}}" }
  }
  override_data {
    target = data.http.ipv4
    values = { status_code = 200, response_body = "{\"Status\":0,\"Answer\":[{\"type\":5,\"data\":\"alias\"},{\"type\":1,\"data\":\"100.64.0.1\"}]}" }
  }
  override_data {
    target = data.http.ipv6
    values = { status_code = 200, response_body = "{\"Status\":0,\"Answer\":[{\"type\":28,\"data\":\"fd00::1\"}]}" }
  }
}

mock_provider "kubernetes" {
  override_data {
    target = data.kubernetes_resources.private
    values = { objects = [
      { metadata = { name = "both" }, spec = { hostnames = ["both.example.com", "both.test.excloo.dev"] } },
      { metadata = { name = "private", annotations = { "automation.excloo.dev/private-dns-target" = "external.example" } }, spec = { hostnames = ["private.example.com"] } },
    ] }
  }
  override_data {
    target = data.kubernetes_resources.public
    values = { objects = [{ spec = { hostnames = ["both.example.com"] } }] }
  }
}

variables {
  api_token         = "token"
  cluster_name      = "test"
  control_d_profile = "profile"
}

run "routes_become_records" {
  assert {
    condition     = jsonencode(output.targets) == jsonencode({ "both.example.com" = "private.test.excloo.dev", "private.example.com" = "external.example" })
    error_message = "Only hostnames outside the cluster's domain need rules, and the annotation sets the target."
  }
  assert {
    condition     = controld_custom_rule.main["both.example.com"].via == "100.64.0.1" && controld_custom_rule.main["both.example.com"].via_v6 == "fd00::1"
    error_message = "The rule needs both of the target's addresses."
  }
  assert {
    condition     = output.cloudflare_records == ["private.example.com"]
    error_message = "A hostname with a public route must not get a private Cloudflare record."
  }
}

run "missing_ipv6_is_suppressed" {
  command = plan
  override_data {
    target = data.http.ipv6
    values = { status_code = 200, response_body = "{\"Status\":0,\"Answer\":[{\"type\":5,\"data\":\"alias\"}]}" }
  }
  assert {
    condition     = controld_custom_rule.main["both.example.com"].via_v6 == "::"
    error_message = "A target without IPv6 must suppress it."
  }
}

run "ambiguous_target_fails" {
  command = plan
  override_data {
    target = data.http.ipv4
    values = { status_code = 200, response_body = "{\"Status\":0,\"Answer\":[{\"type\":1,\"data\":\"100.64.0.1\"},{\"type\":1,\"data\":\"100.64.0.3\"}]}" }
  }
  expect_failures = [controld_custom_rule.main]
}

run "empty_discovery_changes_nothing" {
  command = plan
  override_data {
    target = data.kubernetes_resources.private
    values = { objects = [] }
  }
  expect_failures = [data.kubernetes_resources.private]
}

run "missing_public_routes_change_nothing" {
  command = plan
  override_data {
    target = data.kubernetes_resources.public
    values = { objects = [] }
  }
  expect_failures = [data.kubernetes_resources.public]
}
