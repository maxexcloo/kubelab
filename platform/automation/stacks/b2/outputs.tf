output "access_key_ids" {
  description = "Application key IDs, by bucket."
  value       = { for name, key in b2_application_key.main : name => key.application_key_id }
}

output "endpoint" {
  description = "S3 endpoint of the account."
  value       = local.account.apiInfo.storageApi.s3ApiUrl
}

# B2 never returns an imported key's secret, so only known secrets are written.
output "secret_access_keys" {
  description = "Secrets of the application keys this state created, by bucket."
  sensitive   = true
  value = {
    for name, key in b2_application_key.main : name => key.application_key
    if nonsensitive(try(length(key.application_key) > 0, false))
  }
}
