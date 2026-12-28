#!/usr/bin/env bash
set -euo pipefail

temporary_directory="$(mktemp -d "${TMPDIR:-/tmp}/kubelab-service-metadata.XXXXXX")"
trap 'rm -fr -- "${temporary_directory:?}"' EXIT

manifest_directory="${1:?Usage: check_service_metadata.sh <manifest-directory>}"

resources_file="${temporary_directory}/resources.jsonl"
route_file="${temporary_directory}/routes.json"
scripts/render_service_inventory.sh --all-routes --manifest-directory "${manifest_directory}" >"${route_file}"
: >"${resources_file}"
for cluster_file in "${manifest_directory}"/clusters/*.yaml; do
  cluster="$(basename "${cluster_file}" .yaml)"
  # Flux leaves ConfigMaps unexpanded; OpenTofu expands these two variables.
  variables="$(yq eval -I=0 -o=json 'select(.kind == "Kustomization" and .metadata.name == "apps") | .spec.postBuild.substitute | pick(["cluster_name", "public_domain"])' "${cluster_file}")"
  while IFS= read -r target; do
    CLUSTER="${cluster}" VARIABLES="${variables}" yq eval -I=0 -N -o=json '
      select(.kind == "Namespace" or (.kind == "ConfigMap" and .metadata.labels."automation.excloo.dev/stack" == "pocket-id")) |
      .cluster = strenv(CLUSTER) |
      .variables = env(VARIABLES) |
      .client = ((.data.client // "{}") | from_yaml)
    ' "${manifest_directory}/${target#./}.yaml" | sed '/^null$/d; /^$/d' >>"${resources_file}"
  done < <(
    yq eval -N -r 'select(.apiVersion == "kustomize.toolkit.fluxcd.io/v1" and .kind == "Kustomization") | .spec.path' "${cluster_file}" |
      sort -u
  )
done

jq -e \
  --slurpfile resources "${resources_file}" '
    ($resources | map(select(.kind == "Namespace") | {
      cluster, name: .metadata.name,
      privateAccess: (.metadata.labels."gateway.excloo.dev/private-access" // ""),
      publicAccess: (.metadata.labels."gateway.excloo.dev/public-access" // "")
    }) | unique_by(.cluster, .name)) as $namespaces |
    ($resources | map(select(.kind == "ConfigMap") | .variables as $variables | {
      cluster,
      launchURL: (.client.launchURL | gsub("\\$\\{(?<name>[a-z_]+)\\}"; $variables[.name])),
      source: ("ConfigMap/" + .metadata.namespace + "/" + .metadata.name)
    })) as $pocket_id |
    def public_route:
      .parentRefs | any(. == "public-direct" or . == "public-tunnel");
    def tunnel_route:
      .parentRefs | any(. == "public-tunnel");
    def missing_required:
      [.monitor, .name] | any(. == "");
    def invalid_url:
      (.monitor | test("^https?://[^[:space:]]+$") | not);
    def url_hostname:
      try capture("^https?://(?<hostname>[^/:]+)").hostname catch "";
    . as $route_inventory |
    map(select(.monitoringEnabled)) as $inventory |
    # Route domains limit the Pocket ID check; external services such as
    # Cloudflare Access have no route to match.
    ($route_inventory | map(.hostnames[] | split(".") | .[-2:] | join(".")) | unique) as $route_domains |
    def failure($message; $separator; $sources):
      if ($sources | length) > 0 then $message + ": " + ($sources | join($separator)) else empty end;
    if ($inventory | length) == 0 then error("service inventory is empty") else . end |
    [
      failure("public route missing public-access label"; ", ";
        $route_inventory | map(select(public_route and .publicAccess != "true") | .source)),
      failure("public route namespace missing public-access label"; ", ";
        $route_inventory | map(select(public_route) | . as $route |
          select($namespaces | any(
            .cluster == $route.cluster and .name == $route.namespace and .publicAccess == "true"
          ) | not) | .source)),
      failure("public-tunnel route missing Cloudflare proxy annotation"; ", ";
        $route_inventory | map(select(tunnel_route and .cloudflareProxied != "true") | .source)),
      failure("non-public route has public-access label"; ", ";
        $route_inventory | map(select((public_route | not) and .publicAccess == "true") | .source)),
      failure("private route namespace missing private-access label"; ", ";
        $route_inventory | map(select((.parentRefs | index("private")) != null) | . as $route |
          select($namespaces | any(
            .cluster == $route.cluster and .name == $route.namespace and .privateAccess == "true"
          ) | not) | .source)),
      failure("monitoring alerts must be true or false"; ", ";
        $inventory | map(select(.alerts != "true" and .alerts != "false") | .source)),
      failure("missing service metadata"; ", "; $inventory | map(select(missing_required) | .source)),
      failure("invalid service URL"; ", "; $inventory | map(select(invalid_url) | .source)),
      failure("service href does not match a route hostname"; ", ";
        $inventory | map(select((.monitor | url_hostname) as $hostname | (.hostnames | index($hostname)) == null) | .source)),
      failure("duplicate cluster, service group and name"; "; ";
        $inventory | sort_by(.cluster, .group, .name) | group_by(.cluster, .group, .name) |
          map(select(length > 1) | map(.source) | join(", "))),
      failure("Pocket ID launch URL has no enabled route"; ", ";
        $pocket_id |
          map(select((.launchURL | url_hostname | split(".") | .[-2:] | join(".")) as $domain | $route_domains | index($domain))) |
          map(select(.launchURL as $url | $route_inventory | any(.href == $url) | not) | .source)),
      failure("private-dns label on a route without the private gateway"; ", ";
        $route_inventory | map(select(.privateDNS == "true" and (.parentRefs | index("private")) == null) | .source)),
      failure("private-dns label on a route with only cluster hostnames"; ", ";
        $route_inventory | map(select(.privateDNS == "true") | . as $route |
          select(.hostnames | all(endswith("." + $route.cluster + ".excloo.dev"))) | .source)),
      failure("cloudflare-access label and annotation must be set together, on a public-tunnel route"; ", ";
        $route_inventory | map(select(
          (.protected == "true") != (.accessApplications | length > 0) or
          (.protected == "true" and (tunnel_route | not))
        ) | .source)),
      failure("Access application names must be unique"; ", ";
        $route_inventory | map(. as $route | .accessApplications[] | {cluster: $route.cluster, name}) |
          group_by(.cluster, .name) | map(select(length > 1) | .[0].name))
    ] |
    if length > 0 then error(join("\n")) else true end
  ' "${route_file}" >/dev/null
