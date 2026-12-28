terraform {
  # tofu-controller v0.17.0 runs OpenTofu 1.12.1.
  required_version = ">= 1.12.0"

  required_providers {
    kubernetes = {
      source  = "hashicorp/kubernetes"
      version = "3.6.0"
    }
    pocketid = {
      source  = "pocket-id/pocketid"
      version = "3.2.0"
    }
  }
}

# The runner pod's service account supplies the credentials.
provider "kubernetes" {}

provider "pocketid" {
  api_token = var.api_token
  base_url  = "http://pocket-id.pocket-id.svc.cluster.local:1411"
}
