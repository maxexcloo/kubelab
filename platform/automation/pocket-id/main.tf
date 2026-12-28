data "kubernetes_resources" "clients" {
  api_version    = "v1"
  kind           = "ConfigMap"
  label_selector = "automation.excloo.dev/stack=pocket-id"

  lifecycle {
    postcondition {
      condition     = length(self.objects) >= var.minimum_objects
      error_message = "Discovery found fewer ConfigMaps than minimum_objects, so nothing was changed."
    }
  }
}

data "pocketid_clients" "all" {}
data "pocketid_groups" "all" {}

locals {
  attributes = {
    accessTokenDurationMinutes          = 60
    icon                                = ""
    isGroupRestricted                   = true
    isPublic                            = false
    logoutCallbackURLs                  = []
    notes                               = ""
    pkceEnabled                         = false
    refreshTokenDurationMinutes         = 43200
    requiresPushedAuthorizationRequests = false
    requiresReauthentication            = false
    skipConsent                         = false
  }
  required = ["callbackURLs", "id", "launchURL", "name"]

  # Flux leaves ConfigMaps unexpanded, and an unknown variable fails the plan.
  declarations = {
    for object in data.kubernetes_resources.clients.objects : object.data.group => {
      client = yamldecode(templatestring(object.data.client, {
        cluster_name  = var.cluster_name
        public_domain = var.public_domain
      }))
      item = try(object.data.item, null)
    }
  }
  clients = { for group, declaration in local.declarations : group => merge(local.attributes, declaration.client) }

  # A name is a dashboard icon, or a selfh.st icon with sh-; a URL is used as is.
  # The mdi- and si- glyphs give no logo, and a -light icon supplies the dark-theme logo.
  logos = {
    for group, client in local.clients : group => startswith(client.icon, "sh-") ? format(
      "https://cdn.jsdelivr.net/gh/selfhst/icons/png/%s.png", trimprefix(client.icon, "sh-")
      ) : startswith(client.icon, "http") ? client.icon : format(
      "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/%s.png", client.icon
    ) if !can(regex("^$|^(mdi|si)-", client.icon))
  }

  shared_groups = {
    administrators = "Administrators"
    all_apps       = "All Apps"
  }

  existing_clients = toset(data.pocketid_clients.all.clients[*].id)
  existing_groups  = { for group in data.pocketid_groups.all.groups : group.name => group.id }

  # An adopted credential can't be read back; 1Password keeps the value it already has.
  known_secrets = toset([
    for group, client in local.clients : group if !client.isPublic && (
      contains(local.existing_clients, client.id) ? nonsensitive(pocketid_client.main[group].client_secret != null) : true
    )
  ])
}

import {
  for_each = { for group, client in local.clients : group => client.id if contains(local.existing_clients, client.id) }
  id       = each.value
  to       = pocketid_client.main[each.key]
}

import {
  for_each = { for group in keys(local.clients) : group => local.existing_groups[group] if contains(keys(local.existing_groups), group) }
  id       = each.value
  to       = pocketid_group.main[each.key]
}

import {
  for_each = { for group in keys(local.shared_groups) : group => local.existing_groups[group] if contains(keys(local.existing_groups), group) }
  id       = each.value
  to       = pocketid_group.shared[each.key]
}

resource "pocketid_group" "shared" {
  for_each = local.shared_groups

  friendly_name = each.value
  name          = each.key

  lifecycle {
    destroy         = false
    prevent_destroy = true
  }
}

resource "pocketid_group" "main" {
  for_each = local.clients

  friendly_name = each.value.name
  name          = each.key

  lifecycle {
    precondition {
      condition     = !contains(keys(local.shared_groups), each.key)
      error_message = "A client can't take the name of a shared group."
    }
  }
}

resource "pocketid_client" "main" {
  for_each = local.clients

  access_token_duration_minutes          = each.value.accessTokenDurationMinutes
  allowed_user_groups                    = each.value.isGroupRestricted ? [pocketid_group.shared["all_apps"].id, pocketid_group.main[each.key].id] : null
  callback_urls                          = each.value.callbackURLs
  client_id                              = each.value.id
  dark_logo_url                          = endswith(each.value.icon, "-light") ? lookup(local.logos, each.key, null) : null
  is_public                              = each.value.isPublic
  launch_url                             = each.value.launchURL
  logo_url                               = try(replace(local.logos[each.key], "/-light\\.png$/", ".png"), null)
  logout_callback_urls                   = length(each.value.logoutCallbackURLs) > 0 ? each.value.logoutCallbackURLs : null
  name                                   = each.value.name
  notes                                  = each.value.notes
  pkce_enabled                           = each.value.pkceEnabled
  refresh_token_duration_minutes         = each.value.refreshTokenDurationMinutes
  requires_pushed_authorization_requests = each.value.requiresPushedAuthorizationRequests
  requires_reauthentication              = each.value.requiresReauthentication
  skip_consent                           = each.value.skipConsent

  lifecycle {
    precondition {
      condition     = length(setsubtract(keys(each.value), concat(keys(local.attributes), local.required))) == 0
      error_message = "The ConfigMap sets a client attribute this stack doesn't know."
    }
    precondition {
      condition     = each.value.isPublic != (local.declarations[each.key].item != null)
      error_message = "Confidential clients need an item for their secret; public clients have none."
    }
  }
}

module "publish" {
  source   = "../modules/publish"
  for_each = { for group, client in local.clients : group => client if !client.isPublic }

  item = local.declarations[each.key].item
  name = "pocket-id-client-${each.key}"
  values = merge(
    { oidc-client-id = pocketid_client.main[each.key].id },
    contains(local.known_secrets, each.key) ? { oidc-client-secret = pocketid_client.main[each.key].client_secret } : {},
  )
}
