output "fields" {
  description = "1Password fields that are published, by item title."
  value       = { (var.item) = sort(keys(kubernetes_manifest.push_secret)) }
}
