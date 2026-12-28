data "http" "authorisation" {
  request_headers = {
    Authorization = format("Basic %s", base64encode("${var.application_key_id}:${var.application_key}"))
  }
  url = "https://api.backblazeb2.com/b2api/v4/b2_authorize_account"

  lifecycle {
    postcondition {
      condition     = self.status_code == 200
      error_message = "B2 rejected the account authorisation."
    }
  }
}

data "http" "buckets" {
  method          = "POST"
  request_body    = jsonencode({ accountId = local.account.accountId })
  request_headers = { Authorization = sensitive(local.account.authorizationToken) }
  url             = format("%s/b2api/v4/b2_list_buckets", local.account.apiInfo.storageApi.apiUrl)

  lifecycle {
    postcondition {
      condition     = self.status_code == 200
      error_message = "B2 did not list the buckets."
    }
  }
}

data "http" "keys" {
  method          = "POST"
  request_body    = jsonencode({ accountId = local.account.accountId, maxKeyCount = 1000 })
  request_headers = { Authorization = sensitive(local.account.authorizationToken) }
  url             = format("%s/b2api/v4/b2_list_keys", local.account.apiInfo.storageApi.apiUrl)

  # Only a complete, successful list can establish that a key is absent.
  lifecycle {
    postcondition {
      condition     = self.status_code == 200 && try(jsondecode(self.response_body).nextApplicationKeyId, null) == null
      error_message = "B2 did not list every key."
    }
  }
}

locals {
  account = jsondecode(data.http.authorisation.response_body)

  buckets = {
    for name, bucket in var.buckets : name => {
      bucket_name    = "excloo-${var.cluster_name}-${name}"
      key_name       = "kubelab-${var.cluster_name}-${name}"
      retention_days = bucket.retention_days
    }
  }
}

import {
  for_each = merge([
    for name, wanted in local.buckets : {
      for bucket in jsondecode(data.http.buckets.response_body).buckets : name => bucket.bucketId
      if bucket.bucketName == wanted.bucket_name
    }
  ]...)
  id = each.value
  to = b2_bucket.main[each.key]
}

import {
  for_each = merge([
    for name, wanted in local.buckets : {
      for key in jsondecode(data.http.keys.response_body).keys : name => key.applicationKeyId
      if key.keyName == wanted.key_name
    }
  ]...)
  id = each.value
  to = b2_application_key.main[each.key]
}

resource "b2_bucket" "main" {
  for_each = local.buckets

  bucket_name = each.value.bucket_name
  bucket_type = "allPrivate"

  default_server_side_encryption {
    algorithm = "AES256"
    mode      = "SSE-B2"
  }

  lifecycle_rules {
    days_from_hiding_to_deleting  = 1
    days_from_uploading_to_hiding = each.value.retention_days == null ? null : each.value.retention_days - 1
    file_name_prefix              = ""
  }

  lifecycle {
    # The account credential can't read file lock settings, so they always look changed.
    ignore_changes  = [file_lock_configuration]
    prevent_destroy = true
  }
}

resource "b2_application_key" "main" {
  for_each = local.buckets

  bucket_ids   = [b2_bucket.main[each.key].bucket_id]
  capabilities = ["deleteFiles", "listBuckets", "listFiles", "readBuckets", "readFiles", "shareFiles", "writeFiles"]
  key_name     = each.value.key_name

  lifecycle {
    prevent_destroy = true
  }
}
