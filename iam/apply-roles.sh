#!/usr/bin/env bash
# Creates or updates the per-SDK IAM roles (sdk-metadata-roles.yaml) as the CloudFormation stack
# `bugsee-sdk-metadata-roles` in the production account, then stores each role's ARN as the variable
# SDK_METADATA_ROLE_ARN of that repository's `sdk-metadata` environment.
#
# Refuses to run unless iam/check-environments.sh passes: the roles trust any job in that environment, so
# every environment must already exist and be restricted (iam/create-environments.sh --apply).
#
# Usage: AWS_PROFILE=<admin profile for 830053686311> iam/apply-roles.sh
# Needs: AWS CLI v2 with credentials that may manage IAM roles and CloudFormation stacks in account
# 830053686311; `gh` signed in as an admin of the SDK repositories; jq.
set -euo pipefail

here=$(dirname "$0")
# shellcheck source=iam/sdk-repos.sh
. "$here/sdk-repos.sh"

ACCOUNT=830053686311
REGION=us-west-2
STACK=bugsee-sdk-metadata-roles
PROVIDER="arn:aws:iam::$ACCOUNT:oidc-provider/token.actions.githubusercontent.com"

account=$(aws sts get-caller-identity --query Account --output text)
if [ "$account" != "$ACCOUNT" ]; then
  echo "These credentials are for account $account, not $ACCOUNT (production). Stopping." >&2
  exit 1
fi
if ! aws iam list-open-id-connect-providers --query 'OpenIDConnectProviderList[].Arn' --output text | tr '\t' '\n' | grep -qx "$PROVIDER"; then
  echo "The GitHub OIDC provider $PROVIDER does not exist; the stack expects it. Stopping." >&2
  exit 1
fi

echo "== Checking the sdk-metadata environments"
if ! "$here/check-environments.sh"; then
  echo "Fix the environments first (iam/create-environments.sh --apply). No role was created." >&2
  exit 1
fi

echo "== Deploying $STACK"
aws cloudformation deploy \
  --region "$REGION" \
  --stack-name "$STACK" \
  --template-file "$here/sdk-metadata-roles.yaml" \
  --capabilities CAPABILITY_NAMED_IAM \
  --no-fail-on-empty-changeset

echo "== Storing the role ARNs"
# Each output's description is "SDK_METADATA_ROLE_ARN for <repository>".
aws cloudformation describe-stacks --region "$REGION" --stack-name "$STACK" \
  --query 'Stacks[0].Outputs[].[Description,OutputValue]' --output text |
  while read -r _ _ repo arn; do
    echo "$repo -> $arn"
    gh variable set SDK_METADATA_ROLE_ARN --repo "$ORG/$repo" --env "$ENVIRONMENT" --body "$arn"
  done

echo
"$here/check-environments.sh"
