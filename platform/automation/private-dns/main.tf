data "kubernetes_resources" "private" {
  api_version    = "gateway.networking.k8s.io/v1"
  kind           = "HTTPRoute"
  label_selector = "automation.excloo.dev/private-dns=true"

  lifecycle {
    postcondition {
      condition     = length(self.objects) >= var.minimum_objects
      error_message = "Discovery found fewer routes than minimum_objects, so nothing was changed."
    }
  }
}

# A public hostname already has a public record, so only Control D may override it.
data "kubernetes_resources" "public" {
  api_version    = "gateway.networking.k8s.io/v1"
  kind           = "HTTPRoute"
  label_selector = "gateway.excloo.dev/public-access=true"

  lifecycle {
    postcondition {
      condition     = length(self.objects) >= 1
      error_message = "Discovery found no public routes, so nothing was changed."
    }
  }
}

locals {
  cluster_domain   = "${var.cluster_name}.excloo.dev"
  public_hostnames = toset(flatten(data.kubernetes_resources.public.objects[*].spec.hostnames))

  # The cluster's own domain has a wildcard record. The target annotation points
  # externally placed apps at the ingress nearest to them.
  targets = merge([
    for route in data.kubernetes_resources.private.objects : {
      for hostname in route.spec.hostnames : hostname => try(
        route.metadata.annotations["automation.excloo.dev/private-dns-target"], "private.${local.cluster_domain}"
      ) if !endswith(hostname, ".${local.cluster_domain}")
    }
  ]...)

  target_hostnames = toset(values(local.targets))
  ipv4 = {
    for target, lookup in data.http.ipv4 : target => [for answer in try(jsondecode(lookup.response_body).Answer, []) : answer.data if answer.type == 1]
  }
  ipv6 = {
    for target, lookup in data.http.ipv6 : target => sort([for answer in try(jsondecode(lookup.response_body).Answer, []) : answer.data if answer.type == 28])
  }
}

# Public DNS holds the addresses; the cluster's own resolver may answer differently.
data "http" "ipv4" {
  for_each = local.target_hostnames

  request_headers = { Accept = "application/dns-json" }
  url             = "https://cloudflare-dns.com/dns-query?name=${each.key}&type=A"

  lifecycle {
    postcondition {
      condition     = self.status_code == 200 && try(jsondecode(self.response_body).Status == 0, false)
      error_message = "The DNS lookup of the target failed."
    }
  }
}

data "http" "ipv6" {
  for_each = local.target_hostnames

  request_headers = { Accept = "application/dns-json" }
  url             = "https://cloudflare-dns.com/dns-query?name=${each.key}&type=AAAA"

  lifecycle {
    postcondition {
      condition     = self.status_code == 200 && try(jsondecode(self.response_body).Status == 0, false)
      error_message = "The DNS lookup of the target failed."
    }
  }
}

data "http" "rules" {
  request_headers = { Authorization = sensitive(format("Bearer %s", var.api_token)) }
  url             = format("https://api.controld.com/profiles/%s/rules", var.control_d_profile)

  lifecycle {
    postcondition {
      condition     = self.status_code == 200 && can([for rule in jsondecode(self.response_body).body.rules : rule.PK])
      error_message = "Control D did not list the profile's rules."
    }
  }
}

import {
  for_each = toset([for rule in jsondecode(data.http.rules.response_body).body.rules : rule.PK if contains(keys(local.targets), rule.PK)])
  id       = format("%s/%s", var.control_d_profile, each.key)
  to       = controld_custom_rule.main[each.key]
}

resource "controld_custom_rule" "main" {
  for_each = local.targets

  comment    = "Kubelab"
  do         = 2
  hostname   = each.key
  profile_id = var.control_d_profile
  status     = true
  via        = one(local.ipv4[each.value])
  # Control D uses :: to suppress IPv6 when the target has no AAAA record.
  via_v6 = try(local.ipv6[each.value][0], "::")

  lifecycle {
    precondition {
      condition     = length(local.ipv4[each.value]) == 1
      error_message = "The target needs exactly one IPv4 address."
    }
  }
}

# ExternalDNS publishes these private names in Cloudflare.
resource "kubernetes_manifest" "cloudflare_record" {
  for_each = { for hostname, target in local.targets : hostname => target if !contains(local.public_hostnames, hostname) }

  manifest = {
    apiVersion = "externaldns.k8s.io/v1alpha1"
    kind       = "DNSEndpoint"
    metadata = {
      name      = each.key
      namespace = "tofu-system"
      labels    = { "gateway.excloo.dev/private-dns" = "true" }
    }
    spec = {
      endpoints = [{
        dnsName          = each.key
        providerSpecific = [{ name = "cloudflare/proxied", value = "false" }]
        recordTTL        = 300
        recordType       = "CNAME"
        targets          = [each.value]
      }]
    }
  }
}
