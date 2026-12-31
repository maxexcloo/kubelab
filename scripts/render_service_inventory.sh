#!/usr/bin/env bash
set -euo pipefail

# Homelab's Gatus renderer consumes this inventory.
all_routes=false
manifest_directory=""

usage() {
  echo "Usage: $0 [--all-routes] [--manifest-directory directory]" >&2
}

while (($# > 0)); do
  case "$1" in
    --all-routes)
      all_routes=true
      ;;
    --manifest-directory)
      manifest_directory="${2:?--manifest-directory requires a directory}"
      shift
      ;;
    *)
      usage
      exit 2
      ;;
  esac
  shift
done

temporary_directory="$(mktemp -d "${TMPDIR:-/tmp}/kubelab-service-inventory.XXXXXX")"
trap 'rm -fr -- "${temporary_directory:?}"' EXIT

if [[ -z "${manifest_directory}" ]]; then
  manifest_directory="${temporary_directory}/manifests"
  scripts/render_manifests.sh "${manifest_directory}"
fi

inventory_file="${temporary_directory}/inventory.jsonl"
access_file="${temporary_directory}/access.jsonl"
: >"${inventory_file}"
: >"${access_file}"

for cluster_file in "${manifest_directory}"/clusters/*.yaml; do
  cluster="$(basename "${cluster_file}" .yaml)"
  while IFS= read -r target; do
    target="${target#./}"
    ALL_ROUTES="${all_routes}" CLUSTER="${cluster}" yq eval --from-file scripts/service_routes.yq -I=0 -N -o=json \
      "${manifest_directory}/${target}.yaml" | sed '/^null$/d; /^$/d' >>"${inventory_file}"
    CLUSTER="${cluster}" yq eval -I=0 -N -o=json '
      select(.kind == "CloudflareAccessApplication") |
      .cluster = strenv(CLUSTER)
    ' "${manifest_directory}/${target}.yaml" | sed '/^null$/d; /^$/d' >>"${access_file}"
  done < <(
    yq eval --from-file scripts/flux_kustomizations.yq "${cluster_file}" |
      yq eval -N -r '.spec.path' |
      sort -u
  )
done

jq -s --slurpfile resources "${access_file}" --from-file scripts/monitoring_headers.jq "${inventory_file}"
