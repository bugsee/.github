#!/usr/bin/env bash
# Checks the `sdk-metadata` environment of every SDK repository before the roles in
# sdk-metadata-roles.yaml are applied, and after any change to those environments.
#
# The roles trust any job running in a repository's `sdk-metadata` environment. A job that names an
# environment which does not exist makes GitHub create it with no restrictions, so until each environment
# exists and is limited to the branch or tags the release runs from, anyone who can push a branch could
# assume that SDK's role. Nothing inside a workflow can enforce this: the pusher of a branch also controls
# that branch's workflow files. Only the environment's deployment rule can.
#
# Needs `gh` signed in with read access to the repositories' environments (repository admin).
# Exit status: 0 when every repository passes, 1 otherwise.
set -euo pipefail

ORG=bugsee
ENVIRONMENT=sdk-metadata

# repository  expected deployment rule ("<type>:<pattern>", comma-separated), or "-" while the release has
# no workflow yet: then the environment must exist, limited to selected branches and tags, with none listed,
# so no run can enter it. Give such a repository its rule here when its release workflow lands.
#
# An allowed branch should also be protected: an environment limited to an unprotected branch admits anyone
# who can push to that branch. That is only a warning, because some private repositories are on a plan without
# branch protection; there the same people can already run the repository's publish workflow.
EXPECTED=(
  "bugsee-android branch:release"
  "bugsee-cocoa branch:release"
  "bugsee-kotlin-multiplatform branch:release"
  "bugsee-flutter tag:v*"
  "bugsee-react-native branch:main"
  "bugsee-javascript branch:main"
  "bugsee-rust -"
  "bugsee-unity -"
  "bugsee-capacitor -"
  "bugsee-cordova -"
  "bugsee-dotnet -"
)

failed=0
for line in "${EXPECTED[@]}"; do
  read -r repo expected <<<"$line"
  if ! env_json=$(gh api "repos/$ORG/$repo/environments/$ENVIRONMENT" 2>/dev/null); then
    echo "FAIL $repo: no '$ENVIRONMENT' environment"
    failed=1
    continue
  fi
  custom=$(jq -r '.deployment_branch_policy.custom_branch_policies // false' <<<"$env_json")
  if [ "$custom" != "true" ]; then
    echo "FAIL $repo: '$ENVIRONMENT' is not limited to selected branches and tags"
    failed=1
    continue
  fi
  actual=$(gh api --paginate "repos/$ORG/$repo/environments/$ENVIRONMENT/deployment-branch-policies" \
    --jq '.branch_policies[] | "\(.type // "branch"):\(.name)"' | sort | paste -sd, -)
  if [ "$expected" = "-" ]; then
    if [ -n "$actual" ]; then
      echo "FAIL $repo: '$ENVIRONMENT' allows $actual; it must allow nothing until the release has a workflow"
      failed=1
    else
      echo "ok   $repo: locked (no branch or tag allowed)"
    fi
    continue
  fi
  if [ "$actual" != "$(tr ',' '\n' <<<"$expected" | sort | paste -sd, -)" ]; then
    echo "FAIL $repo: '$ENVIRONMENT' allows ${actual:-nothing}, expected $expected"
    failed=1
    continue
  fi
  unprotected=""
  for rule in ${actual//,/ }; do
    if [ "${rule%%:*}" = "branch" ]; then
      branch=${rule#branch:}
      if [ "$(gh api "repos/$ORG/$repo/branches/$branch" --jq .protected 2>/dev/null)" != "true" ]; then
        unprotected="$unprotected $branch"
      fi
    fi
  done
  if [ -n "$unprotected" ]; then
    echo "WARN $repo: allowed branch(es)$unprotected not protected; anyone who can push there can assume the role"
  fi
  role="SDK_METADATA_ROLE_ARN not set"
  if value=$(gh api "repos/$ORG/$repo/environments/$ENVIRONMENT/variables/SDK_METADATA_ROLE_ARN" --jq .value 2>/dev/null); then
    role="role $value"
  fi
  echo "ok   $repo: $actual, $role"
done
exit "$failed"
