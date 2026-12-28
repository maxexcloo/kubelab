locals {
  confidential_clients = {
    for name, client in pocketid_client.main : name => client if !local.clients[name].is_public
  }
}

output "client_ids" {
  description = "Client IDs of confidential clients, by name."
  value       = { for name, client in local.confidential_clients : name => client.id }
}

# Pocket ID never returns an imported client's secret, so only known secrets are written.
output "client_secrets" {
  description = "Secrets of the confidential clients this state created, by name."
  sensitive   = true
  value = {
    for name, client in local.confidential_clients : name => client.client_secret
    if nonsensitive(client.client_secret != null)
  }
}
