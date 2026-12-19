#!/usr/bin/env bash
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
#
# Ensures a working Linux x86_64 `signmar` binary exists at $SIGNMAR so that
# MAR signing & verification work even when the Linux build job was skipped
# (e.g. platforms=windows-x64-macos, windows-x64, or macos).
#
# Resolution order:
#   1. Existing $SIGNMAR from the current run's Linux x86_64 build
#   2. Cached `signmar-linux-x86_64.tar.gz` in the `toolchains-cache` Release
#   3. Fast (~3s) standalone compilation from Firefox's self-contained
#      modules/libmar C sources against Ubuntu's system libnss3-dev / libnspr4-dev,
#      then cached into `toolchains-cache` for instant reuse.

set -euo pipefail

SIGNMAR_PATH="${SIGNMAR:-${1:-}}"
if [ -z "$SIGNMAR_PATH" ]; then
  echo "Usage: SIGNMAR=/path/to/signmar $0" >&2
  exit 1
fi

if [ -f "$SIGNMAR_PATH" ]; then
  chmod +x "$SIGNMAR_PATH"
  echo "Using signmar from current build: $SIGNMAR_PATH"
  exit 0
fi

SIGNMAR_DIR=$(dirname "$SIGNMAR_PATH")
mkdir -p "$SIGNMAR_DIR"

ASSET_NAME="signmar-linux-x86_64.tar.gz"
REPO="${GITHUB_REPOSITORY:-}"

# 1. Try permanent toolchains-cache Release first
if [ -n "$REPO" ] && command -v gh >/dev/null 2>&1; then
  tmp_dl=$(mktemp -d)
  if gh release download toolchains-cache --repo "$REPO" --pattern "$ASSET_NAME" --dir "$tmp_dl" --clobber >/dev/null 2>&1; then
    tar -xzf "$tmp_dl/$ASSET_NAME" -C "$SIGNMAR_DIR"
    rm -rf "$tmp_dl"
    if [ -f "$SIGNMAR_PATH" ]; then
      chmod +x "$SIGNMAR_PATH"
      if "$SIGNMAR_PATH" -h >/dev/null 2>&1 || [ "$?" -eq 255 ] || [ "$?" -eq 1 ]; then
        echo "Restored $ASSET_NAME from toolchains-cache Release."
        exit 0
      fi
    fi
  else
    rm -rf "$tmp_dl"
  fi
fi

# 2. Build standalone signmar (~3s) from Firefox's modules/libmar sources
echo "signmar not found in build outputs or cache; building standalone signmar from Mozilla libmar..."
if command -v apt-get >/dev/null 2>&1; then
  sudo apt-get -o Acquire::Retries=3 update
  sudo apt-get -o Acquire::Retries=3 install -y build-essential pkg-config libnss3-dev libnspr4-dev
fi

WORK_DIR=$(mktemp -d)
trap 'rm -rf "$WORK_DIR"' EXIT

python3 - "$WORK_DIR" <<'PY'
import json
import os
import sys
from urllib.error import HTTPError
from urllib.request import urlopen

work_dir = sys.argv[1]
with open("surfer.json", "r", encoding="utf-8") as f:
    version = json.load(f)["version"]

tags = []
if version.get("candidate"):
    candidate = version["candidate"].replace(".", "_")
    tags.append(f"FIREFOX_{candidate}_BUILD{version.get('candidateBuild', 1)}")
tags.append(f"FIREFOX_{version['version'].replace('.', '_')}_RELEASE")

files = [
    ("src/mar.h", "modules/libmar/src/mar.h"),
    ("src/mar_cmdline.h", "modules/libmar/src/mar_cmdline.h"),
    ("src/mar_private.h", "modules/libmar/src/mar_private.h"),
    ("src/mar_create.c", "modules/libmar/src/mar_create.c"),
    ("src/mar_extract.c", "modules/libmar/src/mar_extract.c"),
    ("src/mar_read.c", "modules/libmar/src/mar_read.c"),
    ("sign/nss_secutil.h", "modules/libmar/sign/nss_secutil.h"),
    ("sign/mar_sign.c", "modules/libmar/sign/mar_sign.c"),
    ("sign/nss_secutil.c", "modules/libmar/sign/nss_secutil.c"),
    ("verify/cryptox.h", "modules/libmar/verify/cryptox.h"),
    ("verify/cryptox.c", "modules/libmar/verify/cryptox.c"),
    ("verify/mar_verify.c", "modules/libmar/verify/mar_verify.c"),
    ("tool/mar.c", "modules/libmar/tool/mar.c"),
    ("cityhash/city.h", "other-licenses/nsis/Contrib/CityHash/cityhash/city.h"),
    ("cityhash/city.cpp", "other-licenses/nsis/Contrib/CityHash/cityhash/city.cpp"),
]

chosen_tag = None
for tag in tags:
    url = f"https://raw.githubusercontent.com/mozilla-firefox/firefox/{tag}/modules/libmar/tool/mar.c"
    try:
        with urlopen(url, timeout=30) as resp:
            if resp.status == 200:
                chosen_tag = tag
                break
    except HTTPError:
        continue

if not chosen_tag:
    sys.exit(f"Could not find Mozilla Firefox tag among {tags}")

print(f"Downloading libmar sources from {chosen_tag}...", flush=True)
for rel_dest, repo_path in files:
    dest = os.path.join(work_dir, rel_dest)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    url = f"https://raw.githubusercontent.com/mozilla-firefox/firefox/{chosen_tag}/{repo_path}"
    with urlopen(url, timeout=30) as resp, open(dest, "wb") as out:
        out.write(resp.read())
PY

NSS_CFLAGS=$(pkg-config --cflags nss nspr)
NSS_LIBS=$(pkg-config --libs nss nspr)

# shellcheck disable=SC2086
for c_file in \
  "$WORK_DIR/src/mar_create.c" \
  "$WORK_DIR/src/mar_extract.c" \
  "$WORK_DIR/src/mar_read.c" \
  "$WORK_DIR/sign/mar_sign.c" \
  "$WORK_DIR/sign/nss_secutil.c" \
  "$WORK_DIR/verify/cryptox.c" \
  "$WORK_DIR/verify/mar_verify.c" \
  "$WORK_DIR/tool/mar.c"; do
  obj="$WORK_DIR/$(basename "$c_file" .c).o"
  gcc -O2 -DMAR_NSS -DXP_UNIX \
    -DMAR_CHANNEL_ID='"release"' \
    -DMOZ_APP_VERSION='"0"' \
    -I"$WORK_DIR/src" -I"$WORK_DIR/sign" -I"$WORK_DIR/verify" -I"$WORK_DIR/cityhash" \
    $NSS_CFLAGS -c "$c_file" -o "$obj"
done

g++ -O2 -std=c++17 -I"$WORK_DIR/cityhash" -c "$WORK_DIR/cityhash/city.cpp" -o "$WORK_DIR/city.o"

# shellcheck disable=SC2086
g++ -O2 "$WORK_DIR"/*.o $NSS_LIBS -o "$SIGNMAR_PATH"
chmod +x "$SIGNMAR_PATH"
echo "Built standalone signmar at $SIGNMAR_PATH"

# 3. Upload to permanent toolchains-cache Release for instant reuse
if [ -n "$REPO" ] && command -v gh >/dev/null 2>&1; then
  tar -czf "$WORK_DIR/$ASSET_NAME" -C "$SIGNMAR_DIR" "$(basename "$SIGNMAR_PATH")"
  if ! gh release view toolchains-cache --repo "$REPO" >/dev/null 2>&1; then
    gh release create toolchains-cache --repo "$REPO" --prerelease \
      --title "Build Toolchains Cache" \
      --notes "Permanent cache for cross-compilation toolchains." || true
  fi
  gh release upload toolchains-cache "$WORK_DIR/$ASSET_NAME" --repo "$REPO" --clobber || true
  echo "Cached $ASSET_NAME into toolchains-cache Release."
fi
