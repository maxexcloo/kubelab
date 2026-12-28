mock_provider "cloudflare" {
  override_data {
    target = data.cloudflare_zones.main
    values = {
      result = [{
        id   = "0123456789abcdef0123456789abcdef"
        name = "example.com"

        # Mocked objects need every attribute.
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
      }]
    }
  }

  override_data {
    target = data.cloudflare_rulesets.main
    values = { rulesets = [] }
  }
}

variables {
  api_token     = "token"
  public_domain = "example.com"
}

run "cluster" {
  command = plan

  assert {
    condition     = cloudflare_ruleset.main.zone_id == "0123456789abcdef0123456789abcdef" && toset(cloudflare_ruleset.main.rules[*].ref) == toset(var.rules)
    error_message = "A zone without rules gets exactly the cluster's."
  }

  assert {
    condition     = strcontains(cloudflare_ruleset.main.rules[0].expression, "\"home-assistant.example.com\"")
    error_message = "The rule must cover the zone's own hostname."
  }
}
