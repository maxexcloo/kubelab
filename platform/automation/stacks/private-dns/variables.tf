variable "api_token" {
  description = "Control D API token."
  sensitive   = true
  type        = string
}

variable "external_records" {
  default     = []
  description = "Names in records.yaml whose app runs on external nodes."
  type        = set(string)
}

variable "identity_host" {
  type = string
}

variable "ipv4_only_records" {
  default     = []
  description = "Selected records that must not answer with IPv6."
  type        = set(string)
}

variable "profile_id" {
  description = "Control D profile that holds the rules."
  type        = string
}

variable "public_domain" {
  type = string
}

variable "records" {
  description = "Names in records.yaml whose app runs on internal nodes."
  type        = set(string)
}

variable "targets" {
  description = "Hostnames whose public DNS holds the internal and external ingress addresses."
  type = object({
    external = string
    internal = string
  })
}
