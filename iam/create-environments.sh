#!/usr/bin/env bash
# Creates (or corrects) the `sdk-metadata` environment in every SDK repository, limited to exactly the
# branch or tags that repository's release runs from (iam/sdk-repos.sh). A repository whose release has
# no workflow yet gets the environment with nothing allowed, so no run can enter it.
#
# Run this BEFORE apply-roles.sh: a job that names a missing environment makes GitHub create it with no
# restrictions, and the roles trust any job in that environment.
#
# Usage: iam/create-environments.sh           # show what would change
#        iam/create-environments.sh --apply   # change it
# Needs `gh` signed in as an admin of the SDK repositories. Idempotent.
set -euo pipefail

# shellcheck source=iam/sdk-repos.sh
. "$(dirname "$0")/sdk-repos.sh"

apply=false
[ "${1:-}" = "--apply" ] && apply=true

run() {
  if $apply; then
    "$@" >/dev/null
  else
    echo "  would run: $*"
  fi
}

for line in "${SDK_REPOS[@]}"; do
  read -r repo _ rule <<<"$line"
  echo "== $ORG/$repo"
  base="repos/$ORG/$repo/environments/$ENVIRONMENT"

  # Creates the environment if missing; always (re)sets "selected branches and tags".
  run gh api -X PUT "$base" --input - <<<'{"deployment_branch_policy":{"protected_branches":false,"custom_branch_policies":true}}'

  want=()
  if [ "$rule" != "-" ]; then
    IFS=',' read -r -a want <<<"$rule"
  fi

  have=()
  if gh api "$base" >/dev/null 2>&1; then
    while IFS= read -r policy; do
      [ -n "$policy" ] && have+=("$policy")
    done < <(gh api --paginate "$base/deployment-branch-policies" \
      --jq '.branch_policies[] | "\(.id) \(.type // "branch"):\(.name)"')
  fi

  # Remove anything not in the rule.
  for entry in ${have[@]+"${have[@]}"}; do
    id=${entry%% *}
    policy=${entry#* }
    keep=false
    for w in ${want[@]+"${want[@]}"}; do
      [ "$w" = "$policy" ] && keep=true
    done
    if ! $keep; then
      echo "  remove $policy"
      run gh api -X DELETE "$base/deployment-branch-policies/$id"
    fi
  done

  # Add what is missing.
  for w in ${want[@]+"${want[@]}"}; do
    present=false
    for entry in ${have[@]+"${have[@]}"}; do
      [ "${entry#* }" = "$w" ] && present=true
    done
    if ! $present; then
      echo "  allow $w"
      run gh api -X POST "$base/deployment-branch-policies" -f "name=${w#*:}" -f "type=${w%%:*}"
    fi
  done
  if [ ${#want[@]} -eq 0 ]; then
    echo "  locked: nothing allowed until this repository's release has a workflow"
  fi
done

if $apply; then
  echo
  "$(dirname "$0")/check-environments.sh"
else
  echo
  echo "Dry run. Re-run with --apply to make these changes."
fi
