terraform {
  required_version = ">= 1.12.0"

  required_providers {
    pocketid = {
      source  = "pocket-id/pocketid"
      version = "3.2.0"
    }
  }
}

provider "pocketid" {
  api_token = var.api_token
  base_url  = var.base_url
}
