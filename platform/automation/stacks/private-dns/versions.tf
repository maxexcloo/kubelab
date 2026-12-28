terraform {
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
  }
}

provider "controld" {
  api_token = var.api_token
}
