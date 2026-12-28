variable "api_token" {
  description = "Cloudflare token that manages the zone's WAF."
  sensitive   = true
  type        = string
}

variable "public_domain" {
  description = "Zone that holds the rules."
  type        = string
}

variable "rules" {
  description = "Refs of the rules in rules.yaml that this cluster needs."
  type        = set(string)
}
