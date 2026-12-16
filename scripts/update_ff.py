# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import os
import sys
import json
import argparse
import shutil
import subprocess

from check_rc_response import get_rc_response, rc_should_be_updated


def run_cmd(cmd):
  subprocess.run(cmd, check=True)


def update_rc(last_version: str, last_build: int):
  rc = get_rc_response()
  if not rc:
    raise RuntimeError("Failed to fetch Firefox RC version.")
  rc_version, rc_build = rc
  if rc_should_be_updated(rc_version, last_version, rc_build, last_build):
    print(f"New Firefox RC version is available: {rc_version}")
    print("Removing engine directory and updating surfer.json.")
    if os.path.exists("engine"):
      shutil.rmtree("engine")
    with open("surfer.json", "r", encoding="utf-8") as f:
      data = json.load(f)
    data["version"]["candidate"] = rc_version
    data["version"]["candidateBuild"] = rc_build
    with open("surfer.json", "w", encoding="utf-8") as f:
      json.dump(data, f, indent=2)
    print("Download the new engine by running 'npm run download'.")
    run_cmd(["npm", "run", "download"])
  else:
    print("No new Firefox RC version available.")


def update_ff(is_rc: bool = False, last_version: str = "", last_build: int = 0):
  """Runs the npm command to sync Firefox."""
  if is_rc:
    return update_rc(last_version, last_build)
  run_cmd(["npm", "run", "sync:raw"])


def get_version_from_file(filename, is_rc):
  """Retrieves the version from the specified JSON file."""
  try:
    with open(filename, "r", encoding="utf-8") as f:
      data = json.load(f)
      return (data["version"]["version"] if not is_rc else data["version"]["candidate"],
              data["version"]["candidateBuild"])
  except (FileNotFoundError, KeyError, json.JSONDecodeError) as e:
    raise RuntimeError(f"Error reading version from {filename}: {e}")


def update_l10n_last_commit_hash():
  L10N_REPO = "https://github.com/mozilla-l10n/firefox-l10n"
  result = subprocess.run(
      ["git", "ls-remote", L10N_REPO, "refs/heads/main"],
      check=True,
      capture_output=True,
      text=True,
  )
  output = result.stdout.strip()
  if not output:
    raise RuntimeError(f"Failed to resolve refs/heads/main from {L10N_REPO}")
  commit_hash = output.split()[0]
  os.makedirs("build/firefox-cache", exist_ok=True)
  with open("build/firefox-cache/l10n-last-commit-hash", "w", encoding="utf-8") as f:
    f.write(commit_hash)


def main():
  """Main function to update versions and l10n commit hash."""

  arg_parser = argparse.ArgumentParser()
  arg_parser.add_argument(
      "--rc", help="Indicates that this is a release candidate.", default=False, action="store_true")
  arg_parser.add_argument(
      "--just-l10n", help="Only update the l10n last commit hash.", default=False, action="store_true")
  args = arg_parser.parse_args()

  try:
    if not args.just_l10n:
      last_version, last_build = get_version_from_file("surfer.json", args.rc)
      update_ff(args.rc, last_version, last_build)
      new_version, _ = get_version_from_file("surfer.json", args.rc)
      print(f"Updated version from {last_version} to {new_version}.")
    print("Updating l10n last commit hash.")
    update_l10n_last_commit_hash()
  except Exception as e:
    print(f"An error occurred: {e}", file=sys.stderr)
    sys.exit(1)


if __name__ == "__main__":
  main()
