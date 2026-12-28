terraform {
  required_version = ">= 1.12.0"

  required_providers {
    resend = {
      source  = "y0n0zawa/resend"
      version = "1.0.1"
    }
  }
}

provider "resend" {
  api_key = var.api_key
}
