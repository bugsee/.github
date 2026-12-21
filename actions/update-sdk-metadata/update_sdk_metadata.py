#!/usr/bin/env python3
"""Set `latest` in an SDK's version file on download.bugsee.com after a release.

Reads s3://<bucket>/sdk/meta/<sdk>/versions.json, sets `latest` and `updated_at`,
and writes it back with a conditional write (If-Match on the ETag it read), so a
concurrent edit (a superuser in the dashboard) is never overwritten: on a
precondition failure it re-reads and tries again. Every other field is kept.

It never lowers `latest`, and by default a pre-release does not change it.
A native family file (android, ios, javascript, rust) must already exist,
because its floors (`minimum`/`old`) cannot be invented here; a wrapper file
holds only `latest` and is created on first use.

Needs only python3 (stdlib) and the AWS CLI v2, both on GitHub-hosted runners.
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import tempfile

NATIVE = ("android", "ios", "javascript", "rust")
WRAPPERS = ("flutter", "react_native", "kmp", "unity", "capacitor", "cordova", "dotnet")
SCHEMA = 1
ATTEMPTS = 5

# semver.org's recommended pattern: no leading `v`, no leading zeros.
SEMVER = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$",
    re.ASCII,  # \d must not match non-ASCII digits such as "١"
)


class Retry(Exception):
    """The file changed between read and write."""


def parse(version):
    m = SEMVER.match(version) if isinstance(version, str) else None
    if not m:
        return None
    major, minor, patch, pre = m.group(1), m.group(2), m.group(3), m.group(4)
    return (int(major), int(minor), int(patch)), pre.split(".") if pre else []


def compare(a, b):
    """semver precedence of two valid versions: -1, 0 or 1 (build metadata ignored)."""
    (core_a, pre_a), (core_b, pre_b) = parse(a), parse(b)
    if core_a != core_b:
        return -1 if core_a < core_b else 1
    if not pre_a or not pre_b:
        # a release ranks above its pre-releases
        return (len(pre_b) > 0) - (len(pre_a) > 0)
    for x, y in zip(pre_a, pre_b):
        if x == y:
            continue
        xn, yn = x.isdigit(), y.isdigit()
        if xn and yn:
            return -1 if int(x) < int(y) else 1
        if xn != yn:
            return -1 if xn else 1  # numeric identifiers rank lower
        return -1 if x < y else 1
    return (len(pre_a) > len(pre_b)) - (len(pre_a) < len(pre_b))


def missing(stderr):
    return "NoSuchKey" in stderr or "(404)" in stderr


def aws(*args):
    return subprocess.run(["aws", *args], capture_output=True, text=True)


def read(bucket, key, workdir):
    """(document, etag), or (None, None) if the file does not exist."""
    out = os.path.join(workdir, "current.json")
    r = aws("s3api", "get-object", "--bucket", bucket, "--key", key, out)
    if r.returncode != 0:
        if missing(r.stderr):
            return None, None
        hint = ""
        if "AccessDenied" in r.stderr or "(403)" in r.stderr:
            hint = (" S3 answers 403, not 404, for a missing file when the role lacks s3:ListBucket on the bucket:"
                    " check the role in iam/sdk-metadata-roles.yaml.")
        sys.exit(f"::error::Reading s3://{bucket}/{key} failed: {r.stderr.strip()}{hint}")
    etag = json.loads(r.stdout)["ETag"]
    with open(out, encoding="utf-8") as f:
        try:
            return json.load(f), etag
        except ValueError as e:
            sys.exit(f"::error::s3://{bucket}/{key} is not valid JSON ({e}); fix it in the dashboard first.")


def write(bucket, key, doc, etag, workdir):
    body = os.path.join(workdir, "next.json")
    with open(body, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2)
        f.write("\n")
    condition = ["--if-match", etag] if etag else ["--if-none-match", "*"]
    r = aws(
        "s3api", "put-object", "--bucket", bucket, "--key", key, "--body", body,
        "--content-type", "application/json", "--cache-control", "max-age=300",
        "--acl", "public-read", *condition,
    )
    if r.returncode != 0:
        if "PreconditionFailed" in r.stderr or "ConditionalRequestConflict" in r.stderr:
            raise Retry()
        if etag and missing(r.stderr):
            raise Retry()  # deleted since it was read: the next attempt sees it missing
        sys.exit(f"::error::Writing s3://{bucket}/{key} failed: {r.stderr.strip()}")


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def update(sdk, version, bucket, workdir):
    """Returns a one-line description of what happened."""
    key = f"sdk/meta/{sdk}/versions.json"
    doc, etag = read(bucket, key, workdir)

    if doc is None:
        if sdk in NATIVE:
            sys.exit(
                f"::error::s3://{bucket}/{key} does not exist. A native family file carries floors this step "
                "cannot invent: seed it first, in the dashboard's superuser SDK versions page (once the appserver "
                "that serves it is deployed) or by hand with `aws s3 cp versions.json s3://<bucket>/<key> "
                "--acl public-read --content-type application/json --cache-control max-age=300`."
            )
        doc = {"schema": SCHEMA, "sdk": sdk, "latest": version, "updated_at": now()}
        write(bucket, key, doc, None, workdir)
        return f"created {key} with latest {version}"

    # bool is an int in Python, so `true == 1`: reject it explicitly
    schema = doc.get("schema") if isinstance(doc, dict) else None
    if not isinstance(doc, dict) or isinstance(schema, bool) or schema != SCHEMA or doc.get("sdk") != sdk:
        sys.exit(f"::error::s3://{bucket}/{key} is not a schema {SCHEMA} file for '{sdk}'; leaving it alone.")

    current = doc.get("latest")
    if parse(current) and compare(version, current) <= 0:
        return f"latest stays {current}: {version} is not newer"

    doc["latest"] = version
    doc["updated_at"] = now()
    write(bucket, key, doc, etag, workdir)
    return f"latest {current} -> {version}"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--sdk", required=True, choices=NATIVE + WRAPPERS)
    p.add_argument("--version", required=True)
    p.add_argument("--bucket", default="download.bugsee.com")
    p.add_argument("--allow-prerelease", default="false", choices=("true", "false"))
    a = p.parse_args(argv)

    version = a.version.strip()
    if version.startswith("v") and parse(version[1:]):
        version = version[1:]  # accept a tag name
    parsed = parse(version)
    if not parsed:
        sys.exit(f"::error::'{a.version}' is not a semver version (x.y.z[-pre]).")
    if "+" in version:
        # The appserver and the dashboard reject a file whose versions carry build metadata.
        sys.exit(f"::error::'{a.version}' has build metadata (+...); release versions are x.y.z[-pre].")
    if parsed[1] and a.allow_prerelease != "true":
        print(f"::notice::{version} is a pre-release; latest is not changed (allow-prerelease: false).")
        return 0

    with tempfile.TemporaryDirectory() as workdir:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                result = update(a.sdk, version, a.bucket, workdir)
            except Retry:
                print(f"The file changed while it was being updated; retrying ({attempt}/{ATTEMPTS}).")
                continue
            print(f"::notice::{a.sdk}: {result}")
            summary = os.environ.get("GITHUB_STEP_SUMMARY")
            if summary:
                with open(summary, "a", encoding="utf-8") as f:
                    f.write(f"### SDK version metadata\n\n{a.sdk}: {result}\n\n"
                            f"https://{a.bucket}/sdk/meta/{a.sdk}/versions.json\n")
            return 0
    sys.exit(f"::error::Gave up after {ATTEMPTS} attempts: the file kept changing.")


if __name__ == "__main__":
    sys.exit(main())
