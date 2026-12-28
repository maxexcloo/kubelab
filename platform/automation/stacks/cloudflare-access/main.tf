data "cloudflare_zero_trust_access_applications" "existing" {
  account_id = local.account_id
}

locals {
  inventory  = jsondecode(var.inventory)
  account_id = local.inventory.account_id

  catalogue = yamldecode(templatefile("${path.module}/applications.yaml", { public_domain = var.public_domain }))

  applications = {
    for name in var.applications : name => merge({
      paths            = []
      session_duration = "24h"
    }, local.catalogue[name])
  }

  login_policy_ids = [cloudflare_zero_trust_access_policy.pocket_id.id, local.inventory.access_policies.gatus]

  uris = {
    for name, application in local.applications : name => length(application.paths) == 0 ? [application.hostname] : [
      for path in application.paths : "${application.hostname}/${path}"
    ]
  }
}

import {
  for_each = merge([
    for name, wanted in local.applications : {
      for application in data.cloudflare_zero_trust_access_applications.existing.result : name => application.id
      if application.name == wanted.name
    }
  ]...)
  id = "accounts/${local.account_id}/${each.value}"
  to = cloudflare_zero_trust_access_application.main[each.key]
}

resource "cloudflare_zero_trust_access_application" "main" {
  for_each = local.applications

  account_id                = local.account_id
  app_launcher_visible      = length(each.value.paths) == 0
  auto_redirect_to_identity = true
  destinations              = [for uri in local.uris[each.key] : { type = "public", uri = uri }]
  domain                    = local.uris[each.key][0]
  name                      = each.value.name
  policies = [
    for index, id in length(each.value.paths) == 0 ? local.login_policy_ids : [local.inventory.access_policies.bypass] :
    { id = id, precedence = index + 1 }
  ]
  session_duration = each.value.session_duration
  type             = "self_hosted"

  lifecycle {
    precondition {
      condition     = length(setsubtract(keys(each.value), ["hostname", "name", "paths", "session_duration"])) == 0
      error_message = "applications.yaml has an unknown attribute for ${each.key}."
    }

    precondition {
      condition     = !anytrue([for path in each.value.paths : startswith(path, "/")])
      error_message = "The paths of ${each.key} must not start with a slash."
    }
  }
}
