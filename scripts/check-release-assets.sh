#!/usr/bin/env bash
# Check that the GitHub Release of a tag has the assets RELEASING.md step 3 attaches:
# install.sh (the site https://biblitide.storydrift.dev/install.sh redirects to
# releases/download/<latest tag>/install.sh, so a release without it breaks the installer)
# and openapi.json (docs/api/openapi.json, the release's /api/v1 contract).
# Each asset must be the same bytes as the file in the tag.
#
# Usage: scripts/check-release-assets.sh vX.Y.Z
# Needs `gh` (authenticated) and the tag in the local git repository.
# Env: TREE_REF (default: the tag) is the git ref the assets are compared with;
#      ATTEMPTS (default 1) / WAIT_SECONDS (default 20) retry while assets are still missing.
set -euo pipefail

tag="${1:-}"
if [[ -z "$tag" ]]; then
  echo "usage: $0 vX.Y.Z" >&2
  exit 2
fi
tree_ref="${TREE_REF:-$tag}"
attempts="${ATTEMPTS:-1}"
wait_seconds="${WAIT_SECONDS:-20}"

# "<asset name>:<path in the tag>"
expected=("install.sh:install.sh" "openapi.json:docs/api/openapi.json")

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT

missing=()
for ((i = 1; i <= attempts; i++)); do
  # one "<id> <name>" line per asset
  gh api "repos/{owner}/{repo}/releases/tags/$tag" --jq '.assets[] | "\(.id) \(.name)"' > "$tmp/assets"
  missing=()
  for pair in "${expected[@]}"; do
    name="${pair%%:*}"
    awk -v n="$name" '$2 == n {found=1} END {exit !found}' "$tmp/assets" || missing+=("$name")
  done
  if ((${#missing[@]} == 0)); then
    break
  fi
  if ((i < attempts)); then
    echo "release $tag is missing: ${missing[*]} (attempt $i/$attempts, retrying in ${wait_seconds}s)"
    sleep "$wait_seconds"
  fi
done

if ((${#missing[@]} > 0)); then
  echo "::error::release $tag is missing assets: ${missing[*]}. Attach them (RELEASING.md step 3): gh release upload $tag install.sh docs/api/openapi.json"
  exit 1
fi

status=0
for pair in "${expected[@]}"; do
  name="${pair%%:*}"
  path="${pair#*:}"
  id="$(awk -v n="$name" '$2 == n {print $1; exit}' "$tmp/assets")"
  gh api -H "Accept: application/octet-stream" "repos/{owner}/{repo}/releases/assets/$id" > "$tmp/asset"
  git show "$tree_ref:$path" > "$tmp/tree"
  if cmp -s "$tmp/asset" "$tmp/tree"; then
    echo "ok: $name matches $path in $tree_ref"
  else
    echo "::error::release $tag asset $name differs from $path in $tree_ref. Replace it: gh release upload $tag $path --clobber"
    status=1
  fi
done
exit "$status"
