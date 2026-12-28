variable "api_token" {
  description = "Control D API token."
  sensitive   = true
  type        = string
}

variable "cluster_name" {
  description = "Cluster whose private gateway the names resolve to."
  type        = string
}

variable "control_d_profile" {
  description = "Control D profile that holds the rules."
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
