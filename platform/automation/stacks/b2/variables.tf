variable "application_key" {
  description = "Backblaze B2 account key."
  sensitive   = true
  type        = string
}

variable "application_key_id" {
  description = "Backblaze B2 account key ID."
  sensitive   = true
  type        = string
}

variable "buckets" {
  description = "Buckets by name, each with its own application key. Without retention_days, B2 keeps files until they are deleted."
  type = map(object({
    retention_days = optional(number)
  }))

  validation {
    condition     = alltrue([for bucket in var.buckets : bucket.retention_days == null ? true : bucket.retention_days >= 2])
    error_message = "retention_days must be at least 2."
  }
}

variable "cluster_name" {
  type = string
}
