#!/usr/bin/env bash
# Seeds the SDK metadata files in s3://download.bugsee.com/sdk/meta/ once, before the appserver that reads
# them is deployed:
#   - floors.json for the four native families, with the floors the appserver enforced from its config
#     (the same values as its built-in defaults, code/components/shared/sdk-versions/sdk-versions.defaults.js);
#   - latest.json with each SDK's current release, checked on its registry on 2026-12-21 (react_native, unity,
#     cordova and dotnet on 2026-12-22). A release pipeline creates a missing latest.json on its own, so an SDK
#     not listed here appears with its next release. Capacitor is not listed: it has no published release yet.
# A file that already exists is left alone (If-None-Match), so this is safe to re-run; change an existing
# file in the dashboard's superuser SDK versions page instead.
#
# Usage: AWS_PROFILE=<admin profile for 830053686311> iam/seed-sdk-meta.sh           # show the files
#        AWS_PROFILE=<admin profile for 830053686311> iam/seed-sdk-meta.sh --apply   # upload them
set -euo pipefail

ACCOUNT=830053686311
BUCKET=download.bugsee.com
NOW=$(date -u +%Y-%m-%dT%H:%M:%SZ)

apply=false
[ "${1:-}" = "--apply" ] && apply=true

if $apply; then
  account=$(aws sts get-caller-identity --query Account --output text)
  if [ "$account" != "$ACCOUNT" ]; then
    echo "These credentials are for account $account, not $ACCOUNT (production). Stopping." >&2
    exit 1
  fi
fi

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

put() { # put <sdk> <file> <json>
  local key="sdk/meta/$1/$2" body="$work/$1-$2"
  printf '%s\n' "$3" | jq . >"$body"
  if ! $apply; then
    echo "== $key"
    cat "$body"
    return
  fi
  if out=$(aws s3api put-object --bucket "$BUCKET" --key "$key" --body "$body" \
    --content-type application/json --cache-control no-cache --acl public-read \
    --if-none-match '*' 2>&1); then
    echo "created $key"
  elif grep -q PreconditionFailed <<<"$out"; then
    echo "exists  $key (left alone)"
  else
    echo "FAILED  $key: $out" >&2
    return 1
  fi
}

floors() { echo "{\"schema\":1,\"sdk\":\"$1\",\"minimum\":\"$2\",\"old\":\"$3\",\"updated_at\":\"$NOW\"}"; }
latest() { echo "{\"schema\":1,\"sdk\":\"$1\",\"latest\":\"$2\",\"updated_at\":\"$NOW\"}"; }
js_runtime='{"minimum":"0.0.0-0","old":"0.1.0-beta.1"}'

put android floors.json "$(floors android 1.19.11 2.0.0)"
put ios floors.json "$(floors ios 1.27.0 2.0.3)"
put rust floors.json "$(floors rust 0.1.0 0.1.0)"
put javascript floors.json "{\"schema\":1,\"sdk\":\"javascript\",\"runtimes\":{\"node\":$js_runtime,\"browser\":$js_runtime,\"electron\":$js_runtime,\"bun\":$js_runtime,\"deno\":$js_runtime,\"edge\":$js_runtime},\"updated_at\":\"$NOW\"}"

put android latest.json "$(latest android 7.7.0)"         # Maven Central com.bugsee:bugsee-android
put ios latest.json "$(latest ios 7.2.0)"                 # github.com/bugsee/spm tags
put javascript latest.json "$(latest javascript 0.1.0-beta.9)" # npm @bugsee/browser dist-tag latest
put rust latest.json "$(latest rust 0.1.0)"               # not published yet; the crate version
put flutter latest.json "$(latest flutter 9.0.5)"         # pub.dev bugsee_flutter
put kmp latest.json "$(latest kmp 0.2.0)"                 # Maven Central com.bugsee:bugsee-kotlin-multiplatform
put react_native latest.json "$(latest react_native 6.0.5)" # npm react-native-bugsee dist-tag latest
put unity latest.json "$(latest unity 7.0.0-beta.4)"      # UPM git tags of github.com/bugsee/bugsee-unity
put cordova latest.json "$(latest cordova 7.0.1)"         # npm com.bugsee.cordova-plugin dist-tag latest
put dotnet latest.json "$(latest dotnet 6.0.3)"           # NuGet Bugsee

$apply || { echo; echo "Dry run. Re-run with --apply to upload."; }
