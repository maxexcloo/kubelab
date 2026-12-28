data "pocketid_clients" "all" {}

data "pocketid_groups" "all" {}

locals {
  catalogue = yamldecode(templatefile("${path.module}/clients.yaml", {
    cluster_name  = var.cluster_name
    public_domain = var.public_domain
  }))

  clients = {
    for name in var.clients : name => merge({
      access_token_duration_minutes          = 60
      client_id                              = name
      icon                                   = ""
      is_group_restricted                    = true
      is_public                              = false
      logout_callback_urls                   = null
      notes                                  = ""
      pkce_enabled                           = false
      refresh_token_duration_minutes         = 43200
      requires_pushed_authorization_requests = false
      requires_reauthentication              = false
      skip_consent                           = false
    }, local.catalogue[name])
  }

  client_attributes = [
    "access_token_duration_minutes", "callback_urls", "client_id", "icon", "is_group_restricted", "is_public",
    "launch_url", "logout_callback_urls", "name", "notes", "pkce_enabled", "refresh_token_duration_minutes",
    "requires_pushed_authorization_requests", "requires_reauthentication", "skip_consent",
  ]

  # A name is a dashboard icon, or a selfh.st icon with sh-; a URL is used as is.
  # The mdi- and si- glyphs give no logo, and a -light icon supplies the dark-theme logo.
  logos = {
    for name, client in local.clients : name => (
      startswith(client.icon, "sh-") ? format(
        "https://cdn.jsdelivr.net/gh/selfhst/icons/png/%s.png", trimprefix(client.icon, "sh-")
        ) : startswith(client.icon, "http") ? client.icon : format(
        "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/%s.png", client.icon
      )
    ) if !can(regex("^$|^(mdi|si)-", client.icon))
  }

  shared_groups = {
    administrators = "Administrators"
    all_apps       = "All Apps"
  }
}

import {
  for_each = {
    for client in data.pocketid_clients.all.clients : one([
      for name, wanted in local.clients : name if wanted.client_id == client.id
    ]) => client.id if contains([for wanted in local.clients : wanted.client_id], client.id)
  }
  id = each.value
  to = pocketid_client.main[each.key]
}

import {
  for_each = {
    for group in data.pocketid_groups.all.groups : group.name => group.id if contains(keys(local.clients), group.name)
  }
  id = each.value
  to = pocketid_group.client[each.key]
}

import {
  for_each = {
    for group in data.pocketid_groups.all.groups : group.name => group.id if contains(keys(local.shared_groups), group.name)
  }
  id = each.value
  to = pocketid_group.shared[each.key]
}

resource "pocketid_group" "client" {
  for_each = local.clients

  friendly_name = each.value.name
  name          = each.key
}

resource "pocketid_group" "shared" {
  for_each = local.shared_groups

  friendly_name = each.value
  name          = each.key

  lifecycle {
    prevent_destroy = true
  }
}

resource "pocketid_client" "main" {
  for_each = local.clients

  access_token_duration_minutes = each.value.access_token_duration_minutes
  allowed_user_groups = each.value.is_group_restricted ? [
    pocketid_group.shared["all_apps"].id,
    pocketid_group.client[each.key].id,
  ] : null
  callback_urls                          = each.value.callback_urls
  client_id                              = each.value.client_id
  dark_logo_url                          = endswith(each.value.icon, "-light") ? lookup(local.logos, each.key, null) : null
  is_public                              = each.value.is_public
  launch_url                             = each.value.launch_url
  logo_url                               = try(replace(local.logos[each.key], "/-light\\.png$/", ".png"), null)
  logout_callback_urls                   = each.value.logout_callback_urls
  name                                   = each.value.name
  notes                                  = each.value.notes
  pkce_enabled                           = each.value.pkce_enabled
  refresh_token_duration_minutes         = each.value.refresh_token_duration_minutes
  requires_pushed_authorization_requests = each.value.requires_pushed_authorization_requests
  requires_reauthentication              = each.value.requires_reauthentication
  skip_consent                           = each.value.skip_consent

  lifecycle {
    precondition {
      condition     = length(setsubtract(keys(each.value), local.client_attributes)) == 0
      error_message = "clients.yaml has an unknown attribute for ${each.key}."
    }
  }
}
