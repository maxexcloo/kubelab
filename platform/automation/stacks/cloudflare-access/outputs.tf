output "application_ids" {
  description = "Access application IDs, by name."
  value       = { for name, application in cloudflare_zero_trust_access_application.main : name => application.id }
}
