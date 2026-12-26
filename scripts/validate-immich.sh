#!/usr/bin/env bash
# Resolve the external schema reference from the bundled common chart.
set -euo pipefail
cd "$(dirname "$0")/.."
release=apps/immich/release.yaml
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
version=$(yq '.spec.chart.spec.version' "$release")
yq '.spec.values' "$release" > "$work/values.yaml"
cd "$work"
helm pull oci://ghcr.io/immich-app/immich-charts/immich --version "$version" --untar
jq -e --slurpfile common immich/charts/common/values.schema.json '
  if ."$defs".common."$ref" != null and ."$defs".common."$ref" == $common[0]."$id"
  then ."$defs".common = ($common[0] | del(."$id", ."$schema"))
  else error("Recheck the Immich schema workaround before upgrading")
  end
' immich/values.schema.json > schema.json
mv schema.json immich/values.schema.json
helm template immich immich -f values.yaml > /dev/null
