data "kubernetes_resources" "keys" {
  api_version    = "v1"
  kind           = "ConfigMap"
  label_selector = "automation.excloo.dev/stack=resend"

  lifecycle {
    postcondition {
      condition     = length(self.objects) >= var.minimum_objects
      error_message = "Discovery found fewer ConfigMaps than minimum_objects, so nothing was changed."
    }
  }
}

locals {
  # Each namespace has one key, named after it.
  items = { for object in data.kubernetes_resources.keys.objects : object.metadata.namespace => object.data.item }
}

# Resend keys can't be adopted: importing one makes the provider replace it.
resource "resend_api_key" "main" {
  for_each = local.items

  name       = "cluster-${var.cluster_name}-${each.key}"
  permission = "sending_access"
}

module "publish" {
  source   = "../modules/publish"
  for_each = local.items

  item   = each.value
  name   = "resend-key-${each.key}"
  values = { provider-resend-api-key = resend_api_key.main[each.key].token }
}
