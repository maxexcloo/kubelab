data "cloudflare_zones" "main" {
  name = var.public_domain
}

data "cloudflare_rulesets" "main" {
  zone_id = local.zone_id
}

data "cloudflare_ruleset" "existing" {
  for_each = local.ruleset_ids

  id      = each.key
  zone_id = local.zone_id
}

locals {
  catalogue = yamldecode(templatefile("${path.module}/rules.yaml", { public_domain = var.public_domain }))
  own_rules = { for ref in var.rules : ref => merge(local.catalogue[ref], { ref = ref }) }

  # The zone has one ruleset for this phase, so keep other rules, and every rule's place, in it.
  existing_rules = flatten([for ruleset in data.cloudflare_ruleset.existing : coalesce(ruleset.rules, [])])
  rules = concat(
    [
      for rule in local.existing_rules : contains(keys(local.own_rules), rule.ref) ? jsonencode(local.own_rules[rule.ref]) : jsonencode({
        for key, value in rule : key => value if value != null && !contains(["categories", "id"], key)
      })
    ],
    [for ref, rule in local.own_rules : jsonencode(rule) if !contains(local.existing_rules[*].ref, ref)],
  )
  ruleset_ids = toset([
    for ruleset in data.cloudflare_rulesets.main.rulesets : ruleset.id
    if ruleset.kind == "zone" && ruleset.phase == "http_request_firewall_custom"
  ])
  zone_id = one([for zone in data.cloudflare_zones.main.result : zone.id if zone.name == var.public_domain])
}

import {
  for_each = local.ruleset_ids
  id       = "zones/${local.zone_id}/${each.key}"
  to       = cloudflare_ruleset.main
}

resource "cloudflare_ruleset" "main" {
  description = "Kubelab app WAF rules"
  kind        = "zone"
  name        = "default"
  phase       = "http_request_firewall_custom"
  rules       = [for rule in local.rules : jsondecode(rule)]
  zone_id     = local.zone_id

  lifecycle {
    prevent_destroy = true
  }
}
