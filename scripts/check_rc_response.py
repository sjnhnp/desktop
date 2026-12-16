# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import json
import re
import sys
import requests
from typing import Optional, Tuple

from discord_notify import notify

METADATA_FILENAME = "surfer.json"
TAGS_API_URL = "https://hg.mozilla.org/releases/mozilla-release/json-tags"
RC_TAG_RE = re.compile(r"^FIREFOX_(.+)_BUILD(\d+)$")


def get_current_version() -> Optional[Tuple[str, int]]:
  """Retrieve the current version from the metadata file."""
  try:
    with open(METADATA_FILENAME, encoding="utf-8") as f:
      metadata = json.load(f)
      return metadata["version"]["candidate"], metadata["version"]["candidateBuild"]
  except (FileNotFoundError, KeyError, json.JSONDecodeError) as e:
    print(f"Error reading current version: {e}")
    return None


def get_repo_data() -> Optional[dict]:
  """Retrieve the repository data from the API."""
  try:
    print(f"Retrieving repository data from {TAGS_API_URL}")
    response = requests.get(TAGS_API_URL, timeout=30)
    response.raise_for_status()
    return response.json()
  except (requests.RequestException, ValueError) as e:
    print(f"Error retrieving repository data: {e}")
    return None


def get_rc_response() -> Optional[Tuple[str, int]]:
  """Get the latest release candidate version and build number."""
  data = get_repo_data()
  if not data or "tags" not in data:
    return None
  try:
    for tag_dict in data["tags"]:
      tag = tag_dict.get("tag", "")
      if "ESR" in tag or "b" in tag or "ANDROID" in tag:
        continue
      match = RC_TAG_RE.match(tag)
      if match:
        version = match.group(1).replace("_", ".")
        build = int(match.group(2))
        return version, build
  except (KeyError, TypeError, ValueError) as e:
    print(f"Error reading RC response: {e}")
  return None


def rc_should_be_updated(rc_response: Optional[str], current_version: str, rc_build: int, current_build: int) -> bool:
  return bool(rc_response) and (rc_response != current_version or rc_build != current_build)


def main() -> int:
  current = get_current_version()
  if not current:
    return 1
  current_version, current_build = current

  rc = get_rc_response()
  if not rc:
    return 1
  rc_response, rc_build = rc

  if rc_should_be_updated(rc_response, current_version, rc_build, current_build):
    notify(f"New Firefox RC version is available: **{rc_response}** (build {rc_build})",
           username="Firefox RC Checker")
    return 0

  print(f"Current version: {current_version}, RC version: {rc_response}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
