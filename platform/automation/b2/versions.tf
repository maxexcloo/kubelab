terraform {
  # tofu-controller v0.17.0 runs OpenTofu 1.12.1.
  required_version = ">= 1.12.0"

  required_providers {
    b2 = {
      source  = "backblaze/b2"
      version = "0.15.0"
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

provider "b2" {
  application_key    = var.application_key
  application_key_id = var.application_key_id
}

# The runner pod's service account supplies the credentials.
provider "kubernetes" {}
