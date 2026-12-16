#!/usr/bin/env bash
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

set -eu

if [ -n "${ZEN_L10N_CURR_DIR:-}" ]; then
  cd "$ZEN_L10N_CURR_DIR"
fi

# Strip trailing CR from ./locales/supported-languages portably
tr -d '\r' < ./locales/supported-languages > ./locales/supported-languages.tmp
mv ./locales/supported-languages.tmp ./locales/supported-languages

CURRENT_DIR=$(pwd)
LAST_FIREFOX_L10N_COMMIT=$(tr -d '[:space:]' < ./build/firefox-cache/l10n-last-commit-hash)

cd ./locales
rm -rf firefox-l10n
mkdir firefox-l10n
cd firefox-l10n
git init -q
git remote add origin https://github.com/mozilla-l10n/firefox-l10n
git fetch --depth 1 origin "$LAST_FIREFOX_L10N_COMMIT" || git fetch origin
git checkout -q "$LAST_FIREFOX_L10N_COMMIT"
cd "$CURRENT_DIR"

rsyncExists=$(command -v rsync || true)

if [ -z "$rsyncExists" ]; then
  echo "rsync not found, using cp instead"
else
  echo "rsync found!"
fi

get_code_for_language() {
  local langId="$1"
  local code
  code=$(grep "^${langId}:" ./locales/language-maps | cut -d':' -f2 || true)
  if [ -z "$code" ]; then
    code="$langId"
  fi
  echo "$code"
}

update_language() {
  local rawLang="$1"
  local langId
  langId=$(get_code_for_language "$rawLang")
  cd "$CURRENT_DIR/locales/$rawLang"

  echo "Updating $langId"
  if [ -z "$rsyncExists" ]; then
    cp -r "$CURRENT_DIR/locales/firefox-l10n/$langId/"* .
  else
    rsync -av --progress "../firefox-l10n/$langId/" . --exclude .git
  fi

  cd "$CURRENT_DIR"
}

while IFS= read -r lang || [ -n "$lang" ]; do
  [ -n "$lang" ] || continue
  update_language "$lang"
done < ./locales/supported-languages

cd "$CURRENT_DIR"

# Move all the files to the correct location
python3 scripts/copy_language_pack.py en-US
while IFS= read -r lang || [ -n "$lang" ]; do
  [ -n "$lang" ] || continue
  python3 scripts/copy_language_pack.py "$lang"
done < ./locales/supported-languages

echo "Cleaning up"
while IFS= read -r lang || [ -n "$lang" ]; do
  [ -n "$lang" ] || continue
  find "./locales/$lang" -type f -not -name "zen*" -delete
done < ./locales/supported-languages

rm -rf ./locales/firefox-l10n
