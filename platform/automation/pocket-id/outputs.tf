output "clients" {
  description = "Pocket ID client IDs by user group."
  value       = { for group, client in pocketid_client.main : group => client.client_id }
}

output "published" {
  description = "1Password fields each client publishes."
  value       = { for group, publication in module.publish : group => publication.fields }
}
