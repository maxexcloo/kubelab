terraform {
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
  }
}

provider "b2" {
  application_key    = var.application_key
  application_key_id = var.application_key_id
}
