# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import urlopen

SURFER_CONFIG_PATH = os.path.join(os.path.dirname(__file__), "..", "surfer.json")
SDK_TOOLCHAINS_URL = (
  "https://raw.githubusercontent.com/mozilla-firefox/firefox/{tag}"
  "/taskcluster/kinds/toolchain/macos-sdk.yml"
)
BUILD_SDK_ALIAS = "macosx64-sdk-toolchain"
DOWNLOAD_ROUND_DELAYS = [0, 5, 15, 30, 60]
# Apple's swcdn.apple.com edge nodes terminate open-ended HTTPS transfers around
# 16 MiB on GitHub hosted macOS runners (curl exit 18) and return 403 over HTTP.
# Downloading in bounded 4 MiB HTTPS Range requests avoids the 16 MiB cutoff.
RANGE_CHUNK_BYTES = 4 * 1024 * 1024
CHUNK_RETRY_DELAYS = [0, 2, 5, 15, 30]


def firefox_tags():
  with open(SURFER_CONFIG_PATH, "r", encoding="utf-8") as f:
    version = json.load(f)["version"]
  if version.get("candidate"):
    candidate = version["candidate"].replace(".", "_")
    yield f"FIREFOX_{candidate}_BUILD{version.get('candidateBuild', 1)}"
  yield f"FIREFOX_{version['version'].replace('.', '_')}_RELEASE"


def sdk_toolchains():
  for tag in firefox_tags():
    try:
      with urlopen(SDK_TOOLCHAINS_URL.format(tag=tag), timeout=30) as response:
        return tag, response.read().decode("utf-8")
    except HTTPError as e:
      print(f"No SDK toolchains at {tag}: {e}", file=sys.stderr)
  sys.exit("Could not find the macOS SDK toolchains for this Firefox version")


def build_sdk_arguments(toolchains):
  name = None
  arguments = {}
  aliased = None
  in_arguments = False
  for line in toolchains.splitlines():
    if line and not line[0].isspace() and line.endswith(":"):
      name = line[:-1]
      in_arguments = False
    elif line.strip() == "arguments:":
      in_arguments = True
      arguments[name] = []
    elif in_arguments and line.strip().startswith("- "):
      arguments[name].append(line.strip()[2:])
    else:
      in_arguments = False
      if line.strip() == f"- {BUILD_SDK_ALIAS}":
        aliased = name
  if aliased is None or len(arguments.get(aliased, [])) != 3:
    sys.exit(f"No toolchain is aliased {BUILD_SDK_ALIAS}")
  return aliased, arguments[aliased]


def file_sha512(path):
  digest = hashlib.sha512()
  with open(path, "rb") as f:
    for chunk in iter(lambda: f.read(1024 * 1024), b""):
      digest.update(chunk)
  return digest.hexdigest()


def https_routes(url):
  parts = urlsplit(url)
  https_url = urlunsplit(parts._replace(scheme="https"))
  routes = [(https_url, None)]
  try:
    addresses = sorted({
      info[4][0]
      for info in socket.getaddrinfo(parts.hostname, 443, socket.AF_INET, socket.SOCK_STREAM)
    })
    for address in addresses:
      routes.append((https_url, f"{parts.hostname}:443:{address}"))
  except OSError as e:
    print(f"DNS lookup warning for {parts.hostname}: {e}", file=sys.stderr)
  return routes


def fetch_content_length(url):
  for route_url, resolve in https_routes(url):
    cmd = [
      "curl", "--head", "--fail", "--silent", "--show-error",
      "--location", "--http1.1", "--connect-timeout", "20", "--max-time", "60",
    ]
    if resolve:
      cmd.extend(["--resolve", resolve])
    cmd.append(route_url)
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode == 0:
      matches = re.findall(r"(?i)^content-length:\s*(\d+)\s*$", result.stdout, re.M)
      if matches:
        length = int(matches[-1])
        if length > 0:
          return length
  return None


def download_chunk(url, start, end, chunk_path, route_index):
  expected = end - start + 1
  for delay in CHUNK_RETRY_DELAYS:
    if delay:
      time.sleep(delay)
    routes = https_routes(url)
    rotated = routes[route_index % len(routes):] + routes[:route_index % len(routes)]
    for idx, (route_url, resolve) in enumerate(rotated):
      if os.path.exists(chunk_path):
        os.remove(chunk_path)
      cmd = [
        "curl", "--fail", "--silent", "--show-error", "--location",
        "--http1.1", "--connect-timeout", "20", "--max-time", "120",
        "--range", f"{start}-{end}",
      ]
      if resolve:
        cmd.extend(["--resolve", resolve])
      cmd.extend(["--output", chunk_path, route_url])
      result = subprocess.run(cmd)
      size = os.path.getsize(chunk_path) if os.path.exists(chunk_path) else 0
      if result.returncode == 0 and size == expected:
        return (route_index + idx) % len(routes)
      print(
        f"Chunk {start}-{end} via {resolve or 'default'}: curl exited {result.returncode} ({size}/{expected} bytes)",
        file=sys.stderr,
        flush=True,
      )
  return None


def download_package_chunked(url, total_size, package_path):
  chunk_path = f"{package_path}.chunk"
  route_index = 0
  total_chunks = (total_size + RANGE_CHUNK_BYTES - 1) // RANGE_CHUNK_BYTES
  print(
    f"Downloading {total_size} bytes in {total_chunks} bounded HTTPS chunks of {RANGE_CHUNK_BYTES // (1024 * 1024)} MiB...",
    flush=True,
  )
  try:
    with open(package_path, "wb") as out_f:
      for chunk_idx in range(total_chunks):
        start = chunk_idx * RANGE_CHUNK_BYTES
        end = min(start + RANGE_CHUNK_BYTES - 1, total_size - 1)
        next_route = download_chunk(url, start, end, chunk_path, route_index)
        if next_route is None:
          return False
        route_index = next_route
        with open(chunk_path, "rb") as in_f:
          shutil.copyfileobj(in_f, out_f, 1024 * 1024)
        if (chunk_idx + 1) % 4 == 0 or (chunk_idx + 1) == total_chunks:
          print(f"Downloaded chunk {chunk_idx + 1}/{total_chunks} ({end + 1}/{total_size} bytes)", flush=True)
  finally:
    if os.path.exists(chunk_path):
      os.remove(chunk_path)
  return os.path.getsize(package_path) == total_size


def download_package(url, sha512, package_path):
  for delay in DOWNLOAD_ROUND_DELAYS:
    if delay:
      time.sleep(delay)
    total_size = fetch_content_length(url)
    if total_size:
      if download_package_chunked(url, total_size, package_path):
        if file_sha512(package_path) == sha512:
          return
        print("SHA-512 mismatch after chunked download; retrying...", file=sys.stderr, flush=True)
      if os.path.exists(package_path):
        os.remove(package_path)
      continue

    # Fallback when HEAD does not report Content-Length
    for route_url, resolve in https_routes(url):
      cmd = [
        "curl", "--fail", "--silent", "--show-error", "--location",
        "--http1.1", "--continue-at", "-", "--connect-timeout", "20", "--max-time", "600",
      ]
      if resolve:
        cmd.extend(["--resolve", resolve])
      cmd.extend(["--output", package_path, route_url])
      result = subprocess.run(cmd)
      size = os.path.getsize(package_path) if os.path.exists(package_path) else 0
      if size and file_sha512(package_path) == sha512:
        return
      print(f"{route_url} via {resolve or 'default'}: curl exited {result.returncode} with {size} bytes on disk", file=sys.stderr)
      if result.returncode == 0 and os.path.exists(package_path):
        os.remove(package_path)
  sys.exit(f"Could not download a package matching sha512 {sha512} from {url}")


def main():
  if len(sys.argv) != 2:
    sys.exit("Usage: python3 scripts/fetch_macos_sdk.py <output directory>")
  if sys.platform != "darwin":
    sys.exit("The SDK package is unpacked with pkgutil, which needs macOS")
  out_dir = os.path.abspath(os.path.expanduser(sys.argv[1]))
  tag, toolchains = sdk_toolchains()
  name, (url, sha512, extract_prefix) = build_sdk_arguments(toolchains)
  print(f"Fetching {name} ({tag}) from {url}", flush=True)
  with tempfile.TemporaryDirectory() as work_dir:
    package_path = os.path.join(work_dir, "sdk.pkg")
    download_package(url, sha512, package_path)
    expanded = os.path.join(work_dir, "expanded")
    subprocess.run(["pkgutil", "--expand-full", package_path, expanded], check=True)
    sdk = os.path.join(expanded, "Payload", extract_prefix)
    if not os.path.isfile(os.path.join(sdk, "SDKSettings.json")):
      sys.exit(f"The package has no macOS SDK at {extract_prefix}")
    if os.path.exists(out_dir):
      shutil.rmtree(out_dir)
    os.makedirs(os.path.dirname(out_dir), exist_ok=True)
    shutil.move(sdk, out_dir)
  print(f"macOS SDK unpacked into {out_dir}")


if __name__ == "__main__":
  main()
