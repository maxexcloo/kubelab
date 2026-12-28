mock_provider "controld" {}

mock_provider "http" {
  override_data {
    target = data.http.rules
    values = { status_code = 200, response_body = "{\"body\":{\"rules\":[]}}" }
  }

  override_data {
    target = data.http.ipv4
    values = { status_code = 200, response_body = "{\"Status\":0,\"Answer\":[{\"type\":5,\"data\":\"target.example\"},{\"type\":1,\"data\":\"100.64.0.1\"}]}" }
  }

  override_data {
    target = data.http.ipv6
    values = { status_code = 200, response_body = "{\"Status\":0,\"Answer\":[{\"type\":28,\"data\":\"fd00::1\"}]}" }
  }
}

variables {
  api_token     = "token"
  identity_host = "id.example.com"
  profile_id    = "profile"
  public_domain = "example.com"
  targets       = { external = "external.example", internal = "internal.example" }
}

run "cluster" {
  command = plan

  assert {
    condition     = alltrue([for rule in controld_custom_rule.main : rule.via == "100.64.0.1" && rule.via_v6 == "fd00::1"])
    error_message = "Records need both of the target's addresses."
  }

  assert {
    condition     = alltrue([for name, record in local.records : record.target == (contains(var.external_records, name) ? "external" : "internal")])
    error_message = "Only external records may use the external target."
  }
}

run "no_ipv6" {
  command = plan

  # A target without IPv6 answers with only its CNAME.
  override_data {
    target = data.http.ipv6
    values = { status_code = 200, response_body = "{\"Status\":0,\"Answer\":[{\"type\":5,\"data\":\"target.example\"}]}" }
  }

  assert {
    condition     = alltrue([for rule in controld_custom_rule.main : rule.via_v6 == "::"])
    error_message = "A target without IPv6 must suppress it."
  }
}

run "ipv4_only" {
  command = plan

  variables {
    external_records  = []
    ipv4_only_records = ["today"]
    records           = ["today"]
  }

  assert {
    condition     = controld_custom_rule.main["today"].via_v6 == "::"
    error_message = "An IPv4-only record must suppress IPv6."
  }
}

run "ambiguous" {
  command = plan

  variables {
    external_records = []
    records          = ["today"]
  }

  override_data {
    target = data.http.ipv4
    values = { status_code = 200, response_body = "{\"Status\":0,\"Answer\":[{\"type\":1,\"data\":\"100.64.0.1\"},{\"type\":1,\"data\":\"100.64.0.3\"}]}" }
  }

  expect_failures = [controld_custom_rule.main["today"]]
}
