output "ruleset_id" {
  description = "Custom WAF ruleset of the zone."
  value       = cloudflare_ruleset.main.id
}
