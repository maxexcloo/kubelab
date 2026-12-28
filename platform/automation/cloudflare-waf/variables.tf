variable "api_token" {
  description = "Cloudflare WAF token."
  sensitive   = true
  type        = string
}

variable "cluster_name" {
  description = "Cluster that owns this state, expanded in declarations as cluster_name."
  type        = string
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

variable "public_domain" {
  description = "Zone that holds the rules, also expanded in declarations as public_domain."
  type        = string
}
