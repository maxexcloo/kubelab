data "kubernetes_resources" "protected" {
  api_version    = "gateway.networking.k8s.io/v1"
  kind           = "HTTPRoute"
  label_selector = "automation.excloo.dev/cloudflare-access=true"

  lifecycle {
    postcondition {
      condition     = length(self.objects) >= var.minimum_objects
      error_message = "Discovery found fewer routes than minimum_objects, so nothing was changed."
    }
  }
}

locals {
  inventory = jsondecode(var.inventory)

  # Without paths, the hostname requires the Excloo ID login, and the Gatus service token
  # also passes. With paths, those paths bypass Access for clients that cannot log in.
  applications = {
    for application in flatten([
      for route in data.kubernetes_resources.protected.objects : [
        for application in yamldecode(route.metadata.annotations["automation.excloo.dev/cloudflare-access"]) : {
          hostname         = one(route.spec.hostnames)
          login            = !can(application.paths)
          name             = application.name
          paths            = try(application.paths, [])
          session_duration = try(application.sessionDuration, "24h")
          unknown          = setsubtract(keys(application), ["name", "paths", "sessionDuration"])
        }
      ]
    ]) : application.name => application
  }
  policies = {
    for name, application in local.applications : name => [
      for policy in application.login ? ["excloo_id", "gatus"] : ["bypass"] : local.inventory.access_policies[policy]
    ]
  }
  uris = {
    for name, application in local.applications : name => (
      application.login ? [application.hostname] : [for path in application.paths : "${application.hostname}/${path}"]
    )
  }

  existing_applications = {
    for application in data.cloudflare_zero_trust_access_applications.existing.result : application.name => application.id...
    if try(contains(keys(local.applications), application.name), false)
  }
}

data "cloudflare_zero_trust_access_applications" "existing" {
  account_id = local.inventory.account_id
}

import {
  for_each = local.existing_applications
  id       = format("accounts/%s/%s", local.inventory.account_id, one(each.value))
  to       = cloudflare_zero_trust_access_application.main[each.key]
}

resource "cloudflare_zero_trust_access_application" "main" {
  for_each = local.applications

  account_id                = local.inventory.account_id
  app_launcher_visible      = each.value.login
  auto_redirect_to_identity = true
  destinations              = [for uri in local.uris[each.key] : { type = "public", uri = uri }]
  domain                    = local.uris[each.key][0]
  name                      = each.key
  policies                  = [for index, id in local.policies[each.key] : { id = id, precedence = index + 1 }]
  session_duration          = each.value.session_duration
  type                      = "self_hosted"

  lifecycle {
    precondition {
      condition     = length(each.value.unknown) == 0
      error_message = "The route annotation sets an attribute this stack doesn't know."
    }
    # An empty list must not read as a hostname that needs no login.
    precondition {
      condition     = each.value.login || (length(each.value.paths) > 0 && alltrue([for path in each.value.paths : can(regex("^[^/]", path))]))
      error_message = "A bypass needs at least one path, without a leading slash."
    }
  }
}
