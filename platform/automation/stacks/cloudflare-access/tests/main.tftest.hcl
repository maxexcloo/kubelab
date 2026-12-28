mock_provider "cloudflare" {
  override_data {
    target = data.cloudflare_zero_trust_access_applications.existing
    values = { result = [] }
  }

  override_data {
    target = data.cloudflare_zero_trust_access_identity_providers.existing
    values = { result = [] }
  }

  override_data {
    target = data.cloudflare_zero_trust_access_policies.existing
    values = { result = [] }
  }
}

variables {
  api_token          = "token"
  inventory          = "{\"account_id\":\"account\",\"access_policies\":{\"bypass\":\"bypass\",\"gatus\":\"gatus\"}}"
  oidc_client_id     = "cloudflare-access-excloo_id"
  oidc_client_secret = "secret"
  oidc_issuer_url    = "https://id.example.com"
  public_domain      = "example.com"
}

# prevent_destroy also stops tests from cleaning up, so every run only plans.
run "cluster" {
  command = plan

  # The login policy's own ID is unknown until it exists.
  assert {
    condition = alltrue([
      for name, application in cloudflare_zero_trust_access_application.main :
      length(local.applications[name].paths) == 0
      ? length(application.policies) == 2 && application.policies[1].id == "gatus"
      : length(application.policies) == 1 && application.policies[0].id == "bypass"
    ])
    error_message = "Hostnames need the login and Gatus policies; paths need only the bypass policy."
  }

  assert {
    condition     = cloudflare_zero_trust_access_identity_provider.pocket_id.config.auth_url == "https://id.example.com/authorize"
    error_message = "The provider must point at the issuer's authorize URL."
  }

  assert {
    condition     = cloudflare_zero_trust_access_application.app_launcher.landing_page_design.title == "Welcome!"
    error_message = "The app launcher must keep its landing page design."
  }
}

run "paths" {
  command = plan

  variables {
    applications = ["romm", "romm-clients"]
  }

  assert {
    condition     = cloudflare_zero_trust_access_application.main["romm-clients"].destinations[*].uri == tolist(["games.example.com/api", "games.example.com/assets"])
    error_message = "Each path needs its own destination."
  }

  assert {
    condition     = cloudflare_zero_trust_access_application.main["romm"].destinations[*].uri == tolist(["games.example.com"])
    error_message = "Without paths, the application covers the hostname."
  }
}

run "missing_secret" {
  command = plan

  variables {
    oidc_client_secret = ""
  }

  expect_failures = [cloudflare_zero_trust_access_identity_provider.pocket_id]
}
