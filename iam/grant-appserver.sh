#!/usr/bin/env bash
# Lets the production appserver read and write the SDK metadata files: it loads latest.json and floors.json
# at startup and writes them for the superuser SDK versions page. Adds the inline policy
# `sdk-metadata-files` to the role of the instance profile the production API environment runs under.
#
# Usage: AWS_PROFILE=<admin profile for 830053686311> iam/grant-appserver.sh
# Needs AWS CLI v2 credentials that may read instance profiles and put role policies. Idempotent.
set -euo pipefail

ACCOUNT=830053686311
PROFILE_NAME=${APPSERVER_INSTANCE_PROFILE:-bugsee-api-server}
BUCKET=download.bugsee.com

account=$(aws sts get-caller-identity --query Account --output text)
if [ "$account" != "$ACCOUNT" ]; then
  echo "These credentials are for account $account, not $ACCOUNT (production). Stopping." >&2
  exit 1
fi

role=$(aws iam get-instance-profile --instance-profile-name "$PROFILE_NAME" --query 'InstanceProfile.Roles[0].RoleName' --output text)
if [ -z "$role" ] || [ "$role" = "None" ]; then
  echo "Instance profile $PROFILE_NAME has no role. Stopping." >&2
  exit 1
fi
echo "Instance profile $PROFILE_NAME -> role $role"

# ListBucket has no prefix condition on purpose: S3 checks it without a prefix when it decides whether a
# missing key is a 404 or a 403, and the appserver must see a missing file as missing.
policy=$(cat <<JSON
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "SdkMetadataFiles",
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:PutObjectAcl"],
      "Resource": "arn:aws:s3:::$BUCKET/sdk/meta/*"
    },
    {
      "Sid": "MissingFileIs404",
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::$BUCKET"
    }
  ]
}
JSON
)
aws iam put-role-policy --role-name "$role" --policy-name sdk-metadata-files --policy-document "$policy"
echo "Put inline policy sdk-metadata-files on $role."
