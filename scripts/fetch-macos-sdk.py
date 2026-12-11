#!/usr/bin/env python3
"""Fetch an official MacOSX.sdk directly from Apple's public Command Line Tools CDN on Linux.

Apple serves Command Line Tools packages via swscan.apple.com / swcdn.apple.com without
authentication (the same public catalog used by `xcode-select --install`). This script
downloads CLTools_macOSNMOS_SDK.pkg (~70 MB), verifies the xar Payload checksum, unpacks
pbzx + cpio in pure Python stdlib, and extracts MacOSX<version>.sdk to --out.

With --swift-out, it also downloads CLTools_Executables.pkg (~330 MB) from the same CLT release
and extracts only the Swift pieces a Linux-hosted swiftc needs to target *-apple-macosx: the
toolchain's usr/lib/swift (macosx/ compatibility archives, apinotes, C++ interop headers) and
the matching clang resource directory (builtin headers, libclang_rt.*osx*.a). Executables,
host plugins (Mach-O) and other platforms are skipped. clt-swift.json records the release and
the Apple Swift compiler version of the SDK's swiftinterface files.

Nothing downloaded by this script is committed to or redistributed by ios-linux/ios-on-linux.
By passing --accept-apple-clt-license, the caller confirms acceptance of Apple's Xcode and
Apple SDKs Agreement.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import lzma
import os
import plistlib
import shutil
import struct
import sys
import tempfile
import urllib.request
import xml.etree.ElementTree as ET
import zlib

CATALOG = (
    "https://swscan.apple.com/content/catalogs/others/"
    "index-27-26-15-14-13-12-10.16-10.15-10.14-10.13-10.12-"
    "10.11-10.10-10.9-mountainlion-lion-snowleopard-leopard.merged-1.sucatalog.gz"
)
SDK_PKG = "CLTools_macOSNMOS_SDK.pkg"
EXECUTABLES_PKGS = ("CLTools_Executables.pkg", "CLTools_Executables_Universal.pkg")


def fetch_bytes(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as resp:
        return resp.read()


def list_releases(catalog_url: str) -> list[tuple[object, str, str, int, dict[str, tuple[str, int]]]]:
    """(date, product id, SDK pkg URL, SDK pkg size, {pkg name: (URL, size)}) per CLT release, oldest first."""
    data = fetch_bytes(catalog_url)
    if data[:2] == b"\x1f\x8b":
        data = gzip.decompress(data)
    out = []
    for pid, product in plistlib.loads(data).get("Products", {}).items():
        pkgs = {
            pkg.get("URL", "").rsplit("/", 1)[-1]: (pkg.get("URL", ""), int(pkg.get("Size", 0)))
            for pkg in product.get("Packages", [])
        }
        if SDK_PKG in pkgs:
            url, size = pkgs[SDK_PKG]
            out.append((product.get("PostDate"), pid, url, size, pkgs))
    return sorted(out, key=lambda row: (str(row[0]), row[1]))


def download_file(url: str, expected_size: int, dest: str) -> None:
    with urllib.request.urlopen(url, timeout=120) as resp, open(dest, "wb") as out:
        written = 0
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            out.write(chunk)
            written += len(chunk)
    if expected_size and written != expected_size:
        sys.exit(f"fetch-macos-sdk: {url}: got {written} bytes, catalog expected {expected_size}")


def xar_payload_info(fp) -> tuple[int, int, tuple[str, str]]:
    magic, hsize, _, toc_c, _toc_u = struct.unpack(">4sHHQQ", fp.read(24))
    if magic != b"xar!":
        sys.exit("fetch-macos-sdk: downloaded package is not a valid xar archive")
    fp.seek(hsize)
    toc = ET.fromstring(zlib.decompress(fp.read(toc_c)))
    heap = hsize + toc_c
    for fe in toc.iter("file"):
        if fe.findtext("name") == "Payload":
            data_node = fe.find("data")
            sha_node = data_node.find("archived-checksum")
            return (
                heap + int(data_node.findtext("offset")),
                int(data_node.findtext("length")),
                (sha_node.get("style", "").lower(), sha_node.text.strip()),
            )
    sys.exit("fetch-macos-sdk: no Payload entry found inside xar package")


class PbzxReader(io.RawIOBase):
    """Streaming decoder for Apple pbzx (chunked xz / raw) payloads."""

    def __init__(self, fp, length: int):
        self.fp = fp
        self.left = length
        self.buf = b""
        if fp.read(4) != b"pbzx":
            sys.exit("fetch-macos-sdk: Payload does not have pbzx header")
        fp.read(8)
        self.left -= 12

    def readable(self) -> bool:
        return True

    def readinto(self, target) -> int:
        while not self.buf and self.left > 0:
            _, chunk_len = struct.unpack(">QQ", self.fp.read(16))
            chunk = self.fp.read(chunk_len)
            self.left -= 16 + chunk_len
            self.buf = lzma.decompress(chunk) if chunk[:6] == b"\xfd7zXZ\x00" else chunk
        count = min(len(target), len(self.buf))
        target[:count] = self.buf[:count]
        self.buf = self.buf[count:]
        return count


def extract_tree(stream, dest_parent: str, select) -> None:
    """Extract the cpio entries for which select(name) returns a relative path; stream past the rest."""
    def read_exact(n: int) -> bytes:
        chunks = []
        remaining = n
        while remaining > 0:
            part = stream.read(remaining)
            if not part:
                sys.exit("fetch-macos-sdk: unexpected EOF while reading cpio stream")
            chunks.append(part)
            remaining -= len(part)
        return b"".join(chunks)

    def skip(n: int) -> None:
        while n > 0:
            n -= len(read_exact(min(n, 1 << 20)))

    hardlinks: dict[tuple[int, int], str] = {}
    while True:
        hdr = read_exact(76)
        if hdr[:6] != b"070707":
            sys.exit("fetch-macos-sdk: unexpected cpio header format")
        dev = int(hdr[6:12], 8)
        ino = int(hdr[12:18], 8)
        mode = int(hdr[18:24], 8)
        nlink = int(hdr[36:42], 8)
        namesize = int(hdr[59:65], 8)
        filesize = int(hdr[65:76], 8)
        name = read_exact(namesize)[:-1].decode("utf-8", errors="surrogateescape")
        if name == "TRAILER!!!":
            break
        rel = select(name)
        if not rel:
            skip(filesize)
            continue
        payload = read_exact(filesize)
        out_path = os.path.join(dest_parent, rel)
        kind = mode & 0o170000
        if kind == 0o040000:
            os.makedirs(out_path, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        if kind == 0o120000:
            if os.path.lexists(out_path):
                os.unlink(out_path)
            os.symlink(payload.decode("utf-8", errors="surrogateescape"), out_path)
        elif kind == 0o100000:
            if nlink > 1 and not payload and (dev, ino) in hardlinks:
                if os.path.lexists(out_path):
                    os.unlink(out_path)
                os.link(hardlinks[(dev, ino)], out_path)
                continue
            with open(out_path, "wb") as out_fp:
                out_fp.write(payload)
            os.chmod(out_path, (mode & 0o777) | 0o200)
            if nlink > 1:
                hardlinks[(dev, ino)] = out_path


# Swift pieces of CommandLineTools/usr/lib that a Linux swiftc needs as its macOS -resource-dir.
SWIFT_KEEP = ("swift/macosx/", "swift/apinotes/", "swift/shims/", "swift/swiftToCxx/")


def select_clt_swift(name: str) -> str | None:
    marker = "/CommandLineTools/usr/lib/"
    idx = name.find(marker)
    if idx < 0:
        return None
    rel = name[idx + len(marker):]
    if rel in ("swift", "clang", "swift/clang") or rel.startswith(SWIFT_KEEP) or rel.rstrip("/") in (
        k.rstrip("/") for k in SWIFT_KEEP
    ):
        return rel
    parts = rel.split("/")
    # clang/<version>/include/... and clang/<version>/lib/darwin/libclang_rt.*osx*.a
    if parts[0] == "clang" and len(parts) >= 2:
        if len(parts) == 2 or parts[2] == "include":
            return rel
        if parts[2] == "lib" and (len(parts) <= 4 and (len(parts) == 3 or parts[3] == "darwin")):
            return rel
        if parts[2] == "lib" and len(parts) == 5 and parts[3] == "darwin" and "osx" in parts[4]:
            return rel
    return None


def swift_compiler_version(sdk_dir: str) -> tuple[str, str]:
    """(public version, swiftlang build) from the SDK stdlib's swiftinterface header."""
    import glob
    import re
    for path in sorted(glob.glob(os.path.join(sdk_dir, "usr/lib/swift/Swift.swiftmodule/*-apple-macos.swiftinterface"))):
        with open(path, encoding="utf-8", errors="replace") as fp:
            head = fp.read(4096)
        m = re.search(r"swift-compiler-version: Apple Swift version ([0-9]+(?:\.[0-9]+){1,2})\S*.*?\((swiftlang-[0-9.]+)", head)
        if m:
            return m.group(1), m.group(2)
    sys.exit(f"fetch-macos-sdk: cannot read the Swift compiler version from {sdk_dir}/usr/lib/swift/Swift.swiftmodule")


def fetch_payload(url: str, size: int, tmp: str, name: str, dest_parent: str, select) -> None:
    pkg_path = os.path.join(tmp, name)
    download_file(url, size, pkg_path)
    with open(pkg_path, "rb") as fp:
        off, length, (alg, expected_digest) = xar_payload_info(fp)
        if alg in ("sha1", "sha256", "sha512"):
            fp.seek(off)
            hasher = hashlib.new(alg)
            remaining = length
            while remaining > 0:
                chunk = fp.read(min(1 << 20, remaining))
                if not chunk:
                    break
                hasher.update(chunk)
                remaining -= len(chunk)
            if hasher.hexdigest() != expected_digest:
                sys.exit(f"fetch-macos-sdk: {name}: xar Payload checksum mismatch")
        fp.seek(off)
        os.makedirs(dest_parent, exist_ok=True)
        extract_tree(io.BufferedReader(PbzxReader(fp, length), 1 << 20), dest_parent, select)
    os.unlink(pkg_path)


def extract_sdk_tree(stream, dest_parent: str) -> list[str]:
    def read_exact(n: int) -> bytes:
        chunks = []
        remaining = n
        while remaining > 0:
            part = stream.read(remaining)
            if not part:
                sys.exit("fetch-macos-sdk: unexpected EOF while reading cpio stream")
            chunks.append(part)
            remaining -= len(part)
        return b"".join(chunks)

    marker = "/CommandLineTools/SDKs/"
    sdk_names: set[str] = set()
    hardlinks: dict[tuple[int, int], str] = {}
    while True:
        hdr = read_exact(76)
        if hdr[:6] != b"070707":
            sys.exit("fetch-macos-sdk: unexpected cpio header format")
        dev = int(hdr[6:12], 8)
        ino = int(hdr[12:18], 8)
        mode = int(hdr[18:24], 8)
        nlink = int(hdr[36:42], 8)
        namesize = int(hdr[59:65], 8)
        filesize = int(hdr[65:76], 8)
        name = read_exact(namesize)[:-1].decode("utf-8", errors="surrogateescape")
        if name == "TRAILER!!!":
            break
        payload = read_exact(filesize)
        idx = name.find(marker)
        if idx < 0:
            continue
        rel = name[idx + len(marker):]
        if not rel:
            continue
        sdk_names.add(rel.split("/", 1)[0])
        out_path = os.path.join(dest_parent, rel)
        kind = mode & 0o170000
        if kind == 0o040000:
            os.makedirs(out_path, exist_ok=True)
            continue
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        if kind == 0o120000:
            if os.path.lexists(out_path):
                os.unlink(out_path)
            os.symlink(payload.decode("utf-8", errors="surrogateescape"), out_path)
        elif kind == 0o100000:
            if nlink > 1 and not payload and (dev, ino) in hardlinks:
                if os.path.lexists(out_path):
                    os.unlink(out_path)
                os.link(hardlinks[(dev, ino)], out_path)
                continue
            with open(out_path, "wb") as out_fp:
                out_fp.write(payload)
            os.chmod(out_path, (mode & 0o777) | 0o200)
            if nlink > 1:
                hardlinks[(dev, ino)] = out_path
    return sorted(sdk_names)


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch MacOSX.sdk from Apple's public CLT catalog.")
    parser.add_argument("--out", required=True, help="Output directory for MacOSX.sdk")
    parser.add_argument("--catalog", default=CATALOG, help="Override Apple software update catalog URL")
    parser.add_argument("--list", action="store_true", help="List available CLT SDK releases and exit")
    parser.add_argument("--force", action="store_true", help="Overwrite existing --out directory")
    parser.add_argument(
        "--swift-out",
        help="Also extract the CLT's macOS Swift resource directory (usr/lib/swift + clang resources) here",
    )
    parser.add_argument(
        "--accept-apple-clt-license",
        action="store_true",
        help="Required opt-in confirming acceptance of Apple's Xcode & Apple SDKs Agreement",
    )
    args = parser.parse_args()

    entries = list_releases(args.catalog)
    if not entries:
        sys.exit("fetch-macos-sdk: no Command Line Tools SDK package found in catalog")

    if args.list:
        for date, pid, url, size, _ in entries:
            print(f"{date}  {pid}  {size >> 20} MB  {url}")
        return 0

    if not args.accept_apple_clt_license:
        sys.exit(
            "fetch-macos-sdk: pass --accept-apple-clt-license to confirm acceptance of Apple's "
            "Xcode and Apple SDKs Agreement before fetching MacOSX.sdk from swcdn.apple.com."
        )

    out_dir = os.path.abspath(args.out)
    if os.path.lexists(out_dir) and not args.force:
        print(f"fetch-macos-sdk: {out_dir} already exists (use --force to replace)", file=sys.stderr)
        return 0

    date, pid, url, size, pkgs = entries[-1]
    print(f"fetch-macos-sdk: downloading Apple CLT {pid} ({date}, {size >> 20} MB)...", file=sys.stderr)
    os.makedirs(os.path.dirname(out_dir), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(out_dir), prefix=".macos-sdk.") as tmp:
        pkg_path = os.path.join(tmp, SDK_PKG)
        download_file(url, size, pkg_path)
        with open(pkg_path, "rb") as fp:
            off, length, (alg, expected_digest) = xar_payload_info(fp)
            if alg in ("sha1", "sha256", "sha512"):
                fp.seek(off)
                hasher = hashlib.new(alg)
                remaining = length
                while remaining > 0:
                    chunk = fp.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    hasher.update(chunk)
                    remaining -= len(chunk)
                if hasher.hexdigest() != expected_digest:
                    sys.exit("fetch-macos-sdk: xar Payload checksum mismatch")
            fp.seek(off)
            sdk_root_tmp = os.path.join(tmp, "SDKs")
            os.makedirs(sdk_root_tmp, exist_ok=True)
            names = extract_sdk_tree(io.BufferedReader(PbzxReader(fp, length), 1 << 20), sdk_root_tmp)
        real_sdks = [
            s for s in names
            if os.path.isdir(os.path.join(sdk_root_tmp, s))
            and not os.path.islink(os.path.join(sdk_root_tmp, s))
            and s != "MacOSX.sdk"
        ]
        if not real_sdks:
            sys.exit(f"fetch-macos-sdk: no versioned MacOSX*.sdk extracted ({names})")
        best = max(real_sdks, key=lambda s: [int(x) for x in s[6:-4].split(".") if x.isdigit()])
        if os.path.lexists(out_dir):
            if os.path.isdir(out_dir) and not os.path.islink(out_dir):
                shutil.rmtree(out_dir)
            else:
                os.unlink(out_dir)
        os.rename(os.path.join(sdk_root_tmp, best), out_dir)
    print(f"fetch-macos-sdk: extracted {best} -> {out_dir}", file=sys.stderr)
    if args.swift_out:
        fetch_clt_swift(args.swift_out, pkgs, pid, str(date), out_dir)
    return 0


def fetch_clt_swift(swift_out: str, pkgs: dict[str, tuple[str, int]], pid: str, date: str, sdk_dir: str) -> None:
    import json
    names = [n for n in EXECUTABLES_PKGS if n in pkgs]
    if not names:
        sys.exit(f"fetch-macos-sdk: CLT {pid} has no {' or '.join(EXECUTABLES_PKGS)} for the Swift resources")
    url, size = pkgs[names[0]]
    swift_out = os.path.abspath(swift_out)
    print(f"fetch-macos-sdk: downloading {names[0]} from CLT {pid} ({size >> 20} MB) for Swift resources...",
          file=sys.stderr)
    with tempfile.TemporaryDirectory(dir=os.path.dirname(swift_out), prefix=".clt-swift.") as tmp:
        staged = os.path.join(tmp, "lib")
        fetch_payload(url, size, tmp, names[0], staged, select_clt_swift)
        resource = os.path.join(staged, "swift")
        if not os.path.isdir(os.path.join(resource, "macosx")):
            sys.exit(f"fetch-macos-sdk: {names[0]} has no usr/lib/swift/macosx")
        clang = os.path.join(resource, "clang")
        if not os.path.isdir(os.path.join(clang, "include")):
            sys.exit(f"fetch-macos-sdk: {names[0]}: usr/lib/swift/clang does not lead to clang builtin headers")
        version, build = swift_compiler_version(sdk_dir)
        with open(os.path.join(staged, "clt-swift.json"), "w") as fp:
            json.dump({"clt_product": pid, "clt_date": date, "package": names[0],
                       "swift_version": version, "swiftlang": build,
                       "sdk": os.path.basename(os.path.realpath(sdk_dir))}, fp, indent=2)
            fp.write("\n")
        if os.path.lexists(swift_out):
            shutil.rmtree(swift_out)
        os.rename(staged, swift_out)
    print(f"fetch-macos-sdk: extracted CLT Swift {version} ({build}) resources -> {swift_out}/swift", file=sys.stderr)


if __name__ == "__main__":
    raise SystemExit(main())
