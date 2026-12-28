output "buckets" {
  description = "Bucket names by namespace."
  value       = { for namespace, bucket in b2_bucket.main : namespace => bucket.bucket_name }
}

output "keys" {
  description = "Application key names by namespace."
  value       = { for namespace, key in b2_application_key.main : namespace => key.key_name }
}

output "published" {
  description = "1Password fields each bucket publishes."
  value       = { for namespace, publication in module.publish : namespace => publication.fields }
}
