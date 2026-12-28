mock_provider "b2" {}

mock_provider "http" {
  override_data {
    target = data.http.authorisation
    values = {
      status_code   = 200
      response_body = "{\"accountId\":\"account\",\"apiInfo\":{\"storageApi\":{\"apiUrl\":\"https://api.example\",\"s3ApiUrl\":\"https://s3.example\"}},\"authorizationToken\":\"token\"}"
    }
  }

  override_data {
    target = data.http.buckets
    values = { status_code = 200, response_body = "{\"buckets\":[]}" }
  }

  override_data {
    target = data.http.keys
    values = { status_code = 200, response_body = "{\"keys\":[],\"nextApplicationKeyId\":null}" }
  }
}

variables {
  application_key    = "key"
  application_key_id = "id"
  cluster_name       = "test"
}

run "cluster" {
  command = plan
}

run "retention" {
  command = plan

  variables {
    buckets = { expiring = { retention_days = 14 }, kept = {} }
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
    condition     = b2_bucket.main["kept"].bucket_name == "excloo-test-kept" && b2_application_key.main["kept"].key_name == "kubelab-test-kept"
    error_message = "Buckets and keys carry the cluster name."
  }
}

run "short_retention" {
  command = plan

  variables {
    buckets = { short = { retention_days = 1 } }
  }

  expect_failures = [var.buckets]
}

run "incomplete_listing" {
  command = plan

  override_data {
    target = data.http.keys
    values = { status_code = 200, response_body = "{\"keys\":[],\"nextApplicationKeyId\":\"more\"}" }
  }

  expect_failures = [data.http.keys]
}
