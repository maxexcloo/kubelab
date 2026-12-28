terraform {
  # tofu-controller v0.17.0 runs OpenTofu 1.12.1.
  required_version = ">= 1.12.0"

  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "3.6.0"
    }
    resend = {
      source  = "y0n0zawa/resend"
      version = "1.0.1"
    }
  }
}

# The runner pod's service account supplies the credentials.
provider "kubernetes" {}

provider "resend" {
  api_key = var.api_key
}
