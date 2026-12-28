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

mock_provider "kubernetes" {
  override_data {
    target = data.kubernetes_resources.protected
    values = { objects = [{
      metadata = { annotations = { "automation.excloo.dev/cloudflare-access" = <<-EOT
        - name: App
          sessionDuration: 720h
        - name: "App: Clients"
          paths: [api/*, feed]
        EOT
      } }
      spec = { hostnames = ["app.example.com"] }
    }] }
  }
}

variables {
  api_token          = "token"
  identity_host      = "id.example.com"
  inventory          = "{\"account_id\":\"account\",\"access_policies\":{\"bypass\":\"bypass\",\"excloo_id\":\"login\",\"gatus\":\"gatus\"}}"
  oidc_client_id     = "client"
  oidc_client_secret = "secret"
}

run "applications_choose_policies_from_paths" {
  command = plan
  assert {
    condition     = cloudflare_zero_trust_access_application.main["App"].policies[*].id == tolist(["login", "gatus"]) && cloudflare_zero_trust_access_application.main["App"].session_duration == "720h"
    error_message = "A hostname needs the login and Gatus policies."
  }
  assert {
    condition     = cloudflare_zero_trust_access_application.main["App: Clients"].policies[*].id == tolist(["bypass"]) && cloudflare_zero_trust_access_application.main["App: Clients"].session_duration == "24h"
    error_message = "Paths need only the bypass policy."
  }
  assert {
    condition     = cloudflare_zero_trust_access_application.main["App: Clients"].destinations[*].uri == tolist(["app.example.com/api/*", "app.example.com/feed"])
    error_message = "Each path needs its own destination."
  }
}

run "identity_provider_points_at_pocket_id" {
  command = plan
  assert {
    condition     = cloudflare_zero_trust_access_identity_provider.pocket_id.config.auth_url == "https://id.example.com/authorize"
    error_message = "The provider must use the issuer's authorize URL."
  }
  assert {
    condition     = cloudflare_zero_trust_access_policy.pocket_id.decision == "allow" && cloudflare_zero_trust_access_policy.pocket_id.name == "Excloo ID"
    error_message = "The login policy must allow Excloo ID."
  }
  assert {
    condition     = cloudflare_zero_trust_access_application.app_launcher.type == "app_launcher" && cloudflare_zero_trust_access_application.app_launcher.landing_page_design.title == "Welcome!"
    error_message = "The app launcher must keep its landing page design."
  }
}

run "missing_secret_fails" {
  command = plan
  variables { oidc_client_secret = "" }
  expect_failures = [cloudflare_zero_trust_access_identity_provider.pocket_id]
}

run "empty_paths_fail" {
  command = plan
  override_data {
    target = data.kubernetes_resources.protected
    values = { objects = [{ metadata = { annotations = { "automation.excloo.dev/cloudflare-access" = "[{name: App, paths: []}]" } }, spec = { hostnames = ["app.example.com"] } }] }
  }
  expect_failures = [cloudflare_zero_trust_access_application.main]
}

run "empty_discovery_changes_nothing" {
  command = plan
  override_data {
    target = data.kubernetes_resources.protected
    values = { objects = [] }
  }
  expect_failures = [data.kubernetes_resources.protected]
}
