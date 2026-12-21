# update-sdk-metadata

After an SDK release, sets `latest` in that SDK's version file:

    https://download.bugsee.com/sdk/meta/<sdk>/latest.json

The appserver, the worker and the dashboard read these files to tell customers their SDK is outdated or
unsupported. Design: `docs/superpowers/specs/2026-12-18-sdk-version-metadata-design.md` in bugsee-appserver.

What it does:

- Reads the file, sets `latest` and `updated_at`, and writes it back. Every other field is kept. A missing
  file is created.
- Never reads or writes the SDK's floors (`minimum`/`old`), which live in `floors.json` next to it. Only the
  appserver writes that file, so a release, or a compromised step, cannot change what the appserver enforces.
- Writes conditionally (`If-Match` on the ETag it read). If the file changed in between, it re-reads and
  retries, up to 5 times.
- Never lowers `latest`: a 6.x patch released after 7.0 leaves `latest` at 7.0.
- Ignores pre-releases unless `allow-prerelease: 'true'`, so a beta is not pushed to every customer as the
  version to update to.
- Writes `public-read`, `Cache-Control: no-cache`: CloudFront and browsers may keep the file but revalidate it
  (by ETag, usually a 304) before every use, so a release shows at once.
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

`iam/sdk-metadata-roles.yaml` defines one role per SDK. Each role can read and write only its own SDK's
`latest.json`, and only a job of that SDK's repository running in its `sdk-metadata` environment can assume it.
The repositories and each one's allowed branch or tags are listed once, in `iam/sdk-repos.sh`.

Setup, in this order (each script shows what it will do without `--apply` where it has that flag):

1. `iam/create-environments.sh --apply` (a GitHub admin): creates each repository's `sdk-metadata`
   environment, limited to exactly what its release runs from (the `release` branch for android, cocoa and kmp,
   tags `v*` for flutter, `main` for react-native and javascript). A repository whose release has no workflow
   yet gets the environment with nothing allowed. This must come before the roles: a job that names a missing
   environment makes GitHub create it unrestricted, and then any branch could assume the role.
   `iam/check-environments.sh` verifies it.
2. `iam/apply-roles.sh` (AWS admin of the production account, and a GitHub admin): refuses to run unless the
   check passes, deploys the stack `bugsee-sdk-metadata-roles` in us-west-2, and sets each environment's
   variable `SDK_METADATA_ROLE_ARN` to its role's ARN.
3. `iam/grant-appserver.sh` (AWS admin): lets the production appserver read and write `sdk/meta/*`.
4. `iam/seed-sdk-meta.sh --apply` (AWS admin): uploads the native `floors.json` files and the current
   `latest.json` files, leaving any existing file alone.

`iam/set-cache-control.sh --apply` (AWS admin) rewrites the headers of every file under `sdk/meta/` to
`Cache-Control: no-cache` without changing content, for files written before the writers switched from
`max-age=300`.

Staging runs in another AWS account and reads the production files too. Without access it falls back to the
built-in defaults (logged). To grant it, the production bucket policy must allow the staging appserver role
`s3:GetObject` on `arn:aws:s3:::download.bugsee.com/sdk/meta/*` and `s3:ListBucket` on the bucket, and that role's
own policy in the staging account must allow the same. Not scripted: it edits the bucket policy of a public
bucket that other services rely on.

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
- The worst a compromised step can do is write a wrong `latest` for one SDK: a wrong banner, never a
  rejected session.

## Tests

    python3 -m unittest discover -s actions/update-sdk-metadata
