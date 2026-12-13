"""Validate cross-platform package merging and deployment without credentials."""
import hashlib
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

import publish_packages as packages


class PackagePublishingTest(unittest.TestCase):
  def bundles(self, source, changed=None, value="0.1.0-SNAPSHOT"):
    for platform in packages.release.PLATFORMS.values():
      contents = {}
      for name in packages.artifacts(value, platform):
        if name.endswith(".pom"):
          artifact = name.split("/")[-3]
          content = (f'<project xmlns="http://maven.apache.org/POM/4.0.0"><groupId>dev.elide.bemo</groupId>'
                     f'<artifactId>{artifact}</artifactId><version>{value}</version>'
                     '<packaging>jar</packaging></project>').encode()
        else:
          content = name.encode()
        contents[name] = content
      if changed:
        changed(contents, platform)
      with zipfile.ZipFile(source / f"bemo-{value}-{platform}-unsigned.zip", "w") as archive:
        for name, content in contents.items():
          archive.writestr(name, content)
          for algorithm in packages.CHECKSUMS:
            archive.writestr(f"{name}.{algorithm}", hashlib.new(algorithm, content).hexdigest() + "\n")

  def test_framework_modules_are_merged_and_deployed_for_0_4_0(self):
    modules = {"api", "ffm", "netty", "native-image", "bali", "spring", "ktor"}
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      self.bundles(root, value="0.4.0")
      output = packages.merge(root, root / "merged", "0.4.0")
      self.assertEqual({p.name for p in (output / "dev/elide/bemo").iterdir()},
                       {"bemo-" + module for module in modules})
    with patch.object(packages.subprocess, "run") as run:
      packages.deploy(Path("repository"), "0.4.0", Path("settings.xml"))
    self.assertEqual(run.call_count, 7)
    for module in ("bali", "spring", "ktor"):
      command = next(c.args[0] for c in run.call_args_list
                     if f"-Dfile=repository/dev/elide/bemo/bemo-{module}/0.4.0/bemo-{module}-0.4.0.jar" in c.args[0])
      self.assertIn("-Dclassifiers=sources,javadoc", command)

  def test_historical_releases_keep_the_four_module_inventory(self):
    for value in ("0.2.0", "0.3.0"):
      self.assertEqual({name.split("/")[3] for name in packages.artifacts(value)},
                       {"bemo-api", "bemo-ffm", "bemo-netty", "bemo-native-image"})

  def test_merge_retains_every_native_classifier_and_common_artifact(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      self.bundles(root)
      output = packages.merge(root, root / "merged", "0.1.0-SNAPSHOT")
      expected = set().union(*(packages.artifacts("0.1.0-SNAPSHOT", platform)
                               for platform in packages.release.PLATFORMS.values()))
      self.assertEqual({str(p.relative_to(output)) for p in output.rglob("*") if p.is_file()}, expected)

  def test_equivalent_jars_keep_original_linux_bytes_and_reject_content_changes(self):
    target = "dev/elide/bemo/bemo-api/0.4.0/bemo-api-0.4.0.jar"
    for corruption in (None, "content", "duplicate"):
      with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        originals = {}
        def change(contents, platform):
          stream = io.BytesIO()
          with zipfile.ZipFile(stream, "w") as archive:
            info = zipfile.ZipInfo("Example.class", (2026, 1, 1 if platform.startswith("linux") else 2, 0, 0, 0))
            payload = b"class bytes"
            if corruption == "content" and platform.startswith("osx"):
              payload = b"changed class"
            archive.writestr(info, payload)
            if corruption == "duplicate" and platform.startswith("osx"):
              archive.writestr(info, payload)
          contents[target] = originals[platform] = stream.getvalue()
        self.bundles(root, change, value="0.4.0")
        if corruption:
          with self.assertRaisesRegex(RuntimeError, "differ between platforms"):
            packages.merge(root, root / "merged", "0.4.0")
        else:
          output = packages.merge(root, root / "merged", "0.4.0")
          self.assertEqual((output / target).read_bytes(), originals["linux-x86_64-gnu"])

  def test_common_artifact_difference_rejects_before_output_changes(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      def change(contents, platform):
        if platform == "osx-aarch64":
          name = next(n for n in contents if n.endswith("-sources.jar"))
          contents[name] = b"different sources"
      self.bundles(root, change)
      output = root / "merged"
      output.mkdir()
      sentinel = output / "existing"
      sentinel.write_text("keep")
      with self.assertRaisesRegex(RuntimeError, "differ between platforms"):
        packages.merge(root, output, "0.1.0-SNAPSHOT")
      self.assertEqual(sentinel.read_text(), "keep")

  def test_invalid_checksum_and_unexpected_paths_are_rejected(self):
    for corruption in ("checksum", "unexpected"):
      with self.subTest(corruption=corruption), tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        self.bundles(root)
        bundle = root / "bemo-0.1.0-SNAPSHOT-linux-x86_64-gnu-unsigned.zip"
        with zipfile.ZipFile(bundle) as archive:
          contents = {name: archive.read(name) for name in archive.namelist()}
        if corruption == "checksum":
          name = next(n for n in contents if n.endswith(".sha256"))
          contents[name] = b"invalid"
        else:
          contents["../outside"] = b"invalid"
        with zipfile.ZipFile(bundle, "w") as archive:
          for name, content in contents.items():
            archive.writestr(name, content)
        with self.assertRaises(RuntimeError):
          packages.merge(root, root / "merged", "0.1.0-SNAPSHOT")
        self.assertFalse((root / "merged").exists())

  def test_thinlto_variants_are_required_and_deployed(self):
    names = packages.artifacts("0.1.0-SNAPSHOT", "osx-aarch64")
    self.assertTrue(any(name.endswith("-osx-aarch64-thinlto.jar") for name in names))
    with patch.object(packages.subprocess, "run") as run:
      packages.deploy(Path("repository"), "0.1.0-SNAPSHOT", Path("settings.xml"))
    native = next(call.args[0] for call in run.call_args_list
                  if any("-Dfile=repository/dev/elide/bemo/bemo-native-image/" in arg for arg in call.args[0]))
    self.assertTrue(any("osx-aarch64-thinlto" in arg for arg in native))

  def test_deploy_attaches_sources_javadocs_and_both_native_platforms(self):
    with patch.object(packages.subprocess, "run") as run:
      packages.deploy(Path("repository"), "0.1.0-SNAPSHOT", Path("settings.xml"))
    self.assertEqual(run.call_count, 4)
    for call in run.call_args_list:
      command = call.args[0]
      classifiers = next(arg for arg in command if arg.startswith("-Dclassifiers="))
      self.assertIn("sources,javadoc", classifiers)
      if any("-Dfile=repository/dev/elide/bemo/bemo-ffm/" in arg or
             "-Dfile=repository/dev/elide/bemo/bemo-native-image/" in arg for arg in command):
        self.assertIn("linux-x86_64-gnu", classifiers)
        self.assertIn("osx-aarch64", classifiers)

  def test_publication_rejects_pr_context_and_keeps_token_out_of_settings(self):
    environment = {"GITHUB_EVENT_NAME": "pull_request", "GITHUB_REF": "refs/heads/main",
                   "GITHUB_REPOSITORY": "elide-dev/bemo", "GH_TOKEN": "private-token", "GITHUB_ACTOR": "actor"}
    with patch.dict(os.environ, environment), patch.object(packages, "deploy") as deploy:
      with self.assertRaisesRegex(RuntimeError, "verified main push"):
        packages.publish(Path("repository"), "0.1.0-SNAPSHOT")
      deploy.assert_not_called()
    environment["GITHUB_EVENT_NAME"] = "push"
    def check_settings(repository, value, settings):
      self.assertNotIn("private-token", settings.read_text())
      self.assertIn("${env.GH_TOKEN}", settings.read_text())
      self.assertEqual(settings.stat().st_mode & 0o777, 0o600)
    with patch.dict(os.environ, environment), patch.object(packages, "deploy", side_effect=check_settings), \
         patch.object(packages, "verify_remote") as verify:
      packages.publish(Path("repository"), "0.1.0-SNAPSHOT")
      verify.assert_called_once()

  def test_manual_publication_authenticates_immutable_release_before_deploy(self):
    environment = {"GITHUB_EVENT_NAME": "workflow_dispatch", "GITHUB_REF": "refs/heads/main",
                   "GITHUB_REPOSITORY": "elide-dev/bemo", "GH_TOKEN": "private-token", "GITHUB_ACTOR": "actor"}
    with tempfile.TemporaryDirectory() as directory:
      repository = Path(directory) / "maven"
      with patch.dict(os.environ, environment), \
           patch("publish_central.fetch_release") as fetch, patch.object(packages, "merge") as merge, \
           patch.object(packages, "deploy") as deploy, patch.object(packages, "verify_remote"):
        packages.publish(repository, "0.4.0")
        fetch.assert_called_once_with(repository.parent / "release", "0.4.0")
        merge.assert_called_once_with(repository.parent / "release", repository, "0.4.0")
        deploy.assert_called_once()
      with patch.dict(os.environ, environment), \
           patch("publish_central.fetch_release", side_effect=RuntimeError("invalid provenance")), \
           patch.object(packages, "deploy") as deploy:
        with self.assertRaisesRegex(RuntimeError, "invalid provenance"):
          packages.publish(repository, "0.4.0")
        deploy.assert_not_called()

  def test_snapshot_verification_resolves_timestamped_names_and_rejects_changed_bytes(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      self.bundles(root)
      output = packages.merge(root, root / "merged", "0.1.0-SNAPSHOT")
      remote = {}
      for module in packages.modules("0.1.0-SNAPSHOT"):
        artifact = f"bemo-{module}"
        path = f"dev/elide/bemo/{artifact}/0.1.0-SNAPSHOT"
        entries = []
        for file in (output / path).iterdir():
          classifier = file.stem[len(f"{artifact}-0.1.0-SNAPSHOT"):].removeprefix("-")
          suffix = f"-{classifier}" if classifier else ""
          name = f"{artifact}-0.1.0-20261006.000000-1{suffix}{file.suffix}"
          remote[f"{packages.REGISTRY}/{path}/{name}"] = file.read_bytes()
          entries.append(f'<snapshotVersion><extension>{file.suffix[1:]}</extension>'
                         f'<classifier>{classifier}</classifier><value>0.1.0-20261006.000000-1</value></snapshotVersion>')
        remote[f"{packages.REGISTRY}/{path}/maven-metadata.xml"] = (
            '<metadata><versioning><snapshotVersions>' + ''.join(entries) +
            '</snapshotVersions></versioning></metadata>').encode()
      with patch.object(packages, "read_remote", side_effect=lambda url, headers: remote[url]):
        packages.verify_remote(output, "0.1.0-SNAPSHOT", {})
        for url in list(remote):
          if not url.endswith("maven-metadata.xml"):
            continue
          metadata = packages.ET.fromstring(remote[url])
          versioning = metadata.find("versioning")
          snapshot = packages.ET.SubElement(versioning, "snapshot")
          packages.ET.SubElement(snapshot, "timestamp").text = "20261006.000000"
          packages.ET.SubElement(snapshot, "buildNumber").text = "1"
          entries = versioning.find("snapshotVersions")
          for entry in list(entries):
            if entry.findtext("classifier") in packages.release.PLATFORMS.values():
              entries.remove(entry)
          remote[url] = packages.ET.tostring(metadata)
        packages.verify_remote(output, "0.1.0-SNAPSHOT", {})
        jar = next(url for url in remote if url.endswith(".jar"))
        remote[jar] = b"changed"
        with self.assertRaisesRegex(RuntimeError, "differs from verified staging"):
          packages.verify_remote(output, "0.1.0-SNAPSHOT", {})

  def test_existing_release_version_is_not_republished_from_later_main_commits(self):
    with tempfile.TemporaryDirectory() as directory:
      output = Path(directory) / "output"
      with patch.object(packages.build, "VERSION", "0.2.0"), \
           patch.object(packages.release, "release_tag", return_value="v0.2.0"), \
           patch.object(packages.release, "gh", return_value='[{"ref":"refs/tags/v0.2.0","object":{"type":"commit","sha":"released"}}]'), \
           patch.dict(os.environ, {"GITHUB_REPOSITORY": "elide-dev/bemo", "GITHUB_SHA": "later",
                                   "GITHUB_OUTPUT": str(output)}):
        packages.select()
      self.assertEqual(output.read_text(), "publish=false\n")

  def test_untagged_or_prefix_only_release_version_is_not_published(self):
    for refs in ("[]", '[{"ref":"refs/tags/v0.2.0-rc","object":{"type":"commit","sha":"tested"}}]'):
      with self.subTest(refs=refs), tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "output"
        with patch.object(packages.build, "VERSION", "0.2.0"), \
             patch.object(packages.release, "release_tag", return_value="v0.2.0"), \
             patch.object(packages.release, "gh", return_value=refs), \
             patch.dict(os.environ, {"GITHUB_REPOSITORY": "elide-dev/bemo", "GITHUB_SHA": "tested",
                                     "GITHUB_OUTPUT": str(output)}):
          packages.select()
        self.assertEqual(output.read_text(), "publish=false\n")

  def test_tagged_release_revision_is_published(self):
    with tempfile.TemporaryDirectory() as directory:
      output = Path(directory) / "output"
      with patch.object(packages.build, "VERSION", "0.2.0"), \
           patch.object(packages.release, "release_tag", return_value="v0.2.0"), \
           patch.object(packages.release, "gh", side_effect=[
               '[{"ref":"refs/tags/v0.2.0","object":{"type":"tag","sha":"annotated"}}]',
               '{"object":{"type":"commit","sha":"tested"}}']), \
           patch.dict(os.environ, {"GITHUB_REPOSITORY": "elide-dev/bemo", "GITHUB_SHA": "tested",
                                   "GITHUB_OUTPUT": str(output)}):
        packages.select()
      self.assertEqual(output.read_text(), "publish=true\n")


if __name__ == "__main__":
  unittest.main()
