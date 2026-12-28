#!/usr/bin/env bash
set -euo pipefail

# Print the entries that each cluster selects from an OpenTofu stack's YAML catalogue as
# JSON lines, substituting the variables that Flux gives the stack.
manifest_directory="${1:?Usage: render_stack_entries.sh <manifest-directory> <stack>/<catalogue>.yaml}"
stack="${2%%/*}"
catalogue="platform/automation/stacks/${2:?}"

for cluster_file in "${manifest_directory}"/clusters/*.yaml; do
  cluster="$(basename "${cluster_file}" .yaml)"
  terraform="$(
    yq eval -N -r 'select(.apiVersion == "kustomize.toolkit.fluxcd.io/v1" and .kind == "Kustomization") | .spec.path' "${cluster_file}" |
      sort -u |
      while IFS= read -r target; do
        STACK="${stack}" yq eval -N -I=0 -o=json 'select(.kind == "Terraform" and .metadata.name == strenv(STACK))' \
          "${manifest_directory}/${target#./}.yaml"
      done
  )"
  [[ -n "${terraform}" ]] || continue
  (
    while IFS=$'\t' read -r name value; do
      export "${name}=${value}"
    done < <(jq -r '.spec.vars[] | select(.value | type == "string") | [.name, .value] | @tsv' <<<"${terraform}")
    # Every list in a cluster's tfvars holds names of catalogue entries.
    selection="$(yq eval -p=hcl -o=json "$(jq -r '.spec.tfVarsFiles[0]' <<<"${terraform}")" | jq -c '[.[][]] | unique')"
    flux envsubst --strict <"${catalogue}" | yq eval -o=json |
      jq -c --arg cluster "${cluster}" --argjson selection "${selection}" \
        '. as $entries | $selection[] | {cluster: $cluster, name: ., entry: ($entries[.] // error("no catalogue entry for \(.)"))}'
  )
done
