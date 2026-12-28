variable "api_token" {
  description = "Cloudflare Access token."
  sensitive   = true
  type        = string
}

variable "identity_host" {
  description = "Hostname of Pocket ID."
  type        = string
}

variable "inventory" {
  description = "Homelab's inventory as JSON: the Cloudflare account_id and access_policies, IDs by name."
  type        = string

  validation {
    condition     = can([jsondecode(var.inventory).account_id, jsondecode(var.inventory).access_policies.excloo_id])
    error_message = "The inventory lacks the account or its Access policies."
  }
}

variable "minimum_objects" {
  description = "Fewest declarations a healthy cluster has; fewer fail the plan instead of removing resources."
  default     = 1
  type        = number

  validation {
    condition     = var.minimum_objects >= 1
    error_message = "An empty discovery must never pass."
  }
}

variable "oidc_client_id" {
  description = "Pocket ID client of Cloudflare Access."
  type        = string
}

variable "oidc_client_secret" {
  description = "Secret of that client."
  sensitive   = true
  type        = string
}
