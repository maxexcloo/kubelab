mock_provider "kubernetes" {
  override_data {
    target = data.kubernetes_resources.clients
    values = { objects = [{ data = { group = "app", item = "App", client = <<-EOT
      callbackURLs: ["https://app.example.com/callback"]
      id: app
      launchURL: https://app.example.com
      name: App
      EOT
    } }] }
  }
}

# An imported client reports no secret.
mock_provider "pocketid" {
  override_data {
    target = data.pocketid_clients.all
    values = { clients = [] }
  }
  override_data {
    target = data.pocketid_groups.all
    values = { groups = [] }
  }
  override_resource {
    target = pocketid_client.main
    values = { client_secret = null, id = "app" }
  }
}

variables {
  api_token     = "token"
  cluster_name  = "test"
  public_domain = "example.com"
}

run "create" {}

run "adopted_secret_stays_in_1password" {
  override_data {
    target = data.pocketid_clients.all
    values = { clients = [{
      id                                     = "app"
      access_token_duration_minutes          = null
      allowed_user_groups                    = null
      backchannel_logout_url                 = null
      callback_urls                          = null
      claim_mapping_policy_id                = null
      client_type                            = null
      device_code_enabled                    = null
      disabled                               = null
      federated_identities                   = null
      has_dark_logo                          = null
      has_logo                               = null
      is_public                              = null
      launch_url                             = null
      logout_callback_urls                   = null
      name                                   = null
      notes                                  = null
      pkce_enabled                           = null
      refresh_token_duration_minutes         = null
      requires_pushed_authorization_requests = null
      requires_reauthentication              = null
      skip_consent                           = null
      token_signing_alg                      = null
    }] }
  }
  assert {
    condition     = jsonencode(output.published) == jsonencode({ app = { App = ["oidc-client-id"] } })
    error_message = "An unreadable secret must not be published over the stored one."
  }
}
