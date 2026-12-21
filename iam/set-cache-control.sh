#!/usr/bin/env bash
# Rewrites the headers of every object under s3://download.bugsee.com/sdk/meta/ in place to
# `Cache-Control: no-cache`, `Content-Type: application/json`, ACL public-read, without changing content.
# For files written before the writers switched from `max-age=300` to `no-cache`. Each copy is conditional on
# the ETag just listed, so a concurrent write is never overwritten (that object is reported; re-run).
#
# Usage: AWS_PROFILE=<admin profile for 830053686311> iam/set-cache-control.sh           # list what would change
#        AWS_PROFILE=<admin profile for 830053686311> iam/set-cache-control.sh --apply   # change it
set -euo pipefail

ACCOUNT=830053686311
BUCKET=download.bugsee.com
CACHE_CONTROL=no-cache

apply=false
[ "${1:-}" = "--apply" ] && apply=true

account=$(aws sts get-caller-identity --query Account --output text)
if [ "$account" != "$ACCOUNT" ]; then
  echo "These credentials are for account $account, not $ACCOUNT (production). Stopping." >&2
  exit 1
fi

failed=0
while read -r key; do
  [ -n "$key" ] || continue
  head=$(aws s3api head-object --bucket "$BUCKET" --key "$key" --query '[CacheControl,ETag]' --output text)
  current=${head%%$'\t'*}
  etag=${head#*$'\t'}
  if [ "$current" = "$CACHE_CONTROL" ]; then
    echo "ok      $key"
    continue
  fi
  if ! $apply; then
    echo "change  $key ($current -> $CACHE_CONTROL)"
    continue
  fi
  if aws s3api copy-object --bucket "$BUCKET" --key "$key" --copy-source "$BUCKET/$key" \
    --copy-source-if-match "$etag" --metadata-directive REPLACE \
    --cache-control "$CACHE_CONTROL" --content-type application/json --acl public-read >/dev/null; then
    echo "changed $key"
  else
    echo "FAILED  $key (changed meanwhile? re-run)" >&2
    failed=1
  fi
done < <(aws s3api list-objects-v2 --bucket "$BUCKET" --prefix sdk/meta/ --query 'Contents[].Key' --output text | tr '\t' '\n' | grep -v '^None$')

$apply || { echo; echo "Dry run. Re-run with --apply to change them."; }
exit "$failed"
