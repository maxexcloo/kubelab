output "addresses" {
  description = "Addresses that each record answers with."
  value       = { for name, rule in controld_custom_rule.main : name => [rule.via, rule.via_v6] }
}
