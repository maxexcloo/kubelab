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
  base_url      = "http://pocket-id.example"
  cluster_name  = "test"
  public_domain = "example.com"
}

# prevent_destroy also stops tests from cleaning up, so every run only plans.
run "cluster" {
  command = plan

  assert {
    condition     = alltrue([for client in local.clients : client.is_group_restricted])
    error_message = "Each client must stay restricted to its groups."
  }

  assert {
    condition     = keys(local.confidential_clients) == [for name, client in local.clients : name if !client.is_public]
    error_message = "Every confidential client, and no public one, publishes its credentials."
  }
}

run "logos" {
  command = plan

  variables {
    clients = ["aiostreams", "atvloadly", "bookorbit", "miniflux", "radiance", "sure"]
  }

  assert {
    condition = jsonencode({ for name, client in pocketid_client.main : name => [client.logo_url, client.dark_logo_url] }) == jsonencode({
      aiostreams = ["https://cdn.jsdelivr.net/gh/selfhst/icons/png/aiostreams.png", "https://cdn.jsdelivr.net/gh/selfhst/icons/png/aiostreams-light.png"]
      atvloadly  = [null, null]
      bookorbit  = ["https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/bookorbit.png", null]
      miniflux   = ["https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/miniflux.png", "https://cdn.jsdelivr.net/gh/homarr-labs/dashboard-icons/png/miniflux-light.png"]
      radiance   = [null, null]
      sure       = ["https://raw.githubusercontent.com/we-promise/sure/main/public/logo-pwa.png", null]
    })
    error_message = "Wrong logos for the icons."
  }
}
