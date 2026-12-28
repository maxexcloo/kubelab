data "cloudflare_zero_trust_access_identity_providers" "existing" {
  account_id = local.account_id
}

data "cloudflare_zero_trust_access_policies" "existing" {
  account_id = local.account_id
}

import {
  for_each = toset([
    for application in data.cloudflare_zero_trust_access_applications.existing.result : application.id
    if application.type == "app_launcher"
  ])
  id = "accounts/${local.account_id}/${each.key}"
  to = cloudflare_zero_trust_access_application.app_launcher
}

import {
  for_each = toset([
    for provider in data.cloudflare_zero_trust_access_identity_providers.existing.result : provider.id
    if provider.name == var.identity_provider_name && provider.type == "oidc"
  ])
  id = "accounts/${local.account_id}/${each.key}"
  to = cloudflare_zero_trust_access_identity_provider.pocket_id
}

import {
  for_each = toset([
    for policy in data.cloudflare_zero_trust_access_policies.existing.result : policy.id
    if policy.name == var.identity_provider_name
  ])
  id = "${local.account_id}/${each.key}"
  to = cloudflare_zero_trust_access_policy.pocket_id
}

resource "cloudflare_zero_trust_access_identity_provider" "pocket_id" {
  account_id = local.account_id
  name       = var.identity_provider_name
  type       = "oidc"

  config = {
    auth_url         = "${var.oidc_issuer_url}/authorize"
    certs_url        = "${var.oidc_issuer_url}/.well-known/jwks.json"
    client_id        = var.oidc_client_id
    client_secret    = var.oidc_client_secret
    email_claim_name = "email"
    pkce_enabled     = true
    scopes           = ["openid", "profile", "email"]
    token_url        = "${var.oidc_issuer_url}/api/oidc/token"
  }

  lifecycle {
    prevent_destroy = true

    precondition {
      condition     = nonsensitive(length(var.oidc_client_id) > 0 && length(var.oidc_client_secret) > 0)
      error_message = "The pocket-id stack has not yet published its credentials to the Cloudflare Access item."
    }
  }
}

resource "cloudflare_zero_trust_access_policy" "pocket_id" {
  account_id = local.account_id
  decision   = "allow"
  name       = var.identity_provider_name

  # Each Pocket ID client's user group decides who can sign in.
  include = [
    {
      login_method = {
        id = cloudflare_zero_trust_access_identity_provider.pocket_id.id
      }
    },
  ]

  lifecycle {
    prevent_destroy = true
  }
}

resource "cloudflare_zero_trust_access_application" "app_launcher" {
  account_id                = local.account_id
  allowed_idps              = [cloudflare_zero_trust_access_identity_provider.pocket_id.id]
  auto_redirect_to_identity = true
  type                      = "app_launcher"

  # Cloudflare stores an empty design that the provider otherwise keeps removing.
  landing_page_design = {
    title = "Welcome!"
  }

  policies = [
    {
      id         = cloudflare_zero_trust_access_policy.pocket_id.id
      precedence = 1
    },
  ]

  lifecycle {
    prevent_destroy = true
  }
}
