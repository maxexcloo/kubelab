mock_provider "cloudflare" {
  override_data {
    target = data.cloudflare_zones.main
    values = { result = [{
      id                    = "0123456789abcdef0123456789abcdef"
      name                  = "example.com"
      account               = null
      activated_on          = null
      cname_suffix          = null
      created_on            = null
      development_mode      = null
      meta                  = null
      modified_on           = null
      name_servers          = null
      original_dnshost      = null
      original_name_servers = null
      original_registrar    = null
      owner                 = null
      paused                = null
      permissions           = null
      plan                  = null
      status                = null
      tenant                = null
      tenant_unit           = null
      type                  = null
      vanity_name_servers   = null
      verification_key      = null
    }] }
  }
  override_data {
    target = data.cloudflare_rulesets.main
    values = { rulesets = [] }
  }
}

mock_provider "kubernetes" {
  override_data {
    target = data.kubernetes_resources.rules
    values = { objects = [{ data = { rule = <<-EOT
      action: block
      description: Block
      expression: (http.host eq "app.$${public_domain}")
      ref: app
      EOT
    } }] }
  }
}

variables {
  api_token     = "token"
  cluster_name  = "test"
  public_domain = "example.com"
}

run "rules_expand_the_domain" {
  command = plan
  assert {
    condition     = cloudflare_ruleset.main.zone_id == "0123456789abcdef0123456789abcdef" && cloudflare_ruleset.main.rules[0].expression == "(http.host eq \"app.example.com\")" && cloudflare_ruleset.main.rules[0].enabled
    error_message = "The rule must match the declared one."
  }
}

run "empty_discovery_changes_nothing" {
  command = plan
  override_data {
    target = data.kubernetes_resources.rules
    values = { objects = [] }
  }
  expect_failures = [data.kubernetes_resources.rules]
}
