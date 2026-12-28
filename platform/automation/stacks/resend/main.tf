# Resend keys can't be adopted: importing one makes the provider replace it.
resource "resend_api_key" "main" {
  for_each = var.namespaces

  name       = "cluster-${var.cluster_name}-${each.key}"
  permission = "sending_access"
}
