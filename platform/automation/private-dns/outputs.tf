output "cloudflare_records" {
  description = "Private hostnames also published in Cloudflare."
  value       = keys(kubernetes_manifest.cloudflare_record)
}

output "targets" {
  description = "Targets of the Control D rules by hostname."
  value       = local.targets
}
