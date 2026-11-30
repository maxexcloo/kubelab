#!/bin/sh
set -eu

description=Homepage
encoded_credentials=$(printf '%s:%s' "$ADMIN_USERNAME" "$ADMIN_PASSWORD" | base64)
authorization=$(printf '%s' "$encoded_credentials" | tr -d '\n')

miniflux_api() {
  endpoint=$1
  shift
  curl --config - --fail --silent --show-error --max-time 15 \
    "$@" "http://miniflux:8080/v1/$endpoint"
}

miniflux_api_keys() {
  printf 'header = "Authorization: Basic %s"\n' "$authorization" |
    miniflux_api api-keys "$@"
}

kube() {
  kubectl --kubeconfig /dev/null --cache-dir /tmp/kubectl "$@"
}

keys=$(miniflux_api_keys)
key_count=$(printf '%s' "$keys" | jq -er --arg description "$description" '
  map(select(.description == $description)) | length
')
case "$key_count" in
  0) ;;
  1)
    # Miniflux only returns the token when it creates the key.
    encoded_token=$(kube get secret miniflux-homepage-key -o 'jsonpath={.data.token}')
    if [ -z "$encoded_token" ]; then
      echo 'Miniflux already has a Homepage key, but the staged Secret has no token' >&2
      exit 1
    fi
    token=$(printf '%s' "$encoded_token" | base64 -d)
    if ! printf 'header = "X-Auth-Token: %s"\n' "$token" | miniflux_api me > /dev/null; then
      echo 'Could not validate the staged Miniflux Homepage token' >&2
      exit 1
    fi
    exit 0
    ;;
  *)
    echo 'Multiple Miniflux keys are named Homepage' >&2
    exit 1
    ;;
esac

body=$(jq -cn --arg description "$description" '{description: $description}')
key=$(miniflux_api_keys --json "$body")
if ! token=$(printf '%s' "$key" | jq -er '.token | select(type == "string" and length > 0)'); then
  echo 'Miniflux did not return a token for the new Homepage key' >&2
  exit 1
fi
patch=$(printf '%s' "$token" | jq -Rs '{stringData: {token: .}}')
printf '%s' "$patch" |
  kube patch secret miniflux-homepage-key --type merge --patch-file /dev/stdin
