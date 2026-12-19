# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at http://mozilla.org/MPL/2.0/.

import argparse
import hashlib
import io
import json
import lzma
import os
import posixpath
import re
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
import zlib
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
RANGE_CHUNK_BYTES = 4 * 1024 * 1024
CHUNK_RETRY_DELAYS = [0, 2, 5, 15]
XZ_MAGIC = b"\xfd7zXZ\x00"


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


def download_package_direct(url, sha512, package_path):
  for route_url, resolve in https_routes(url):
    if os.path.exists(package_path):
      os.remove(package_path)
    cmd = [
      "curl", "--fail", "--silent", "--show-error", "--location",
      "--http1.1", "--connect-timeout", "20", "--max-time", "600",
    ]
    if resolve:
      cmd.extend(["--resolve", resolve])
    cmd.extend(["--output", package_path, route_url])
    result = subprocess.run(cmd)
    size = os.path.getsize(package_path) if os.path.exists(package_path) else 0
    if result.returncode == 0 and size > 0 and file_sha512(package_path) == sha512:
      print(f"Downloaded {size} bytes via {resolve or 'default'} (SHA-512 verified)", flush=True)
      return True
    print(
      f"Direct download via {resolve or 'default'}: curl exited {result.returncode} ({size} bytes)",
      file=sys.stderr,
      flush=True,
    )
    if os.path.exists(package_path):
      os.remove(package_path)
  return False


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
    f"Falling back to {total_chunks} bounded HTTPS chunks of {RANGE_CHUNK_BYTES // (1024 * 1024)} MiB...",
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
    if download_package_direct(url, sha512, package_path):
      return
    total_size = fetch_content_length(url)
    if total_size:
      if download_package_chunked(url, total_size, package_path):
        if file_sha512(package_path) == sha512:
          return
        print("SHA-512 mismatch after chunked download; retrying...", file=sys.stderr, flush=True)
      if os.path.exists(package_path):
        os.remove(package_path)
  sys.exit(f"Could not download a package matching sha512 {sha512} from {url}")


class _ChunkReader:
  def __init__(self, chunks):
    self._chunks = iter(chunks)
    self._buf = bytearray()
    self._eof = False

  def _fill(self, n):
    while len(self._buf) < n and not self._eof:
      try:
        self._buf.extend(next(self._chunks))
      except StopIteration:
        self._eof = True

  def peek(self, n):
    self._fill(n)
    return bytes(self._buf[:n])

  def read(self, n):
    self._fill(n)
    out = bytes(self._buf[:n])
    del self._buf[:n]
    return out


def iter_xar_payloads(pkg_file):
  pkg_file.seek(0)
  header = pkg_file.read(28)
  if len(header) < 28:
    sys.exit("Invalid .pkg file: truncated XAR header")
  magic, hdr_size, _version, toc_len_comp, _toc_len_uncomp, _cksum = struct.unpack(">4sHHQQI", header)
  if magic != b"xar!":
    sys.exit(f"Invalid .pkg file: unexpected XAR magic {magic!r}")
  pkg_file.seek(hdr_size)
  toc_xml = zlib.decompress(pkg_file.read(toc_len_comp))
  root = ET.fromstring(toc_xml)
  heap_start = hdr_size + toc_len_comp
  found = False
  for elem in root.findall(".//file"):
    if elem.findtext("name") != "Payload":
      continue
    data = elem.find("data")
    if data is None:
      continue
    offset_text = data.findtext("offset")
    length_text = data.findtext("length")
    if offset_text is None or length_text is None:
      continue
    found = True
    yield heap_start + int(offset_text), int(length_text)
  if not found:
    sys.exit("Invalid .pkg file: no Payload entry found in XAR TOC")


def iter_payload_stream(pkg_file, start, length):
  pkg_file.seek(start)
  end = start + length
  magic = pkg_file.read(4)
  if magic == b"pbzx":
    _block_size = struct.unpack(">Q", pkg_file.read(8))[0]
    while pkg_file.tell() < end:
      hdr = pkg_file.read(16)
      if len(hdr) < 16:
        break
      _flags, comp_len = struct.unpack(">QQ", hdr)
      chunk = pkg_file.read(comp_len)
      if len(chunk) != comp_len:
        sys.exit("Invalid PBZX payload: truncated chunk")
      if chunk.startswith(XZ_MAGIC):
        yield lzma.decompress(chunk)
      else:
        yield chunk
  elif magic[:2] == b"\x1f\x8b":
    pkg_file.seek(start)
    decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
    remaining = length
    while remaining > 0:
      block = pkg_file.read(min(1024 * 1024, remaining))
      if not block:
        break
      remaining -= len(block)
      out = decompressor.decompress(block)
      if out:
        yield out
    tail = decompressor.flush()
    if tail:
      yield tail
  else:
    pkg_file.seek(start)
    remaining = length
    while remaining > 0:
      block = pkg_file.read(min(1024 * 1024, remaining))
      if not block:
        break
      remaining -= len(block)
      yield block


def iter_cpio_entries(chunks):
  reader = _ChunkReader(chunks)
  while True:
    magic = reader.peek(6)
    if not magic:
      break
    if magic == b"070707":
      hdr = reader.read(76)
      if len(hdr) < 76:
        break
      dev = int(hdr[6:12], 8)
      ino = int(hdr[12:18], 8)
      mode = int(hdr[18:24], 8)
      nlink = int(hdr[36:42], 8)
      mtime = int(hdr[48:59], 8)
      namesize = int(hdr[59:65], 8)
      filesize = int(hdr[65:76], 8)
      raw_name = reader.read(namesize)
      name = raw_name.rstrip(b"\x00").decode("utf-8")
      if name == "TRAILER!!!":
        break
      data = reader.read(filesize)
      yield name, mode, mtime, dev, ino, nlink, data
    elif magic in (b"070701", b"070702"):
      hdr = reader.read(110)
      if len(hdr) < 110:
        break
      ino = int(hdr[6:14], 16)
      mode = int(hdr[14:22], 16)
      nlink = int(hdr[38:46], 16)
      mtime = int(hdr[46:54], 16)
      filesize = int(hdr[54:62], 16)
      dev = (int(hdr[62:70], 16), int(hdr[70:78], 16))
      namesize = int(hdr[94:102], 16)
      raw_name = reader.read(namesize)
      name_pad = (4 - ((110 + namesize) % 4)) % 4
      if name_pad:
        reader.read(name_pad)
      name = raw_name.rstrip(b"\x00").decode("utf-8")
      if name == "TRAILER!!!":
        break
      data = reader.read(filesize)
      data_pad = (4 - (filesize % 4)) % 4
      if data_pad:
        reader.read(data_pad)
      yield name, mode, mtime, dev, ino, nlink, data
    else:
      sys.exit(f"Unsupported CPIO archive magic: {magic!r}")


def iter_sdk_entries(package_path, extract_prefix):
  norm_prefix = posixpath.normpath(extract_prefix.strip("/"))
  prefix_slash = norm_prefix + "/"
  with open(package_path, "rb") as pkg_file:
    for payload_start, payload_len in iter_xar_payloads(pkg_file):
      chunks = iter_payload_stream(pkg_file, payload_start, payload_len)
      for raw_name, mode, mtime, dev, ino, nlink, data in iter_cpio_entries(chunks):
        cleaned = raw_name.lstrip("/")
        while cleaned.startswith("./"):
          cleaned = cleaned[2:]
        if not cleaned or cleaned == ".":
          continue
        norm_name = posixpath.normpath(cleaned)
        if norm_name == ".." or norm_name.startswith("../"):
          sys.exit(f"Refusing path traversal entry in SDK package: {raw_name!r}")
        if norm_name == norm_prefix:
          rel_path = ""
        elif norm_name.startswith(prefix_slash):
          rel_path = norm_name[len(prefix_slash):]
        else:
          continue
        yield rel_path, mode, mtime, dev, ino, nlink, data


def validate_sdk_settings(raw_bytes, extract_prefix):
  if raw_bytes is None:
    sys.exit(f"The package has no macOS SDK at {extract_prefix} (missing SDKSettings.json)")
  try:
    settings = json.loads(raw_bytes.decode("utf-8"))
  except (UnicodeDecodeError, json.JSONDecodeError) as e:
    sys.exit(f"Invalid SDKSettings.json in macOS SDK: {e}")
  version = settings.get("Version")
  if not version:
    sys.exit("SDKSettings.json has no Version field")
  return version


def unpack_sdk_to_tar(package_path, extract_prefix, out_tar_path, tar_root="MacOSX.sdk"):
  os.makedirs(os.path.dirname(out_tar_path) or ".", exist_ok=True)
  tmp_tar = f"{out_tar_path}.tmp"
  sdk_settings_bytes = None
  entry_count = 0
  root_added = False
  inode_targets = {}

  try:
    with tarfile.open(tmp_tar, "w:gz", format=tarfile.PAX_FORMAT, compresslevel=6) as tf:
      for rel_path, mode, mtime, dev, ino, nlink, data in iter_sdk_entries(package_path, extract_prefix):
        arcname = tar_root if not rel_path else f"{tar_root}/{rel_path}"
        if not rel_path:
          root_added = True
        elif not root_added:
          root_info = tarfile.TarInfo(name=tar_root)
          root_info.type = tarfile.DIRTYPE
          root_info.mode = 0o755
          root_info.mtime = mtime
          tf.addfile(root_info)
          root_added = True

        ftype = stat.S_IFMT(mode)
        info = tarfile.TarInfo(name=arcname)
        info.mode = stat.S_IMODE(mode) or (0o755 if ftype == stat.S_IFDIR else 0o644)
        info.mtime = mtime
        info.uid = 0
        info.gid = 0
        info.uname = ""
        info.gname = ""

        if ftype == stat.S_IFDIR:
          info.type = tarfile.DIRTYPE
          tf.addfile(info)
        elif ftype == stat.S_IFLNK:
          info.type = tarfile.SYMTYPE
          info.linkname = data.decode("utf-8")
          tf.addfile(info)
        elif ftype == stat.S_IFREG:
          if rel_path == "SDKSettings.json":
            sdk_settings_bytes = data
          key = (dev, ino)
          if nlink > 1 and len(data) == 0 and key in inode_targets:
            info.type = tarfile.LNKTYPE
            info.linkname = inode_targets[key]
            tf.addfile(info)
          else:
            info.type = tarfile.REGTYPE
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
            if nlink > 1:
              inode_targets[key] = arcname
        else:
          continue
        entry_count += 1

    version = validate_sdk_settings(sdk_settings_bytes, extract_prefix)
    os.replace(tmp_tar, out_tar_path)
  except BaseException:
    if os.path.exists(tmp_tar):
      os.remove(tmp_tar)
    raise

  size = os.path.getsize(out_tar_path)
  print(f"Packed macOS SDK {version} ({entry_count} entries, {size} bytes) into {out_tar_path}", flush=True)


def unpack_sdk_to_dir(package_path, extract_prefix, out_dir):
  parent = os.path.dirname(out_dir) or "."
  os.makedirs(parent, exist_ok=True)
  sdk_settings_bytes = None
  entry_count = 0
  inode_targets = {}
  deferred_dir_modes = []

  with tempfile.TemporaryDirectory(dir=parent) as stage_dir:
    sdk_root = os.path.join(stage_dir, "MacOSX.sdk")
    os.makedirs(sdk_root, exist_ok=True)
    for rel_path, mode, _mtime, dev, ino, nlink, data in iter_sdk_entries(package_path, extract_prefix):
      dest = sdk_root if not rel_path else os.path.join(sdk_root, *rel_path.split("/"))
      ftype = stat.S_IFMT(mode)
      perm = stat.S_IMODE(mode)

      if ftype == stat.S_IFDIR:
        os.makedirs(dest, exist_ok=True)
        if perm:
          deferred_dir_modes.append((dest, perm))
      elif ftype == stat.S_IFLNK:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        if os.path.lexists(dest):
          os.unlink(dest)
        os.symlink(data.decode("utf-8"), dest)
      elif ftype == stat.S_IFREG:
        if rel_path == "SDKSettings.json":
          sdk_settings_bytes = data
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        key = (dev, ino)
        if nlink > 1 and len(data) == 0 and key in inode_targets:
          os.link(inode_targets[key], dest)
        else:
          with open(dest, "wb") as out_f:
            out_f.write(data)
          if perm and os.name != "nt":
            os.chmod(dest, perm)
          if nlink > 1:
            inode_targets[key] = dest
      else:
        continue
      entry_count += 1

    if os.name != "nt":
      for dir_path, perm in reversed(deferred_dir_modes):
        os.chmod(dir_path, perm)

    version = validate_sdk_settings(sdk_settings_bytes, extract_prefix)
    if os.path.exists(out_dir):
      shutil.rmtree(out_dir)
    shutil.move(sdk_root, out_dir)

  print(f"Unpacked macOS SDK {version} ({entry_count} entries) into {out_dir}", flush=True)


def main():
  parser = argparse.ArgumentParser(
    description="Fetch and unpack the macOS SDK matching Firefox's toolchain manifest (cross-platform)."
  )
  parser.add_argument(
    "output",
    help="Output directory (e.g. ~/mac-sdk/MacOSX.sdk) or .tar.gz archive path",
  )
  parser.add_argument(
    "--from-pkg",
    help="Use an already-downloaded .pkg file instead of downloading (SHA-512 is still verified)",
  )
  parser.add_argument(
    "--tar-root",
    default="MacOSX.sdk",
    help="Top-level directory name when writing a .tar.gz archive (default: MacOSX.sdk)",
  )
  args = parser.parse_args()

  out_path = os.path.abspath(os.path.expanduser(args.output))
  tag, toolchains = sdk_toolchains()
  name, (url, sha512, extract_prefix) = build_sdk_arguments(toolchains)
  is_tar = out_path.endswith((".tar.gz", ".tgz"))

  with tempfile.TemporaryDirectory() as work_dir:
    if args.from_pkg:
      package_path = os.path.abspath(os.path.expanduser(args.from_pkg))
      if file_sha512(package_path) != sha512:
        sys.exit(f"Local package {package_path} does not match expected SHA-512 {sha512}")
      print(f"Using verified local package {package_path} for {name} ({tag})", flush=True)
    else:
      print(f"Fetching {name} ({tag}) from {url}", flush=True)
      package_path = os.path.join(work_dir, "sdk.pkg")
      download_package(url, sha512, package_path)

    if is_tar:
      unpack_sdk_to_tar(package_path, extract_prefix, out_path, tar_root=args.tar_root)
    else:
      unpack_sdk_to_dir(package_path, extract_prefix, out_path)


if __name__ == "__main__":
  main()
