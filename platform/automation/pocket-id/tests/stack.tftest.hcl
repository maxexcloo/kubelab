mock_provider "kubernetes" {
  override_data {
    target = data.kubernetes_resources.clients
    values = { objects = [
      { data = { group = "app", item = "App", client = <<-EOT
        callbackURLs: ["https://app.$${public_domain}/callback"]
        icon: app-light
        id: app
        launchURL: https://app.$${cluster_name}.example.com
        name: App
        EOT
      } },
      { data = { group = "adopted", item = "Adopted", client = <<-EOT
        callbackURLs: ["https://adopted.example.com/callback"]
        icon: sh-adopted
        id: adopted-id
        launchURL: https://adopted.example.com
        name: Adopted
        pkceEnabled: true
        EOT
      } },
      { data = { group = "public", client = <<-EOT
        callbackURLs: ["https://public.example.com/callback"]
        icon: mdi-home
        id: public
        isPublic: true
        launchURL: https://public.example.com
        name: Public
        EOT
      } },
    ] }
  }
}

mock_provider "pocketid" {
  override_data {
    target = data.pocketid_clients.all
    values = { clients = [] }
  }
  override_data {
    target = data.pocketid_groups.all
    values = { groups = [] }
  }
}

variables {
  api_token     = "token"
  cluster_name  = "test"
  public_domain = "example.com"
}

run "clients_follow_their_declarations" {
  assert {
    condition     = pocketid_client.main["app"].callback_urls == tolist(["https://app.example.com/callback"]) && pocketid_client.main["app"].launch_url == "https://app.test.example.com"
    error_message = "Declarations must expand both variables."
  }
  assert {
    condition     = pocketid_client.main["app"].allowed_user_groups == toset([pocketid_group.shared["all_apps"].id, pocketid_group.main["app"].id])
    error_message = "A restricted client admits all_apps and its own group."
  }
  assert {
    condition     = pocketid_client.main["app"].access_token_duration_minutes == 60 && !pocketid_client.main["app"].pkce_enabled && pocketid_client.main["adopted"].pkce_enabled
    error_message = "Omitted attributes need their defaults, and declared ones must win."
  }
  assert {
    condition = jsonencode([for group in ["app", "adopted", "public"] : [pocketid_client.main[group].logo_url, pocketid_client.main[group].dark_logo_url]]) == jsonencode([
      ["https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/app.png", "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/app-light.png"],
      ["https://cdn.jsdelivr.net/gh/selfhst/icons/png/adopted.png", null],
      [null, null],
    ])
    error_message = "Icons must become logos."
  }
  assert {
    condition = jsonencode(output.published) == jsonencode({
      adopted = { Adopted = ["oidc-client-id", "oidc-client-secret"] }
      app     = { App = ["oidc-client-id", "oidc-client-secret"] }
    })
    error_message = "Only confidential clients publish, to their own item."
  }
}

run "unknown_attributes_fail" {
  command = plan
  override_data {
    target = data.kubernetes_resources.clients
    values = { objects = [{ data = { group = "app", item = "App", client = <<-EOT
      callbackURLs: ["https://app.example.com/callback"]
      id: app
      launchURL: https://app.example.com
      name: App
      pkce: true
      EOT
    } }] }
  }
  expect_failures = [pocketid_client.main]
}

run "empty_discovery_changes_nothing" {
  command = plan
  override_data {
    target = data.kubernetes_resources.clients
    values = { objects = [] }
  }
  expect_failures = [data.kubernetes_resources.clients]
}
