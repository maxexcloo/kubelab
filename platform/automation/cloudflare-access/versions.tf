terraform {
  # tofu-controller v0.17.0 runs OpenTofu 1.12.1.
  required_version = ">= 1.12.0"

  required_providers {
    cloudflare = {
      source  = "cloudflare/cloudflare"
      version = "5.30.0"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "3.6.0"
    }
  }
}

provider "cloudflare" {
  api_token = var.api_token
}

# The runner pod's service account supplies the credentials.
provider "kubernetes" {}
