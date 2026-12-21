"""Tests for update_sdk_metadata.py against a fake `aws` CLI backed by a directory.

Run: python3 -m unittest discover -s actions/update-sdk-metadata
"""

import hashlib
import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "update_sdk_metadata.py")
sys.path.insert(0, HERE)
import update_sdk_metadata as m  # noqa: E402

# A fake `aws s3api get-object|put-object` that stores objects as files under $FAKE_S3, with S3's
# conditional-write semantics. $FAKE_S3/.race-<n> makes the n-th put fail with PreconditionFailed once
# (a concurrent writer), and $FAKE_S3/.delete-<n> deletes the object just before the n-th put; every call is
# appended to $FAKE_S3/.calls. A key under $FAKE_S3/.forbidden/ answers 403, as S3 does without s3:ListBucket.
FAKE_AWS = textwrap.dedent(
    r'''
    #!/usr/bin/env python3
    import hashlib, json, os, sys
    root = os.environ["FAKE_S3"]
    args = sys.argv[1:]
    with open(os.path.join(root, ".calls"), "a") as f:
        f.write(" ".join(args) + "\n")
    def opt(name):
        return args[args.index(name) + 1] if name in args else None
    path = os.path.join(root, opt("--bucket"), opt("--key"))
    etag = lambda b: '"%s"' % hashlib.md5(b).hexdigest()
    if args[:2] == ["s3api", "get-object"]:
        if os.path.exists(os.path.join(root, ".forbidden", opt("--key"))):
            sys.stderr.write("An error occurred (AccessDenied) when calling the GetObject operation: Access Denied\n")
            sys.exit(254)
        if not os.path.exists(path):
            sys.stderr.write("An error occurred (NoSuchKey) when calling the GetObject operation\n"); sys.exit(254)
        data = open(path, "rb").read()
        open(args[-1], "wb").write(data)
        print(json.dumps({"ETag": etag(data)})); sys.exit(0)
    if args[:2] == ["s3api", "put-object"]:
        puts = len([l for l in open(os.path.join(root, ".calls")) if "put-object" in l])
        race = os.path.join(root, ".race-%d" % puts)
        if os.path.exists(os.path.join(root, ".delete-%d" % puts)) and os.path.exists(path):
            os.remove(path)
        exists = os.path.exists(path)
        if opt("--if-match") and not exists:
            # real S3: If-Match on a key that does not exist is a 404, not a 412
            sys.stderr.write("An error occurred (NoSuchKey) when calling the PutObject operation\n"); sys.exit(254)
        if os.path.exists(race) or (opt("--if-none-match") == "*" and exists) or (
            opt("--if-match") and (not exists or etag(open(path, "rb").read()) != opt("--if-match"))
        ):
            sys.stderr.write("An error occurred (PreconditionFailed) when calling the PutObject operation\n")
            sys.exit(254)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "wb").write(open(opt("--body"), "rb").read())
        print(json.dumps({"ETag": etag(open(path, "rb").read())})); sys.exit(0)
    sys.exit("unexpected call: %s" % args)
    '''
).lstrip()


class CompareTest(unittest.TestCase):
    def test_semver_precedence(self):
        ordered = ["1.0.0-alpha", "1.0.0-alpha.1", "1.0.0-alpha.beta", "1.0.0-beta", "1.0.0-beta.2",
                   "1.0.0-beta.11", "1.0.0-rc.1", "1.0.0", "1.0.1", "1.10.0", "2.0.0"]
        for i, a in enumerate(ordered):
            for j, b in enumerate(ordered):
                self.assertEqual(m.compare(a, b), (i > j) - (i < j), f"{a} vs {b}")

    def test_parse_rejects_non_semver(self):
        for bad in ["1.2", "v1.2.3", "01.2.3", "1.2.3.4", "", None, 7, "1.2.3\u0661", "\u0661.0.0"]:
            self.assertIsNone(m.parse(bad), bad)


class UpdateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.bin = os.path.join(self.root, "bin")
        self.s3 = os.path.join(self.root, "s3")
        os.makedirs(self.bin)
        os.makedirs(self.s3)
        aws = os.path.join(self.bin, "aws")
        with open(aws, "w") as f:
            f.write(FAKE_AWS)
        os.chmod(aws, os.stat(aws).st_mode | stat.S_IEXEC)
        open(os.path.join(self.s3, ".calls"), "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, sdk):
        return os.path.join(self.s3, "download.bugsee.com", "sdk", "meta", sdk, "versions.json")

    def seed(self, sdk, doc):
        os.makedirs(os.path.dirname(self.path(sdk)), exist_ok=True)
        with open(self.path(sdk), "w") as f:
            json.dump(doc, f)

    def stored(self, sdk):
        with open(self.path(sdk)) as f:
            return json.load(f)

    def run_script(self, *args):
        env = dict(os.environ, PATH=self.bin + os.pathsep + os.environ["PATH"], FAKE_S3=self.s3)
        env.pop("GITHUB_STEP_SUMMARY", None)
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, env=env)

    def calls(self):
        with open(os.path.join(self.s3, ".calls")) as f:
            return f.read().splitlines()

    def test_sets_latest_and_keeps_every_other_field(self):
        self.seed("android", {"schema": 1, "sdk": "android", "latest": "7.2.0", "minimum": "1.19.11",
                              "old": "2.0.0", "updated_at": "2026-12-01T00:00:00Z", "future": {"x": 1}})
        r = self.run_script("--sdk", "android", "--version", "7.3.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = self.stored("android")
        self.assertEqual(doc["latest"], "7.3.0")
        self.assertEqual((doc["minimum"], doc["old"], doc["future"]), ("1.19.11", "2.0.0", {"x": 1}))
        self.assertNotEqual(doc["updated_at"], "2026-12-01T00:00:00Z")
        self.assertIn("latest 7.2.0 -> 7.3.0", r.stdout)

    def test_writes_public_cached_json_with_if_match(self):
        self.seed("ios", {"schema": 1, "sdk": "ios", "latest": "6.0.0", "minimum": "1.0.0", "old": "2.0.0"})
        self.run_script("--sdk", "ios", "--version", "6.1.0")
        put = [c for c in self.calls() if "put-object" in c][0]
        for part in ["--acl public-read", "--cache-control max-age=300", "--content-type application/json",
                     "--if-match", "--key sdk/meta/ios/versions.json", "--bucket download.bugsee.com"]:
            self.assertIn(part, put)

    def test_accepts_a_tag_name(self):
        self.seed("flutter", {"schema": 1, "sdk": "flutter", "latest": "9.0.3"})
        r = self.run_script("--sdk", "flutter", "--version", "v9.1.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.stored("flutter")["latest"], "9.1.0")

    def test_never_lowers_latest(self):
        self.seed("android", {"schema": 1, "sdk": "android", "latest": "7.2.0", "minimum": "1.0.0", "old": "2.0.0"})
        for older in ["6.9.9", "7.2.0"]:
            r = self.run_script("--sdk", "android", "--version", older)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("is not newer", r.stdout)
        self.assertEqual(self.stored("android")["latest"], "7.2.0")
        self.assertFalse([c for c in self.calls() if "put-object" in c])

    def test_prerelease_is_ignored_by_default(self):
        self.seed("android", {"schema": 1, "sdk": "android", "latest": "7.2.0", "minimum": "1.0.0", "old": "2.0.0"})
        r = self.run_script("--sdk", "android", "--version", "8.0.0-beta.1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pre-release", r.stdout)
        self.assertEqual(self.stored("android")["latest"], "7.2.0")
        self.assertEqual(self.calls(), [])

    def test_prerelease_allowed(self):
        self.seed("javascript", {"schema": 1, "sdk": "javascript", "latest": "0.1.0-beta.8",
                                 "runtimes": {"node": {"minimum": "0.0.0-0", "old": "0.1.0-beta.1"}}})
        r = self.run_script("--sdk", "javascript", "--version", "0.1.0-beta.9", "--allow-prerelease", "true")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = self.stored("javascript")
        self.assertEqual(doc["latest"], "0.1.0-beta.9")
        self.assertEqual(doc["runtimes"], {"node": {"minimum": "0.0.0-0", "old": "0.1.0-beta.1"}})

    def test_creates_a_missing_wrapper_file(self):
        r = self.run_script("--sdk", "react_native", "--version", "7.0.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        doc = self.stored("react_native")
        self.assertEqual((doc["schema"], doc["sdk"], doc["latest"]), (1, "react_native", "7.0.0"))
        self.assertEqual(set(doc), {"schema", "sdk", "latest", "updated_at"})
        self.assertIn("--if-none-match *", [c for c in self.calls() if "put-object" in c][0])

    def test_refuses_to_create_a_missing_native_file(self):
        r = self.run_script("--sdk", "rust", "--version", "1.0.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("seed it first", r.stderr)
        self.assertFalse(os.path.exists(self.path("rust")))

    def test_retries_when_the_file_changes_meanwhile(self):
        self.seed("android", {"schema": 1, "sdk": "android", "latest": "7.2.0", "minimum": "1.0.0", "old": "2.0.0"})
        open(os.path.join(self.s3, ".race-1"), "w").close()
        r = self.run_script("--sdk", "android", "--version", "7.3.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("retrying (1/5)", r.stdout)
        self.assertEqual(self.stored("android")["latest"], "7.3.0")
        self.assertEqual(len([c for c in self.calls() if "get-object" in c]), 2)

    def test_gives_up_after_five_attempts(self):
        self.seed("android", {"schema": 1, "sdk": "android", "latest": "7.2.0", "minimum": "1.0.0", "old": "2.0.0"})
        for n in range(1, 6):
            open(os.path.join(self.s3, ".race-%d" % n), "w").close()
        r = self.run_script("--sdk", "android", "--version", "7.3.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Gave up after 5 attempts", r.stderr)
        self.assertEqual(self.stored("android")["latest"], "7.2.0")

    def test_leaves_a_foreign_or_corrupt_file_alone(self):
        for schema in (2, True, "1"):
            self.seed("android", {"schema": schema, "sdk": "android", "latest": "7.2.0"})
            r = self.run_script("--sdk", "android", "--version", "7.3.0")
            self.assertNotEqual(r.returncode, 0, schema)
            self.assertIn("not a schema 1 file", r.stderr)
            self.assertEqual(self.stored("android")["latest"], "7.2.0")
        os.makedirs(os.path.dirname(self.path("ios")), exist_ok=True)
        with open(self.path("ios"), "w") as f:
            f.write("{not json")
        r = self.run_script("--sdk", "ios", "--version", "7.3.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not valid JSON", r.stderr)

    def test_retries_when_the_file_is_deleted_meanwhile(self):
        self.seed("flutter", {"schema": 1, "sdk": "flutter", "latest": "9.0.3", "extra": True})
        open(os.path.join(self.s3, ".delete-1"), "w").close()
        r = self.run_script("--sdk", "flutter", "--version", "9.1.0")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("retrying (1/5)", r.stdout)
        self.assertEqual(set(self.stored("flutter")), {"schema", "sdk", "latest", "updated_at"})
        self.assertIn("--if-none-match *", [c for c in self.calls() if "put-object" in c][-1])

    def test_a_native_file_deleted_meanwhile_is_not_recreated(self):
        self.seed("android", {"schema": 1, "sdk": "android", "latest": "7.2.0", "minimum": "1.0.0", "old": "2.0.0"})
        open(os.path.join(self.s3, ".delete-1"), "w").close()
        r = self.run_script("--sdk", "android", "--version", "7.3.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("seed it first", r.stderr)
        self.assertIn("--acl public-read", r.stderr)
        self.assertFalse(os.path.exists(self.path("android")))

    def test_explains_a_403(self):
        os.makedirs(os.path.join(self.s3, ".forbidden", "sdk", "meta", "kmp", "versions.json"))
        r = self.run_script("--sdk", "kmp", "--version", "1.0.0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("s3:ListBucket", r.stderr)
        self.assertEqual([c for c in self.calls() if "put-object" in c], [])

    def test_rejects_build_metadata(self):
        self.seed("android", {"schema": 1, "sdk": "android", "latest": "7.2.0", "minimum": "1.0.0", "old": "2.0.0"})
        r = self.run_script("--sdk", "android", "--version", "7.3.0+42")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("build metadata", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_rejects_bad_input(self):
        self.assertNotEqual(self.run_script("--sdk", "android", "--version", "7.3").returncode, 0)
        self.assertNotEqual(self.run_script("--sdk", "harmony", "--version", "7.3.0").returncode, 0)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
