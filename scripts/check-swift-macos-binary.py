#!/usr/bin/env python3
"""Check a Linux-built Swift macOS executable without a Mac.

For every slice of a (universal) Mach-O: the architecture set matches --arch, the file is MH_EXECUTE,
LC_BUILD_VERSION is macOS with the expected minos and an SDK version at least that high, every loaded
dylib lives in the OS (/usr/lib or /System/Library), the Swift runtime comes from /usr/lib/swift,
rpaths stay in /usr/lib/swift, and (with --signed) an LC_CODE_SIGNATURE is present.
"""
from __future__ import annotations

import argparse
import struct
import sys

FAT_MAGIC, FAT_MAGIC_64, MH_MAGIC_64 = 0xCAFEBABE, 0xCAFEBABF, 0xFEEDFACF
CPUS = {0x0100000C: "arm64", 0x01000007: "x86_64"}
MH_EXECUTE = 2
PLATFORM_MACOS = 1
LC_REQ_DYLD = 0x80000000
LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB = 0x0C, 0x18 | LC_REQ_DYLD, 0x1F | LC_REQ_DYLD
LC_RPATH, LC_CODE_SIGNATURE, LC_BUILD_VERSION = 0x1C | LC_REQ_DYLD, 0x1D, 0x32
SYSTEM_PREFIXES = ("/usr/lib/", "/System/Library/")


def version(value: int) -> str:
    return f"{value >> 16}.{(value >> 8) & 0xFF}"


def cstring(data: bytes, start: int, end: int) -> str:
    return data[start:end].split(b"\0", 1)[0].decode()


def slices(data: bytes) -> list[tuple[int, int]]:
    magic = struct.unpack_from(">I", data)[0]
    if magic in (FAT_MAGIC, FAT_MAGIC_64):
        count = struct.unpack_from(">I", data, 4)[0]
        out = []
        for i in range(count):
            if magic == FAT_MAGIC:
                _, _, offset, size, _ = struct.unpack_from(">iiIII", data, 8 + 20 * i)
            else:
                _, _, offset, size, _, _ = struct.unpack_from(">iiQQII", data, 8 + 32 * i)
            out.append((offset, size))
        return out
    return [(0, len(data))]


def check_slice(data: bytes, offset: int, minos: str, signed: bool) -> tuple[str, str, list[str], list[str]]:
    errors: list[str] = []
    magic, cpu, _, filetype, ncmds, sizeofcmds = struct.unpack_from("<IiiIII", data, offset)
    if magic != MH_MAGIC_64:
        return "?", "?", [], [f"slice at {offset}: not a 64-bit little-endian Mach-O (0x{magic:08x})"]
    arch = CPUS.get(cpu & 0xFFFFFFFF, f"cpu 0x{cpu & 0xFFFFFFFF:08x}")
    if filetype != MH_EXECUTE:
        errors.append(f"{arch}: filetype {filetype}, expected MH_EXECUTE")
    dylibs: list[str] = []
    weak: set[str] = set()
    build = None
    has_signature = False
    pos = offset + 32
    for _ in range(ncmds):
        cmd, size = struct.unpack_from("<II", data, pos)
        if cmd in (LC_LOAD_DYLIB, LC_LOAD_WEAK_DYLIB, LC_REEXPORT_DYLIB):
            name = cstring(data, pos + struct.unpack_from("<I", data, pos + 8)[0], pos + size)
            dylibs.append(name)
            if cmd == LC_LOAD_WEAK_DYLIB:
                weak.add(name)
        elif cmd == LC_RPATH:
            rpath = cstring(data, pos + struct.unpack_from("<I", data, pos + 8)[0], pos + size)
            if not rpath.startswith("/usr/lib/swift"):
                errors.append(f"{arch}: LC_RPATH {rpath} outside /usr/lib/swift")
        elif cmd == LC_BUILD_VERSION:
            build = struct.unpack_from("<III", data, pos + 8)
        elif cmd == LC_CODE_SIGNATURE:
            has_signature = True
        pos += size
    if pos > offset + 32 + sizeofcmds:
        errors.append(f"{arch}: load commands overrun sizeofcmds")
    if build is None:
        errors.append(f"{arch}: no LC_BUILD_VERSION")
    else:
        platform, min_version, sdk_version = build
        if platform != PLATFORM_MACOS:
            errors.append(f"{arch}: LC_BUILD_VERSION platform {platform}, expected 1 (macOS)")
        if version(min_version) != minos:
            errors.append(f"{arch}: minos {version(min_version)}, expected {minos}")
        if sdk_version < min_version:
            errors.append(f"{arch}: sdk {version(sdk_version)} is older than minos {version(min_version)}")
    for dylib in dylibs:
        if not dylib.startswith(SYSTEM_PREFIXES):
            errors.append(f"{arch}: links non-system dylib {dylib}")
    swift = [d for d in dylibs if "/libswift" in d]
    if not any(d == "/usr/lib/swift/libswiftCore.dylib" for d in swift):
        errors.append(f"{arch}: does not link /usr/lib/swift/libswiftCore.dylib")
    for dylib in swift:
        if not dylib.startswith("/usr/lib/swift/"):
            errors.append(f"{arch}: Swift runtime {dylib} not from /usr/lib/swift")
    if signed and not has_signature:
        errors.append(f"{arch}: no LC_CODE_SIGNATURE")
    summary = (f"{arch}: platform macOS minos {version(build[1])} sdk {version(build[2])}"
               if build else f"{arch}: no build version")
    return arch, summary, [d + (" (weak)" if d in weak else "") for d in dylibs], errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("binary")
    parser.add_argument("--arch", action="append", required=True, help="Expected slice (repeat)")
    parser.add_argument("--minos", required=True, help="Expected deployment target, e.g. 13.0")
    parser.add_argument("--signed", action="store_true", help="Require LC_CODE_SIGNATURE in every slice")
    args = parser.parse_args()
    with open(args.binary, "rb") as fp:
        data = fp.read()
    errors: list[str] = []
    seen: list[str] = []
    for offset, _ in slices(data):
        arch, summary, dylibs, slice_errors = check_slice(data, offset, args.minos, args.signed)
        seen.append(arch)
        errors += slice_errors
        print(f"{args.binary} [{summary}]")
        for dylib in dylibs:
            print(f"  {dylib}")
    if sorted(seen) != sorted(args.arch):
        errors.append(f"architectures {sorted(seen)}, expected {sorted(args.arch)}")
    for error in errors:
        print(f"ERROR: {error}", file=sys.stderr)
    if not errors:
        print(f"OK: {', '.join(seen)}; macOS minos {args.minos}; system-only dylibs"
              + ("; signed" if args.signed else ""))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
