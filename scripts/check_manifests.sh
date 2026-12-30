#!/usr/bin/env bash
set -euo pipefail

manifest_directory="${1:?Usage: check_manifests.sh <manifest-directory>}"
cache_directory="${XDG_CACHE_HOME:-${HOME}/.cache}/kubelab/kubeconform"
# Keep validation aligned with the deployed cluster API.
kubernetes_version="$(kubectl version --client -o json | yq -r '.clientVersion.gitVersion')"
# renovate: datasource=git-refs depName=https://github.com/datreeio/CRDs-catalog
crd_catalog_revision="30883252474b5f2f5eba6a187d7bdc40da0678da"
mkdir -p "${cache_directory}"

# Convert each rendered XRD to a JSON schema that rejects unknown fields, as no catalog publishes
# Kubelab's own composite resources. Crossplane adds spec.crossplane and status to every composite.
schema_directory="$(mktemp -d "${TMPDIR:-/tmp}/kubelab-schemas.XXXXXX")"
trap 'rm -fr -- "${schema_directory:?}"' EXIT
find "${manifest_directory}" -name '*.yaml' -exec \
  yq eval -N -o=json -I=0 'select(.kind == "CompositeResourceDefinition")' {} + |
  jq -c '
    .metadata.name as $name | .spec as $spec | $spec.versions[] |
    {
      path: "\($spec.group)/\($spec.names.kind | ascii_downcase)_\(.name).json",
      schema: (
        .schema.openAPIV3Schema // error("\($name) \(.name) has no openAPIV3Schema") |
        .properties.spec.properties.crossplane = {
          type: "object",
          properties: ({
            compositionRef, compositionRevisionRef, compositionRevisionSelector,
            compositionSelector, compositionUpdatePolicy, resourceRefs
          } | map_values({}))
        } |
        walk(
          if type == "object" and .type == "object" and
            (has("additionalProperties") or ."x-kubernetes-preserve-unknown-fields" | not)
          then .additionalProperties = false else . end
        ) |
        .properties += {
          apiVersion: {type: "string"},
          kind: {type: "string"},
          metadata: {type: "object"},
          status: {type: "object"}
        }
      )
    }
  ' |
  while IFS= read -r definition; do
    schema_file="${schema_directory}/$(jq -r '.path' <<<"${definition}")"
    mkdir -p "$(dirname "${schema_file}")"
    jq '.schema' <<<"${definition}" >"${schema_file}"
  done
if [[ -z "$(ls -A "${schema_directory}")" ]]; then
  echo "No CompositeResourceDefinition found in ${manifest_directory}" >&2
  exit 1
fi

# Other kinds without a published schema are not validated.
kubeconform \
  -cache "${cache_directory}" \
  -ignore-missing-schemas \
  -kubernetes-version "${kubernetes_version#v}" \
  -schema-location default \
  -schema-location "${schema_directory}/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json" \
  -schema-location "https://raw.githubusercontent.com/datreeio/CRDs-catalog/${crd_catalog_revision}/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json" \
  -skip ClusterProviderConfig,CustomResourceDefinition \
  -strict \
  -summary \
  "${manifest_directory}"
