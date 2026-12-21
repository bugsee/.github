# update-sdk-metadata

After an SDK release, sets `latest` in that SDK's version file:

    https://download.bugsee.com/sdk/meta/<sdk>/versions.json

The appserver, the worker and the dashboard read these files to tell customers their SDK is outdated or
unsupported. Design: `docs/superpowers/specs/2026-12-18-sdk-version-metadata-design.md` in bugsee-appserver.

What it does:

- Reads the file, sets `latest` and `updated_at`, and writes it back. Every other field (`minimum`, `old`,
  `runtimes`, anything newer) is kept: those are edited by superusers in the dashboard.
- Writes conditionally (`If-Match` on the ETag it read). If the file changed in between, it re-reads and
  retries, up to 5 times.
- Never lowers `latest`: a 6.x patch released after 7.0 leaves `latest` at 7.0.
- Ignores pre-releases unless `allow-prerelease: 'true'`, so a beta is not pushed to every customer as the
  version to update to.
- A native family file (`android`, `ios`, `javascript`, `rust`) must already exist, because its floors
  cannot be invented here. A wrapper file holds only `latest` and is created on first use.
- Writes `public-read`, `Cache-Control: max-age=300`: a release shows within about five minutes.
- Without `role-to-assume` it fails, so a release whose metadata was not updated is visible. A repository
  that adopts the step before its role exists can pass `allow-missing-role: 'true'` to get a warning
  instead; remove it once the role is set up.
- Rejects a version with build metadata (`7.3.0+42`): the appserver and the dashboard ignore a file whose
  versions carry it.

## Usage

Run it in its **own job**, after the publish job, so the only credential it can see is its AWS token:

```yaml
  update-sdk-metadata:
    needs: publish
    runs-on: ubuntu-24.04
    environment: sdk-metadata
    permissions:
      id-token: write
    steps:
      - uses: bugsee/.github/actions/update-sdk-metadata@<full commit sha> # pin the sha, not a branch or tag
        with:
          sdk: android
          version: ${{ needs.publish.outputs.version }}
          role-to-assume: ${{ vars.SDK_METADATA_ROLE_ARN }}
```

## Access

`iam/sdk-metadata-roles.yaml` defines one role per SDK. Each role can read and write only its own SDK's file,
and only a job of that SDK's repository running in its `sdk-metadata` environment can assume it. Per repository:

1. **First**, create the environment `sdk-metadata` and restrict its deployment branches and tags to exactly
   what that repository's release runs from: the same rule as its publish environment (the `release` branch
   for android, cocoa and kmp, tags `v*` for flutter, `main` for react-native and javascript). Do this before
   the roles exist: a job that names a missing environment makes GitHub create it unrestricted, and then any
   branch could assume the role. `iam/check-environments.sh` checks every repository; it must pass. A repository whose release has no
   workflow yet gets the environment with no branch or tag allowed, so no run can enter it.
2. Apply the stack (once, for all SDKs) and take each role ARN from its outputs.
3. Set the environment's variable `SDK_METADATA_ROLE_ARN` to the ARN.
4. Seed each native family file (`android`, `ios`, `javascript`, `rust`) before its first release, in the
   dashboard or by hand with `--acl public-read --content-type application/json`.

Each role may list the bucket (`s3:ListBucket` without a prefix condition) so that a missing file reads as
404, not 403: S3 checks list permission without a prefix when it decides which to answer, so a
prefix-limited grant would turn every missing wrapper file into an access error.

Why it is safe to keep this action in a public repository:

- Forks cannot use the roles: the trust names the repository's numeric id, and fork pull requests get no OIDC
  token.
- A branch pushed to an SDK repository cannot enter the `sdk-metadata` environment, because the environment
  only accepts the branch or tags the release runs from. This is the only control that holds against someone
  who can push: whoever pushes a branch also controls the workflow files on it, so no check inside a workflow
  or this action could stop them. Hence step 1 above, and `iam/check-environments.sh`.
- Callers pin this action by commit SHA, so a change here reaches an SDK only through a reviewed PR that moves
  the pin.
- The worst a compromised step can do is write a wrong version file for one SDK.

## Tests

    python3 -m unittest discover -s actions/update-sdk-metadata
