mock_provider "b2" {}

mock_provider "http" {
  override_data {
    target = data.http.authorisation
    values = { status_code = 200, response_body = "{\"accountId\":\"account\",\"authorizationToken\":\"token\",\"apiInfo\":{\"storageApi\":{\"apiUrl\":\"https://api.example\",\"s3ApiUrl\":\"https://s3.example\"}}}" }
  }
  override_data {
    target = data.http.existing_buckets
    values = { status_code = 200, response_body = "{\"buckets\":[]}" }
  }
  override_data {
    target = data.http.existing_keys
    values = { status_code = 200, response_body = "{\"keys\":[],\"nextApplicationKeyId\":null}" }
  }
}

mock_provider "kubernetes" {
  override_data {
    target = data.kubernetes_resources.buckets
    values = { objects = [
      { metadata = { namespace = "expiring" }, data = { bucketName = "$${cluster_name}-expiring", item = "Expiring", keyName = "$${cluster_name}-expiring-key", retentionDays = "14" } },
      { metadata = { namespace = "kept" }, data = { bucketName = "kept", item = "Kept", keyName = "kept" } },
    ] }
  }
}

variables {
  application_key    = "key"
  application_key_id = "id"
  cluster_name       = "test"
  public_domain      = "example.com"
}

run "buckets_follow_their_declarations" {
  assert {
    condition     = b2_bucket.main["expiring"].bucket_name == "test-expiring" && b2_application_key.main["expiring"].key_name == "test-expiring-key"
    error_message = "Names must expand their variables."
  }
  assert {
    condition     = b2_bucket.main["expiring"].lifecycle_rules[0].days_from_uploading_to_hiding == 13
    error_message = "Hiding must leave a day before deletion."
  }
  assert {
    condition     = b2_bucket.main["kept"].lifecycle_rules[0].days_from_uploading_to_hiding == null
    error_message = "Uploads must stay without a retention."
  }
  assert {
    condition     = jsonencode(output.published.kept) == jsonencode({ Kept = ["object-storage-access-key-id", "object-storage-endpoint", "object-storage-secret-access-key"] })
    error_message = "A new key publishes all its fields."
  }
}

# Destroying either would fail this run, because both have prevent_destroy.
run "removed_declarations_are_forgotten" {
  override_data {
    target = data.kubernetes_resources.buckets
    values = { objects = [{ metadata = { namespace = "kept" }, data = { bucketName = "kept", item = "Kept", keyName = "kept" } }] }
  }
  assert {
    condition     = keys(output.buckets) == ["kept"]
    error_message = "The removed bucket must leave the state."
  }
}

run "empty_discovery_changes_nothing" {
  command = plan
  override_data {
    target = data.kubernetes_resources.buckets
    values = { objects = [] }
  }
  expect_failures = [data.kubernetes_resources.buckets]
}

run "incomplete_key_list_fails" {
  command = plan
  override_data {
    target = data.http.existing_keys
    values = { status_code = 200, response_body = "{\"keys\":[],\"nextApplicationKeyId\":\"more\"}" }
  }
  expect_failures = [data.http.existing_keys]
}
