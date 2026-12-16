#!/usr/bin/env bash
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

set -euo pipefail

# First check if importing the patches succeeds
npm run import

IGNORE_FILES=(
  "shared.nsh"
  "ignorePrefs.json"
  "moz.configure"
  "AsyncShutdown.sys.mjs"
  "Info.plist.in"
  "firefox.js"
)

# Recursively find all .patch files in src and export each target file
while IFS= read -r -d '' patch_file; do
  target_file=$(grep -m 1 -E '^\+\+\+ b/' "$patch_file" | sed 's/^\+\+\+ b\///' || true)
  if [[ -z "$target_file" ]]; then
    echo "No target file found in patch: $patch_file"
    continue
  fi

  new_file_base=$(basename "$target_file")
  if [[ ! " ${IGNORE_FILES[*]} " =~ " ${new_file_base} " ]]; then
    npm run export -- "${target_file}"
  fi
done < <(find src -type f -name "*.patch" -print0)

echo "All patches have been exported successfully."
