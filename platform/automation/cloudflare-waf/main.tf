data "kubernetes_resources" "rules" {
  api_version    = "v1"
  kind           = "ConfigMap"
  label_selector = "automation.excloo.dev/stack=cloudflare-waf"

  lifecycle {
    postcondition {
      condition     = length(self.objects) >= var.minimum_objects
      error_message = "Discovery found fewer ConfigMaps than minimum_objects, so nothing was changed."
    }
  }
}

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
  # Flux leaves ConfigMaps unexpanded, and an unknown variable fails the plan.
  declared_rules = {
    for rule in [
      for object in data.kubernetes_resources.rules.objects : yamldecode(templatestring(object.data.rule, {
        cluster_name  = var.cluster_name
        public_domain = var.public_domain
      }))
      ] : rule.ref => {
      action      = rule.action
      description = rule.description
      enabled     = try(rule.enabled, true)
      expression  = rule.expression
      ref         = rule.ref
    }
  }

  # The zone has one ruleset for this phase, so keep other rules, and every rule's place, in it.
  existing_rules = flatten([for ruleset in data.cloudflare_ruleset.existing : coalesce(ruleset.rules, [])])
  rules = concat(
    [
      for rule in local.existing_rules : contains(keys(local.declared_rules), rule.ref) ? jsonencode(local.declared_rules[rule.ref]) : jsonencode({
        for key, value in rule : key => value if value != null && !contains(["categories", "id"], key)
      })
    ],
    [for ref, rule in local.declared_rules : jsonencode(rule) if !contains(local.existing_rules[*].ref, ref)],
  )

  ruleset_ids = toset([
    for ruleset in data.cloudflare_rulesets.main.rulesets : ruleset.id
    if ruleset.kind == "zone" && ruleset.phase == "http_request_firewall_custom"
  ])
  zone_id = one([for zone in data.cloudflare_zones.main.result : zone.id if zone.name == var.public_domain])
}

import {
  for_each = local.ruleset_ids
  id       = format("zones/%s/%s", local.zone_id, each.key)
  to       = cloudflare_ruleset.main
}

# A rule outlives its declaration: remove it from the zone by hand.
resource "cloudflare_ruleset" "main" {
  description = "Kubelab app WAF rules"
  kind        = "zone"
  name        = "default"
  phase       = "http_request_firewall_custom"
  rules       = [for rule in local.rules : jsondecode(rule)]
  zone_id     = local.zone_id

  lifecycle {
    destroy         = false
    prevent_destroy = true
  }
}
