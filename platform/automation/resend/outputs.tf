output "keys" {
  description = "Resend key names by namespace."
  value       = { for namespace, key in resend_api_key.main : namespace => key.name }
}

output "published" {
  description = "1Password fields each key publishes."
  value       = { for namespace, publication in module.publish : namespace => publication.fields }
}
