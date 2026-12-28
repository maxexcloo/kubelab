terraform {
  # tofu-controller v0.17.0 runs OpenTofu 1.12.1.
  required_version = ">= 1.12.0"

  required_providers {
    controld = {
      source  = "baptistecdr/controld"
      version = "0.0.11"
    }
    http = {
      source  = "hashicorp/http"
      version = "3.6.3"
    }
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "3.6.0"
    }
  }
}

provider "controld" {
  api_token = var.api_token
}

# The runner pod's service account supplies the credentials.
provider "kubernetes" {}
