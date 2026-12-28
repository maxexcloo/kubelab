data "kubernetes_resources" "buckets" {
  api_version    = "v1"
  kind           = "ConfigMap"
  label_selector = "automation.excloo.dev/stack=b2"

  lifecycle {
    postcondition {
      condition     = length(self.objects) >= var.minimum_objects
      error_message = "Discovery found fewer ConfigMaps than minimum_objects, so nothing was changed."
    }
  }
}

data "http" "authorisation" {
  request_headers = {
    Authorization = sensitive(format("Basic %s", base64encode(format("%s:%s", var.application_key_id, var.application_key))))
  }
  url = "https://api.backblazeb2.com/b2api/v4/b2_authorize_account"

  lifecycle {
    postcondition {
      condition     = self.status_code == 200
      error_message = "B2 rejected the account authorisation."
    }
  }
}

data "http" "existing_buckets" {
  for_each = local.buckets

  method          = "POST"
  request_body    = jsonencode({ accountId = local.account.accountId, bucketName = each.value.bucket })
  request_headers = { Authorization = sensitive(local.account.authorizationToken) }
  url             = format("%s/b2api/v4/b2_list_buckets", local.account.apiInfo.storageApi.apiUrl)

  lifecycle {
    postcondition {
      condition     = self.status_code == 200
      error_message = "B2 did not list the bucket."
    }
  }
}

data "http" "existing_keys" {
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

  # Flux leaves ConfigMaps unexpanded, and an unknown variable fails the plan.
  variables = {
    cluster_name  = var.cluster_name
    public_domain = var.public_domain
  }
  # Each namespace has one bucket.
  buckets = {
    for object in data.kubernetes_resources.buckets.objects : object.metadata.namespace => {
      bucket         = templatestring(object.data.bucketName, local.variables)
      item           = object.data.item
      key            = templatestring(object.data.keyName, local.variables)
      retention_days = try(tonumber(object.data.retentionDays), null)
    }
  }

  existing_buckets = merge([
    for namespace, response in data.http.existing_buckets : {
      for bucket in jsondecode(response.response_body).buckets : namespace => bucket.bucketId
    }
  ]...)
  existing_keys = {
    for namespace, bucket in local.buckets : namespace => one([
      for key in jsondecode(data.http.existing_keys.response_body).keys : key.applicationKeyId if key.keyName == bucket.key
    ])
  }

  # An adopted credential can't be read back; 1Password keeps the value it already has.
  known_secrets = toset([
    for namespace, id in local.existing_keys : namespace
    if id == null ? true : nonsensitive(try(length(b2_application_key.main[namespace].application_key) > 0, false))
  ])
}

import {
  for_each = local.existing_buckets
  id       = each.value
  to       = b2_bucket.main[each.key]
}

import {
  for_each = { for namespace, id in local.existing_keys : namespace => id if id != null }
  id       = each.value
  to       = b2_application_key.main[each.key]
}

resource "b2_bucket" "main" {
  for_each = local.buckets

  bucket_name = each.value.bucket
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

  # Removing a declaration forgets its bucket and key; nothing here may delete backups.
  lifecycle {
    destroy = false
    # The account credential can't read file lock settings, so they always look changed.
    ignore_changes  = [file_lock_configuration]
    prevent_destroy = true

    precondition {
      condition     = each.value.retention_days == null ? true : each.value.retention_days >= 2
      error_message = "Retention needs at least two days: one before hiding and one before deletion."
    }
  }
}

resource "b2_application_key" "main" {
  for_each = local.buckets

  bucket_ids   = [b2_bucket.main[each.key].bucket_id]
  capabilities = ["deleteFiles", "listBuckets", "listFiles", "readBuckets", "readFiles", "shareFiles", "writeFiles"]
  key_name     = each.value.key

  lifecycle {
    destroy         = false
    prevent_destroy = true
  }
}

module "publish" {
  source   = "../modules/publish"
  for_each = local.buckets

  item = each.value.item
  name = "object-storage-${each.key}"
  values = merge(
    {
      object-storage-access-key-id = b2_application_key.main[each.key].application_key_id
      object-storage-endpoint      = local.account.apiInfo.storageApi.s3ApiUrl
    },
    contains(local.known_secrets, each.key) ? { object-storage-secret-access-key = b2_application_key.main[each.key].application_key } : {},
  )
}
