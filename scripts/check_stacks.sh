#!/usr/bin/env bash
set -euo pipefail

# Validate each OpenTofu stack and plan it for every cluster with mocked providers.
stacks_directory="platform/automation/stacks"
temporary_directory="$(mktemp -d "${TMPDIR:-/tmp}/kubelab-stacks.XXXXXX")"
trap 'rm -fr -- "${temporary_directory:?}"' EXIT

export TF_IN_AUTOMATION=true
export TF_PLUGIN_CACHE_DIR="${XDG_CACHE_HOME:-${HOME}/.cache}/kubelab/opentofu"
mkdir -p "${TF_PLUGIN_CACHE_DIR}"

tofu fmt -check -diff -recursive "${stacks_directory}"
tofu fmt -check -diff -recursive clusters

check_stack() {
  local stack="$1" variables
  export TF_DATA_DIR="${temporary_directory}/${stack}"
  tofu -chdir="${stacks_directory}/${stack}" init -backend=false -input=false -lockfile=readonly -no-color >/dev/null
  tofu -chdir="${stacks_directory}/${stack}" validate -no-color
  for variables in "${PWD}"/clusters/*/automation/"${stack}.tfvars"; do
    tofu -chdir="${stacks_directory}/${stack}" test -no-color -var-file="${variables}"
  done
}

declare -A checks
for directory in "${stacks_directory}"/*/; do
  stack="$(basename "${directory}")"
  check_stack "${stack}" >"${temporary_directory}/${stack}.log" 2>&1 &
  checks["${stack}"]=$!
done

status=0
for stack in "${!checks[@]}"; do
  if wait "${checks[${stack}]}"; then
    echo "${stack}: passed"
  else
    status=1
    echo "${stack}: failed" >&2
    cat "${temporary_directory}/${stack}.log" >&2
  fi
done
exit "${status}"
