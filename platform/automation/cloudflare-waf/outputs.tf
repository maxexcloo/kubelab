output "rules" {
  description = "References of the rules apps declare."
  value       = keys(local.declared_rules)
}
