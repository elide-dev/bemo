"""Exercise release publication and rejection paths without credentials or network requests."""
import os
import json
import hashlib
from pathlib import Path
import tempfile
import subprocess
import unittest
from unittest.mock import patch

import release


def signed_names():
  payload = release.expected_assets("0.1.0") | {"SHA256SUMS"}
  return payload | {name + suffix for name in payload for suffix in (".sigstore.json", ".asc")} | {"release-key.asc"}


class ReleaseSafetyTest(unittest.TestCase):
  def test_find_release_includes_drafts_on_later_pages(self):
    draft = {"id": 123, "tag_name": "v0.1.0", "draft": True}
    with patch.object(release, "gh", return_value=json.dumps([
        [{"id": 122, "tag_name": "v0.0.9", "draft": False}], [draft]])):
      self.assertEqual(release.find_release("elide-dev/bemo", "v0.1.0"), draft)
      self.assertIsNone(release.find_release("elide-dev/bemo", "v0.2.0"))

  def test_find_release_propagates_api_failures(self):
    with patch.object(release, "gh", side_effect=subprocess.CalledProcessError(1, "gh")):
      with self.assertRaises(subprocess.CalledProcessError):
        release.find_release("elide-dev/bemo", "v0.1.0")

  def test_check_binds_release_to_tested_commit_and_version(self):
    cases = (("v0.1.0", "tested", "0.1.0", None),
             ("v0.1.0", "later", "0.1.0", "tested commit"),
             ("v0.2.0", "tested", "0.1.0", "disagree"),
             ("v0.1.0", "tested", "0.1.0-SNAPSHOT", "disagree"))
    for tag, sha, value, error in cases:
      with self.subTest(tag=tag, sha=sha, value=value), \
           patch.dict(os.environ, {"RELEASE_TAG": tag, "RELEASE_SHA": sha, "GITHUB_SHA": "tested"}), \
           patch.object(release, "version", return_value=value), patch.object(release, "gh") as gh:
        if error:
          with self.assertRaisesRegex(RuntimeError, error):
            release.check()
        else:
          release.check()
        gh.assert_not_called()

  def test_stage_requires_every_platform_and_provenance(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      (root / "build/release-input").mkdir(parents=True)
      with patch.object(release, "ROOT", root), patch.object(release, "version", return_value="0.1.0"), \
           patch.object(release, "gh") as gh:
        with self.assertRaisesRegex(RuntimeError, "platform release evidence"):
          release.stage()
        gh.assert_not_called()

  def test_attach_and_publish_require_complete_signatures(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      (root / "build/release-assets").mkdir(parents=True)
      with patch.object(release, "ROOT", root), patch.object(release, "version", return_value="0.1.0"), \
           patch.dict(os.environ, {"GITHUB_REPOSITORY": "elide-dev/bemo", "RELEASE_TAG": "v0.1.0"}), \
           patch.object(release, "gh") as gh:
        for task in (release.attach, release.publish):
          with self.assertRaisesRegex(RuntimeError, "Incomplete signed"):
            task()
        gh.assert_not_called()

  def test_stage_verifies_every_platform_before_copying(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      source = root / "build/release-input"
      source.mkdir(parents=True)
      for name in release.expected_assets("0.1.0"):
        (source / name).write_bytes(name.encode())
      with patch.object(release, "ROOT", root), patch.object(release, "version", return_value="0.1.0"), \
           patch.dict(os.environ, {"GITHUB_REPOSITORY": "elide-dev/bemo", "GITHUB_SHA": "tested"}), \
           patch.object(release, "gh", return_value="verified") as gh:
        release.stage()
        self.assertEqual(gh.call_count, len(release.PLATFORMS))
        for call in gh.call_args_list:
          self.assertIn("--source-digest", call.args)
          self.assertIn("tested", call.args)
          self.assertIn("--deny-self-hosted-runners", call.args)
        destination = root / "build/release-assets"
        for line in (destination / "SHA256SUMS").read_text().splitlines():
          digest, name = line.split("  ")
          self.assertEqual(digest, hashlib.sha256((destination / name).read_bytes()).hexdigest())

  def test_attach_rejects_uploaded_digest_mismatch(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      destination = root / "build/release-assets"
      destination.mkdir(parents=True)
      names = signed_names()
      for name in names:
        (destination / name).write_bytes(b"asset")
      replies = [json.dumps([[{"id": 123, "tag_name": "v0.1.0", "draft": True, "assets": []}]]), "uploaded",
                 json.dumps({"assets": [{"name": name, "digest": "sha256:wrong"} for name in names]})]
      with patch.object(release, "ROOT", root), patch.object(release, "version", return_value="0.1.0"), \
           patch.dict(os.environ, {"GITHUB_REPOSITORY": "elide-dev/bemo", "RELEASE_TAG": "v0.1.0"}), \
           patch.object(release, "gh", side_effect=replies) as gh:
        with self.assertRaisesRegex(RuntimeError, "digest mismatch"):
          release.attach()
        self.assertFalse(any("--draft=false" in call.args for call in gh.call_args_list))

  def test_publish_refuses_a_draft_that_differs_from_verified_bytes(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      destination = root / "build/release-assets"
      destination.mkdir(parents=True)
      names = signed_names()
      for name in names:
        (destination / name).write_bytes(b"asset")
      digest = "sha256:" + hashlib.sha256(b"asset").hexdigest()
      remote = [{"name": name, "digest": digest} for name in names] + [{"name": "extra", "digest": digest}]
      replies = [json.dumps([[{"id": 123, "tag_name": "v0.1.0", "draft": True, "assets": []}]]),
                 json.dumps({"assets": remote})]
      with patch.object(release, "ROOT", root), patch.object(release, "version", return_value="0.1.0"), \
           patch.dict(os.environ, {"GITHUB_REPOSITORY": "elide-dev/bemo", "RELEASE_TAG": "v0.1.0"}), \
           patch.object(release, "gh", side_effect=replies) as gh:
        with self.assertRaisesRegex(RuntimeError, "Unexpected remote"):
          release.publish()
        self.assertFalse(any("--draft=false" in call.args for call in gh.call_args_list))

  def test_publish_refuses_missing_or_published_releases(self):
    for releases in ([], [{"id": 123, "tag_name": "v0.1.0", "draft": False}]):
      with self.subTest(releases=releases), tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        destination = root / "build/release-assets"
        destination.mkdir(parents=True)
        for name in signed_names():
          (destination / name).write_bytes(b"asset")
        with patch.object(release, "ROOT", root), patch.object(release, "version", return_value="0.1.0"), \
             patch.dict(os.environ, {"GITHUB_REPOSITORY": "elide-dev/bemo", "RELEASE_TAG": "v0.1.0"}), \
             patch.object(release, "gh", return_value=json.dumps([releases])) as gh:
          for task in (release.attach, release.publish):
            gh.reset_mock()
            with self.assertRaisesRegex(RuntimeError, "Refusing to change"):
              task()
            gh.assert_called_once()


  def test_publish_verifies_immutable_release_without_admin_api(self):
    for immutable in (True, False, None):
      with self.subTest(immutable=immutable), tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        destination = root / "build/release-assets"
        destination.mkdir(parents=True)
        names = signed_names()
        for name in names:
          (destination / name).write_bytes(b"asset")
        digest = "sha256:" + hashlib.sha256(b"asset").hexdigest()
        replies = [json.dumps([[{"id": 123, "tag_name": "v0.1.0", "draft": True, "assets": []}]]),
                   json.dumps({"assets": [{"name": name, "digest": digest} for name in names]}),
                   "published", json.dumps({} if immutable is None else {"immutable": immutable})]
        with patch.object(release, "ROOT", root), patch.object(release, "version", return_value="0.1.0"), \
             patch.dict(os.environ, {"GITHUB_REPOSITORY": "elide-dev/bemo", "RELEASE_TAG": "v0.1.0"}), \
             patch.object(release, "gh", side_effect=replies) as gh:
          if immutable is True:
            release.publish()
          else:
            with self.assertRaisesRegex(RuntimeError, "not immutable"):
              release.publish()
          calls = [call.args for call in gh.call_args_list]
          self.assertFalse(any("immutable-releases" in arg for call in calls for arg in call))
          self.assertFalse(any("/releases/tags/" in arg for call in calls for arg in call))
          self.assertEqual(calls[0], ("api", "--paginate", "--slurp", "repos/elide-dev/bemo/releases"))
          self.assertEqual(calls[1], ("api", "repos/elide-dev/bemo/releases/123"))
          self.assertFalse(any(call[:2] == ("release", "upload") for call in calls))
          self.assertEqual(calls[-2], ("release", "edit", "v0.1.0", "--draft=false", "--repo", "elide-dev/bemo"))
          self.assertEqual(calls[-1], ("api", "repos/elide-dev/bemo/releases/123"))


if __name__ == "__main__":
  unittest.main()
