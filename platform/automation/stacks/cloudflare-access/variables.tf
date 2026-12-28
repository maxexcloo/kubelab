variable "api_token" {
  description = "Cloudflare token that manages Access."
  sensitive   = true
  type        = string
}

variable "applications" {
  description = "Names of the applications in applications.yaml that this cluster serves."
  type        = set(string)
}

variable "identity_provider_name" {
  default     = "Excloo ID"
  description = "Name of the login method and its policy."
  type        = string
}

variable "inventory" {
  description = "Homelab's Cloudflare inventory as JSON: account_id, and access_policies with bypass and gatus IDs."
  type        = string
}

variable "oidc_client_id" {
  description = "Pocket ID client that Access signs in with."
  type        = string
}

variable "oidc_client_secret" {
  sensitive = true
  type      = string
}

variable "oidc_issuer_url" {
  type = string
}

variable "public_domain" {
  type = string
}
