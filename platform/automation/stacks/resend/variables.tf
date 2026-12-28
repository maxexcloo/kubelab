variable "api_key" {
  description = "Resend API key that can manage other keys."
  sensitive   = true
  type        = string
}

variable "cluster_name" {
  type = string
}

variable "namespaces" {
  description = "Namespaces that send mail; each has its own key."
  type        = set(string)
}
