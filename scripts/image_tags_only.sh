#!/usr/bin/env bash
set -euo pipefail

# Succeeds when the commits differ only by app image tags, which no check or Homelab probe reads.
base="${1:?Usage: image_tags_only.sh <base> <head>}"
head="${2:?Usage: image_tags_only.sh <base> <head>}"

files="$(git diff --name-only --no-renames "${base}" "${head}")"
changes="$(git diff --no-color --no-ext-diff --no-renames --unified=0 "${base}" "${head}")"

# Versions need three parts, as YAML reads shorter ones as numbers.
digest='@sha256:[0-9a-f]{64}'
tag="(v?[0-9]+(\.[0-9]+){2,}(-[A-Za-z0-9.-]+)?(${digest})?|latest${digest})"
header='(diff --git|index|---|\+\+\+) .*'
# Each hunk replaces lines in place. BSD sed has no backreferences in extended patterns, so awk compares the ranges.
drop_in_place_hunks() {
  awk '!(/^@@ -/ && $4 == "@@" && substr($2, 2) == substr($3, 2))'
}

[[ -n "${files}" ]] &&
  ! grep -qvE '^apps/(.+/)?helm-release\.yaml$' <<<"${files}" &&
  ! grep -qvE "^(${header}|[-+] +tag: ${tag})\$" < <(drop_in_place_hunks <<<"${changes}")
