variable "api_key" {
  description = "Resend account key."
  sensitive   = true
  type        = string
}

variable "cluster_name" {
  description = "Cluster that owns this state; it prefixes every key name."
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
