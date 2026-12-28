variable "item" {
  description = "Title of the 1Password item that receives the values."
  type        = string

  validation {
    condition     = try(length(var.item) > 0, false)
    error_message = "Every published credential needs a 1Password item."
  }
}

variable "name" {
  description = "Name of the Secret, and prefix of its PushSecrets."
  type        = string
}

variable "values" {
  description = "Values by 1Password field. The fields must be known when planning."
  type        = map(string)
}
