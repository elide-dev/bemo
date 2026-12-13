#!/usr/bin/env python3
"""Release tested artifacts from this workflow run; never rebuild or publish to Central."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
PLATFORMS = {"ubuntu-24.04": "linux-x86_64-gnu", "macos-15": "osx-aarch64"}


def gh(*args):
  return subprocess.check_output(["gh", *args], text=True).strip()


def version():
  return (ROOT / ".version").read_text().strip()


def release_tag():
  value = version()
  return "v" + value if re.fullmatch(r"\d+\.\d+\.\d+", value) else None


def find_release(repo, tag):
  # The by-tag endpoint only returns published releases. Listing also includes
  # drafts, but only for a token with Contents write: GitHub hides drafts from a
  # read-only token, so only the attach and publish jobs may look them up.
  releases = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo}/releases"))
  return next((r for page in releases for r in page if r["tag_name"] == tag), None)


def check():
  """Bind Release Please's new release to this run's tested source revision."""
  tag, sha = os.environ["RELEASE_TAG"], os.environ["RELEASE_SHA"]
  if tag != release_tag():
    raise RuntimeError("Release tag and source version disagree")
  if sha != os.environ["GITHUB_SHA"]:
    raise RuntimeError("Release commit is not this run's tested commit")


def expected_assets(value):
  return {f"bemo-{value}-{platform}-unsigned.zip" for platform in PLATFORMS.values()} | {
      f"provenance-{runner}.json" for runner in PLATFORMS}


def stage():
  source = ROOT / "build/release-input"
  destination = ROOT / "build/release-assets"
  expected = expected_assets(version())
  if {p.name for p in source.iterdir()} != expected:
    raise RuntimeError("Missing or unexpected platform release evidence")
  for runner, platform in PLATFORMS.items():
    gh("attestation", "verify", str(source / f"bemo-{version()}-{platform}-unsigned.zip"),
       "--repo", os.environ["GITHUB_REPOSITORY"],
       "--bundle", str(source / f"provenance-{runner}.json"),
       "--signer-workflow", f"{os.environ['GITHUB_REPOSITORY']}/.github/workflows/job.build.yml",
       "--source-digest", os.environ["GITHUB_SHA"], "--source-ref", "refs/heads/main",
       "--deny-self-hosted-runners")
  shutil.rmtree(destination, ignore_errors=True)
  destination.mkdir(parents=True)
  for name in sorted(expected):
    shutil.copy2(source / name, destination / name)
  checksums = "".join(f"{hashlib.sha256((destination / name).read_bytes()).hexdigest()}  {name}\n"
                      for name in sorted(expected))
  (destination / "SHA256SUMS").write_text(checksums)


def signed_assets():
  payload = expected_assets(version()) | {"SHA256SUMS"}
  return payload | {name + suffix for name in payload for suffix in (".sigstore.json", ".asc")} | {"release-key.asc"}


def draft_release():
  """Return the local signed assets, the repository and the draft to change."""
  repo, tag = os.environ["GITHUB_REPOSITORY"], os.environ["RELEASE_TAG"]
  if tag != release_tag():
    raise RuntimeError("Release tag and source version disagree")
  destination = ROOT / "build/release-assets"
  if {p.name for p in destination.iterdir()} != signed_assets():
    raise RuntimeError("Incomplete signed release asset set")
  release = find_release(repo, tag)
  if release is None or not release["draft"]:
    raise RuntimeError("Refusing to change a published release")
  return destination, repo, release


def verify_remote(destination, repo, release):
  """Require the draft to hold exactly the local verified bytes."""
  release = json.loads(gh("api", f"repos/{repo}/releases/{release['id']}"))
  digests = {a["name"]: a["digest"] for a in release["assets"]}
  for name in signed_assets():
    if digests.get(name) != "sha256:" + hashlib.sha256((destination / name).read_bytes()).hexdigest():
      raise RuntimeError(f"Uploaded asset digest mismatch: {name}")
  if set(digests) != signed_assets():
    raise RuntimeError("Unexpected remote release assets")


def attach():
  destination, repo, release = draft_release()
  # Only a draft is changed: drop obsolete assets from an earlier attempt,
  # replace the rest, and confirm the uploaded digests.
  for asset in release["assets"]:
    if asset["name"] not in signed_assets():
      gh("release", "delete-asset", release["tag_name"], asset["name"], "--yes", "--repo", repo)
  gh("release", "upload", release["tag_name"], *map(str, sorted(destination.iterdir())), "--clobber", "--repo", repo)
  verify_remote(destination, repo, release)


def publish():
  destination, repo, release = draft_release()
  verify_remote(destination, repo, release)
  gh("release", "edit", release["tag_name"], "--draft=false", "--repo", repo)
  if json.loads(gh("api", f"repos/{repo}/releases/{release['id']}")).get("immutable") is not True:
    raise RuntimeError("Published release is not immutable")


if __name__ == "__main__":
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("task", choices=("check", "stage", "attach", "publish"))
  globals()[parser.parse_args().task]()
