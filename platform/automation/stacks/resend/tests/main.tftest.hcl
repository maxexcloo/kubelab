mock_provider "resend" {}

variables {
  api_key      = "key"
  cluster_name = "test"
}

run "cluster" {
  assert {
    condition     = alltrue([for namespace, key in resend_api_key.main : key.name == "cluster-test-${namespace}" && key.permission == "sending_access"])
    error_message = "Each namespace needs its own sending key."
  }

  assert {
    condition     = nonsensitive(toset(keys(output.api_keys))) == toset(var.namespaces)
    error_message = "Every key must be published."
  }
}
