# Public DNS holds the addresses; the cluster's own resolver may answer differently.
data "http" "ipv4" {
  for_each = var.targets

  request_headers = { Accept = "application/dns-json" }
  url             = "https://cloudflare-dns.com/dns-query?name=${each.value}&type=A"

  lifecycle {
    postcondition {
      condition     = self.status_code == 200 && try(jsondecode(self.response_body).Status == 0, false)
      error_message = "The DNS lookup of the target failed."
    }
  }
}

data "http" "ipv6" {
  for_each = var.targets

  request_headers = { Accept = "application/dns-json" }
  url             = "https://cloudflare-dns.com/dns-query?name=${each.value}&type=AAAA"

  lifecycle {
    postcondition {
      condition     = self.status_code == 200 && try(jsondecode(self.response_body).Status == 0, false)
      error_message = "The DNS lookup of the target failed."
    }
  }
}

data "http" "rules" {
  request_headers = { Authorization = "Bearer ${var.api_token}" }
  url             = format("https://api.controld.com/profiles/%s/rules", var.profile_id)

  lifecycle {
    postcondition {
      condition     = self.status_code == 200 && can([for rule in jsondecode(self.response_body).body.rules : rule.PK])
      error_message = "Control D did not list the profile's rules."
    }
  }
}

locals {
  ipv4 = {
    for target, lookup in data.http.ipv4 : target => [
      for answer in try(jsondecode(lookup.response_body).Answer, []) : answer.data if answer.type == 1
    ]
  }
  ipv6 = {
    for target, lookup in data.http.ipv6 : target => [
      for answer in try(jsondecode(lookup.response_body).Answer, []) : answer.data if answer.type == 28
    ]
  }

  catalogue = yamldecode(templatefile("${path.module}/records.yaml", {
    identity_host = var.identity_host
    public_domain = var.public_domain
  }))

  records = {
    for name in setunion(var.records, var.external_records) : name => {
      hostname = local.catalogue[name]
      target   = contains(var.external_records, name) ? "external" : "internal"
    }
  }
}

import {
  for_each = {
    for name, record in local.records : name => record.hostname
    if contains([for rule in jsondecode(data.http.rules.response_body).body.rules : rule.PK], record.hostname)
  }
  id = format("%s/%s", var.profile_id, each.value)
  to = controld_custom_rule.main[each.key]
}

resource "controld_custom_rule" "main" {
  for_each = local.records

  comment    = "Kubelab"
  do         = 2
  hostname   = each.value.hostname
  profile_id = var.profile_id
  status     = true
  via        = one(local.ipv4[each.value.target])
  # Control D uses :: to suppress IPv6 when the target has no AAAA record.
  via_v6 = contains(var.ipv4_only_records, each.key) ? "::" : try(sort(local.ipv6[each.value.target])[0], "::")

  lifecycle {
    precondition {
      condition     = length(local.ipv4[each.value.target]) == 1
      error_message = "The target needs exactly one IPv4 address."
    }
  }
}
