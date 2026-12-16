#!/usr/bin/env bash
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.
#
# Permanent cross-compilation toolchain cache backed by a dedicated GitHub
# prerelease (`toolchains-cache`), avoiding GitHub Actions' 7-day expiry and
# 10 GB shared cache quota. Supports >2 GB toolchains via 1800 MiB chunking
# and atomic manifest-last publishing.
#
# Usage:
#   bash scripts/toolchain_release_cache.sh restore <name> <target_dir> <key>
#   bash scripts/toolchain_release_cache.sh save    <name> <source_dir> <key>

set -euo pipefail

RELEASE_TAG="${TOOLCHAIN_CACHE_TAG:-toolchains-cache}"
CHUNK_SIZE="${TOOLCHAIN_CACHE_CHUNK_SIZE:-1800M}"

set_output() {
  if [ -n "${GITHUB_OUTPUT:-}" ]; then
    echo "$1=$2" >> "$GITHUB_OUTPUT"
  fi
}

require_gh_repo() {
  if [ -z "${GITHUB_REPOSITORY:-}" ] || [ -z "${GH_TOKEN:-}" ]; then
    echo "GITHUB_REPOSITORY or GH_TOKEN not set; skipping release toolchain cache."
    return 1
  fi
  return 0
}

restore_cache() {
  local name="$1" target_dir="$2" key="$3"
  local prefix="${name}-${key}"
  local manifest_name="${prefix}.manifest"
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf '${tmpdir}'" RETURN

  if ! require_gh_repo; then
    set_output "cache-hit" "false"
    return 0
  fi

  echo "Probing GitHub Release '${RELEASE_TAG}' for ${manifest_name}..."
  if ! gh release download "$RELEASE_TAG" \
      --repo "$GITHUB_REPOSITORY" \
      --pattern "$manifest_name" \
      --dir "$tmpdir" >/dev/null 2>&1; then
    echo "Toolchain cache miss for ${prefix}."
    set_output "cache-hit" "false"
    return 0
  fi

  local expected_sha=""
  local parts=()
  while IFS='=' read -r k v; do
    case "$k" in
      sha256) expected_sha="$v" ;;
      part) parts+=("$v") ;;
    esac
  done < "${tmpdir}/${manifest_name}"

  if [ -z "$expected_sha" ] || [ "${#parts[@]}" -eq 0 ]; then
    echo "Malformed manifest ${manifest_name}; falling back to fresh setup."
    set_output "cache-hit" "false"
    return 0
  fi

  echo "Toolchain cache hit for ${prefix} (${#parts[@]} part(s)); downloading..."
  local part
  for part in "${parts[@]}"; do
    if ! gh release download "$RELEASE_TAG" \
        --repo "$GITHUB_REPOSITORY" \
        --pattern "$part" \
        --dir "$tmpdir" --clobber; then
      echo "Failed to download ${part}; falling back to fresh setup."
      set_output "cache-hit" "false"
      return 0
    fi
  done

  local part_paths=()
  for part in "${parts[@]}"; do
    part_paths+=("${tmpdir}/${part}")
  done

  echo "Verifying SHA-256 checksum for ${prefix}..."
  local actual_sha
  actual_sha=$(cat "${part_paths[@]}" | sha256sum | awk '{print $1}')
  if [ "$actual_sha" != "$expected_sha" ]; then
    echo "Checksum mismatch for ${prefix} (expected ${expected_sha}, got ${actual_sha}); falling back to fresh setup."
    set_output "cache-hit" "false"
    return 0
  fi

  rm -rf "$target_dir"
  mkdir -p "$target_dir"
  echo "Extracting ${prefix} into ${target_dir}..."
  if ! cat "${part_paths[@]}" | tar --zstd -xf - -C "$target_dir"; then
    echo "Extraction failed for ${prefix}; cleaning up and falling back to fresh setup."
    rm -rf "$target_dir"
    set_output "cache-hit" "false"
    return 0
  fi

  echo "Successfully restored ${prefix} from GitHub Release '${RELEASE_TAG}'."
  set_output "cache-hit" "true"
}

save_cache() {
  local name="$1" source_dir="$2" key="$3"
  local prefix="${name}-${key}"
  local manifest_name="${prefix}.manifest"
  local tmpdir
  tmpdir=$(mktemp -d)
  trap "rm -rf '${tmpdir}'" RETURN

  if ! require_gh_repo; then
    return 0
  fi

  if [ ! -d "$source_dir" ] || [ -z "$(ls -A "$source_dir")" ]; then
    echo "Source directory ${source_dir} is empty; skipping cache save."
    return 0
  fi

  # Skip re-uploading if another job already published this exact manifest
  if gh release download "$RELEASE_TAG" \
      --repo "$GITHUB_REPOSITORY" \
      --pattern "$manifest_name" \
      --dir "$tmpdir" >/dev/null 2>&1; then
    echo "Manifest ${manifest_name} already exists in '${RELEASE_TAG}'; skipping upload."
    return 0
  fi

  echo "Compressing and chunking ${source_dir} as ${prefix} (chunk size ${CHUNK_SIZE})..."
  tar -C "$source_dir" -cf - . \
    | zstd -T0 -3 \
    | split -b "$CHUNK_SIZE" - "${tmpdir}/${prefix}.tar.zst.part-"

  shopt -s nullglob
  local part_files=("${tmpdir}/${prefix}.tar.zst.part-"*)
  if [ "${#part_files[@]}" -eq 0 ]; then
    echo "Warning: no archive chunks generated for ${prefix}; skipping upload." >&2
    return 0
  fi

  local stream_sha
  stream_sha=$(cat "${part_files[@]}" | sha256sum | awk '{print $1}')
  if [ -z "$stream_sha" ]; then
    echo "Warning: failed to compute SHA-256 for ${prefix}; skipping upload." >&2
    return 0
  fi

  # Ensure the prerelease exists (idempotent under concurrent jobs)
  if ! gh release view "$RELEASE_TAG" --repo "$GITHUB_REPOSITORY" >/dev/null 2>&1; then
    gh release create "$RELEASE_TAG" \
      --repo "$GITHUB_REPOSITORY" \
      --prerelease \
      --title "Build Toolchains Cache" \
      --notes "Permanent cache for cross-compilation toolchains (win-cross, mac-cross) so builds do not consume GitHub Actions 10 GB / 7-day cache. Safe to delete to force regeneration." \
      || true
  fi

  # Upload all chunks first so the manifest is published atomically last
  local manifest_path="${tmpdir}/${manifest_name}"
  {
    echo "sha256=${stream_sha}"
    for f in "${part_files[@]}"; do
      echo "part=$(basename "$f")"
    done
  } > "$manifest_path"

  echo "Uploading ${#part_files[@]} chunk(s) to GitHub Release '${RELEASE_TAG}'..."
  if ! gh release upload "$RELEASE_TAG" "${part_files[@]}" --repo "$GITHUB_REPOSITORY" --clobber; then
    echo "Warning: failed to upload chunks for ${prefix}; build will still continue." >&2
    return 0
  fi

  echo "Uploading manifest ${manifest_name}..."
  if ! gh release upload "$RELEASE_TAG" "$manifest_path" --repo "$GITHUB_REPOSITORY" --clobber; then
    echo "Warning: failed to upload manifest for ${prefix}; build will still continue." >&2
    return 0
  fi

  # Prune outdated assets for this toolchain name (different keys)
  local old_assets
  old_assets=$(gh release view "$RELEASE_TAG" --repo "$GITHUB_REPOSITORY" --json assets \
    --jq ".assets[].name | select(startswith(\"${name}-\") and (startswith(\"${prefix}.\") | not))" || true)
  if [ -n "$old_assets" ]; then
    while IFS= read -r asset; do
      [ -n "$asset" ] || continue
      echo "Pruning outdated toolchain cache asset: ${asset}"
      gh release delete-asset "$RELEASE_TAG" "$asset" --repo "$GITHUB_REPOSITORY" --yes || true
    done <<< "$old_assets"
  fi

  echo "Saved ${prefix} permanently to GitHub Release '${RELEASE_TAG}'."
}

case "${1:-}" in
  restore)
    restore_cache "$2" "$3" "$4"
    ;;
  save)
    save_cache "$2" "$3" "$4"
    ;;
  *)
    echo "Usage: $0 {restore|save} <name> <dir> <key>" >&2
    exit 1
    ;;
esac
