# Credentials reach apps only through 1Password, so the Secret stays beside the state.
locals {
  namespace = "tofu-system"
}

resource "kubernetes_secret_v1" "main" {
  data = var.values

  metadata {
    name      = var.name
    namespace = local.namespace
  }
}

# One PushSecret per field, so a field that can't be published doesn't block the others.
# Deleting one leaves its value in 1Password.
resource "kubernetes_manifest" "push_secret" {
  for_each = toset(nonsensitive(keys(var.values)))

  manifest = {
    apiVersion = "external-secrets.io/v1alpha1"
    kind       = "PushSecret"
    metadata = {
      name      = "${var.name}-${each.key}"
      namespace = local.namespace
    }
    spec = {
      data = [{
        match = {
          remoteRef = {
            property  = each.key
            remoteKey = var.item
          }
          secretKey = each.key
        }
        metadata = {
          apiVersion = "kubernetes.external-secrets.io/v1alpha1"
          kind       = "PushSecretMetadata"
          spec       = { tags = ["Kubelab"] }
        }
      }]
      secretStoreRefs = [{
        kind = "ClusterSecretStore"
        name = "onepassword"
      }]
      selector = { secret = { name = kubernetes_secret_v1.main.metadata[0].name } }
    }
  }
}
