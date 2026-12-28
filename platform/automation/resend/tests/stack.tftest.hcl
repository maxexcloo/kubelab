mock_provider "kubernetes" {
  override_data {
    target = data.kubernetes_resources.keys
    values = { objects = [
      { metadata = { namespace = "app" }, data = { item = "App" } },
      { metadata = { namespace = "other" }, data = { item = "Other App" } },
    ] }
  }
}

mock_provider "resend" {}

variables {
  api_key      = "key"
  cluster_name = "test"
}

run "keys_follow_their_namespaces" {
  assert {
    condition     = jsonencode(output.keys) == jsonencode({ app = "cluster-test-app", other = "cluster-test-other" })
    error_message = "Key names carry the cluster and namespace."
  }
  assert {
    condition     = jsonencode(output.published.other) == jsonencode({ "Other App" = ["provider-resend-api-key"] })
    error_message = "Each key goes to its own item."
  }
}

run "empty_discovery_changes_nothing" {
  command = plan
  override_data {
    target = data.kubernetes_resources.keys
    values = { objects = [] }
  }
  expect_failures = [data.kubernetes_resources.keys]
}
