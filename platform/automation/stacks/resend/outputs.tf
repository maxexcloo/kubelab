output "api_keys" {
  description = "Sending keys, by namespace."
  sensitive   = true
  value       = { for namespace, key in resend_api_key.main : namespace => key.token }
}
