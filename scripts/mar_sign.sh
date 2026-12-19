#!/usr/bin/env bash
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

set -euo pipefail
umask 077

CERT_PATH_DIR="build/signing"
UPDATER_CERT_DIR="engine/toolkit/mozapps/update/updater"
NSS_CONFIG_DIR="$CERT_PATH_DIR/nss_config"
GEN_TEMP_DIR=""

cleanup_certs() {
  rm -rf "$NSS_CONFIG_DIR"
  rm -rf "$CERT_PATH_DIR/env"
  if [ -n "$GEN_TEMP_DIR" ] && [ -d "$GEN_TEMP_DIR" ]; then
    rm -rf "$GEN_TEMP_DIR"
  fi

  rm -f "$CERT_PATH_DIR/private_key.p12"
  rm -f "$CERT_PATH_DIR/private_key.pem"
  rm -f "$CERT_PATH_DIR/cert.pem"
}

generate_certs() {
  GEN_TEMP_DIR=$(mktemp -d)
  trap 'if [ -n "$GEN_TEMP_DIR" ] && [ -d "$GEN_TEMP_DIR" ]; then rm -rf "$GEN_TEMP_DIR"; fi' EXIT

  # 1. Generate private key
  openssl genrsa -out "$GEN_TEMP_DIR/private_key.pem" 4096

  # 2. Generate self-signed certificate (required for PKCS#12 bundling)
  # RFC 5280 "no well-defined expiration" sentinel: 99991231235959Z
  openssl req -new -x509 \
      -key "$GEN_TEMP_DIR/private_key.pem" \
      -out "$GEN_TEMP_DIR/cert.pem" \
      -subj "/CN=MAR Signing" \
      -not_before 20000101000000Z \
      -not_after  99991231235959Z

  # 3. Export certificate as DER (for embedding in updater)
  openssl x509 -in "$GEN_TEMP_DIR/cert.pem" -outform DER -out "$GEN_TEMP_DIR/public_key.der"

  mkdir -p "$CERT_PATH_DIR"
  mv "$GEN_TEMP_DIR/private_key.pem" "$CERT_PATH_DIR/private_key.pem"
  mv "$GEN_TEMP_DIR/cert.pem"        "$CERT_PATH_DIR/cert.pem"
  mv "$GEN_TEMP_DIR/public_key.der"  "$CERT_PATH_DIR/public_key.der"

  mkdir -p "$CERT_PATH_DIR/env"
  base64 -w 0 "$CERT_PATH_DIR/cert.pem" > "$CERT_PATH_DIR/env/ZEN_SIGNING_CERT_PEM_BASE64"
  base64 -w 0 "$CERT_PATH_DIR/private_key.pem" > "$CERT_PATH_DIR/env/ZEN_SIGNING_PRIVATE_KEY_PEM_BASE64"

  # Make sure no private keys or certs are left
  # in the public_key.der file, which is the only one that
  # should be distributed and embedded in the updater
  openssl x509 -in "$CERT_PATH_DIR/public_key.der" -inform DER -noout -text > /dev/null
}

import_cert() {
  if [ ! -f "$CERT_PATH_DIR/public_key.der" ]; then
    echo "Error: public_key.der not found. Run with -g first." >&2
    exit 1
  fi
  files=(
    "$UPDATER_CERT_DIR/release_primary.der"
    "$UPDATER_CERT_DIR/release_secondary.der"
    "$UPDATER_CERT_DIR/dep1.der"
    "$UPDATER_CERT_DIR/dep2.der"
    "$UPDATER_CERT_DIR/xpcshellCertificate.der"
  )
  for file in "${files[@]}"; do
    if [ ! -f "$file" ]; then
      echo "Error: $file not found. Make sure the updater certificates exist." >&2
      exit 1
    fi
    rm -f "$file"
    echo "Copying $CERT_PATH_DIR/public_key.der to $file"
    cp "$CERT_PATH_DIR/public_key.der" "$file"
  done
  echo "Done. Rebuild the updater to embed the new certificate."
}

create_nss_config_dir() {
  rm -rf "$NSS_CONFIG_DIR"
  mkdir -p "$NSS_CONFIG_DIR"

  if [ -z "${ZEN_MAR_SIGNING_PASSWORD:-}" ]; then
    echo "Warning: ZEN_MAR_SIGNING_PASSWORD environment variable not set. Using empty password." >&2
    ZEN_MAR_SIGNING_PASSWORD=""
  fi

  local p12_password_file="$NSS_CONFIG_DIR/p12_password.txt"
  printf '%s\n' "$ZEN_MAR_SIGNING_PASSWORD" > "$p12_password_file"

  if [ -n "${ZEN_SIGNING_CERT_PEM_BASE64:-}" ]; then
    echo "Decoding signing certificate from ZEN_SIGNING_CERT_PEM_BASE64 environment variable..."
    printf '%s' "$ZEN_SIGNING_CERT_PEM_BASE64" | base64 -d > "$CERT_PATH_DIR/cert.pem"
  fi

  if [ -n "${ZEN_SIGNING_PRIVATE_KEY_PEM_BASE64:-}" ]; then
    echo "Decoding signing private key from ZEN_SIGNING_PRIVATE_KEY_PEM_BASE64 environment variable..."
    printf '%s' "$ZEN_SIGNING_PRIVATE_KEY_PEM_BASE64" | base64 -d > "$CERT_PATH_DIR/private_key.pem"
  fi

  echo "Generating NSS config directory at $NSS_CONFIG_DIR"
  # Mozilla's signmar has no CLI flag for an NSS database password and calls
  # QUIET_FGETS on /dev/tty when the NSS slot requires login, which fails in
  # non-interactive CI. Keep this throwaway NSS DB (umask 077, wiped on EXIT)
  # unlocked with an empty password while still protecting the intermediate
  # PKCS#12 bundle with ZEN_MAR_SIGNING_PASSWORD.
  certutil -N -d "$NSS_CONFIG_DIR" --empty-password

  echo "Wrapping key + cert into PKCS#12..."
  openssl pkcs12 -export \
      -inkey "$CERT_PATH_DIR/private_key.pem" \
      -in    "$CERT_PATH_DIR/cert.pem" \
      -name  "mar_sig" \
      -passout "file:$p12_password_file" \
      -out   "$CERT_PATH_DIR/private_key.p12"

  echo "Importing PKCS#12 into NSS database..."
  pk12util \
      -i "$CERT_PATH_DIR/private_key.p12" \
      -d "$NSS_CONFIG_DIR" \
      -w "$p12_password_file" \
      -K ""

  rm -f "$p12_password_file" "$CERT_PATH_DIR/private_key.p12" "$CERT_PATH_DIR/private_key.pem" "$CERT_PATH_DIR/cert.pem"
}

update_manifests() {
  local mar_path="$1"
  local mar_file
  mar_file=$(basename "$mar_path")
  local manifest=""
  if [[ "$mar_file" == "linux.mar" ]]; then
    manifest="linux_update_manifest_x86_64"
  elif [[ "$mar_file" == "linux-aarch64.mar" ]]; then
    manifest="linux_update_manifest_aarch64"
  elif [[ "$mar_file" == "windows.mar" ]]; then
    manifest=".github/workflows/object/windows-x64-signed-x86_64/update_manifest"
    if [ ! -d "$manifest" ]; then
      manifest="windows_update_manifest_x86_64"
    fi
  elif [[ "$mar_file" == "windows-arm64.mar" ]]; then
    manifest=".github/workflows/object/windows-x64-signed-arm64/update_manifest"
    if [ ! -d "$manifest" ]; then
      manifest="windows_update_manifest_arm64"
    fi
  elif [[ "$mar_file" == "macos.mar" ]]; then
    manifest="macos_update_manifest"
  else
    echo "Unknown MAR file name format: $mar_file. Skipping manifest update." >&2
    exit 1
  fi

  if [ ! -d "$manifest" ]; then
    echo "Manifest directory $manifest not found for $mar_file; skipping manifest update."
    return 0
  fi

  local size hashValue
  size=$(wc -c < "$mar_path" | tr -d ' ')
  hashValue=$(sha512sum "$mar_path" | awk '{print $1}')

  while IFS= read -r -d '' manifest_file; do
    echo "Updating manifest $manifest_file with new hash and size for $mar_file"
    python3 - "$manifest_file" "$hashValue" "$size" <<'PY'
import sys, xml.etree.ElementTree as ET

manifest_path, new_hash, new_size = sys.argv[1], sys.argv[2], sys.argv[3]
tree = ET.parse(manifest_path)
root = tree.getroot()
updated = 0
for patch in root.iter("patch"):
    if patch.get("type") == "complete" or patch.get("hashValue") is not None:
        patch.set("hashValue", new_hash)
        patch.set("size", new_size)
        updated += 1
if updated == 0:
    sys.stderr.write(f"Could not find <patch> element in {manifest_path}\n")
    sys.exit(1)
tree.write(manifest_path, encoding="utf-8", xml_declaration=True)
PY
    echo "Manifest updated with new hashValue and size for $mar_file"
  done < <(find "$manifest" -type f -name "update.xml" -print0)
}

sign_mars() {
  trap cleanup_certs EXIT

  if [ -z "${SIGNMAR:-}" ] || [ ! -f "$SIGNMAR" ]; then
    echo "Error: signmar not found at ${SIGNMAR:-<unset>}. Build the engine first." >&2
    exit 1
  fi

  chmod +x "$SIGNMAR"

  create_nss_config_dir

  local folders=(
    linux.mar
    linux-aarch64.mar
    macos.mar
  )

  if [ -d ".github/workflows/object/windows-x64-signed-x86_64" ]; then
    folders+=(".github/workflows/object/windows-x64-signed-x86_64")
    folders+=(".github/workflows/object/windows-x64-signed-arm64")
  else
    folders+=("windows.mar")
    folders+=("windows-arm64.mar")
  fi

  local allow_partial="${ZEN_ALLOW_PARTIAL_PLATFORMS:-false}"
  local signed_count=0
  shopt -s nullglob

  for folder in "${folders[@]}"; do
    if [ -d "$folder" ]; then
      local mar_files=("$folder"/*.mar)
      if [ "${#mar_files[@]}" -eq 0 ]; then
        if [ "$allow_partial" = "true" ]; then
          echo "No .mar files found in $folder, skipping (partial build)."
          continue
        fi
        echo "No .mar files found in $folder." >&2
        exit 1
      fi
      for mar_file in "${mar_files[@]}"; do
        echo ""
        echo "Signing $mar_file..."
        "$SIGNMAR" -d "$NSS_CONFIG_DIR" -n "mar_sig" -s "$mar_file" "$mar_file.signed"
        echo "Signed $mar_file. Verifying signature..."
        "$SIGNMAR" -d "$NSS_CONFIG_DIR" -n "mar_sig" -v "$mar_file.signed"
        mv "$mar_file.signed" "$mar_file"
        echo "Successfully signed $mar_file"
        update_manifests "$mar_file"
        signed_count=$((signed_count + 1))
      done
    else
      if [ "$allow_partial" = "true" ]; then
        echo "Directory $folder not found, skipping (partial build)."
        continue
      fi
      echo "Directory $folder not found." >&2
      exit 1
    fi
  done

  if [ "$signed_count" -eq 0 ]; then
    echo "Error: No MAR files were signed." >&2
    exit 1
  fi
}

case "${1:-}" in
  -g)
    generate_certs
    ;;
  -i)
    import_cert
    ;;
  -s)
    sign_mars
    ;;
  *)
    echo "Usage: $0 [-g] [-i] [-s]" >&2
    echo "  -g    Generate MAR signing certificates" >&2
    echo "  -i    Import the certificate into the updater (release_primary.der)" >&2
    echo "  -s    Sign *.mar files in the current directory in-place" >&2
    exit 1
    ;;
esac
