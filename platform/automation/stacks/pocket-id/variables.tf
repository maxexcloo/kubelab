variable "api_token" {
  description = "Pocket ID static API key."
  sensitive   = true
  type        = string
}

variable "base_url" {
  description = "Pocket ID address that the runner reaches."
  type        = string
}

variable "clients" {
  description = "Names of the clients in clients.yaml that this cluster needs."
  type        = set(string)
}

variable "cluster_name" {
  type = string
}

variable "public_domain" {
  type = string
}
