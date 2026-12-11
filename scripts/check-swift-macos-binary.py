#!/usr/bin/env python3
"""Check a Linux-built Swift macOS executable without a Mac.

For every slice of a (universal) Mach-O: the architecture set matches --arch, the file is MH_EXECUTE,
LC_BUILD_VERSION is macOS with the expected minos and an SDK version at least that high, every loaded
dylib lives in the OS (/usr/lib or /System/Library), the Swift runtime comes from /usr/lib/swift,
and nothing loads through @rpath (other rpaths are reported). With --signed, every slice carries a code signature whose SHA-256
CodeDirectory matches the slice's code pages; --hardened-runtime also requires the runtime flag.
(rcodesign's own `verify` is documented as unreliable, and it rejects ad hoc signatures.)
"""
from __future__ import annotations

import argparse
import hashlib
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
CSMAGIC_EMBEDDED_SIGNATURE, CSMAGIC_CODEDIRECTORY = 0xFADE0CC0, 0xFADE0C02
CS_ADHOC, CS_RUNTIME = 0x2, 0x10000
CS_HASHTYPE_SHA256 = 2


def check_signature(data: bytes, offset: int, dataoff: int, arch: str, runtime: bool) -> tuple[str, list[str]]:
    """Recompute the code-page hashes of every SHA-256 CodeDirectory in the slice's signature."""
    base = offset + dataoff
    magic, _, count = struct.unpack_from(">III", data, base)
    if magic != CSMAGIC_EMBEDDED_SIGNATURE:
        return "", [f"{arch}: signature superblob magic 0x{magic:08x}"]
    errors: list[str] = []
    described = []
    checked = 0
    for i in range(count):
        _, blob = struct.unpack_from(">II", data, base + 12 + 8 * i)
        cd = base + blob
        if struct.unpack_from(">I", data, cd)[0] != CSMAGIC_CODEDIRECTORY:
            continue
        (_, _, _, flags, hash_offset, ident_offset, _, n_code, code_limit, hash_size, hash_type, _,
         page_shift) = struct.unpack_from(">IIIIIIIIIBBBB", data, cd)
        identifier = cstring(data, cd + ident_offset, cd + hash_offset)
        if hash_type != CS_HASHTYPE_SHA256:
            continue
        checked += 1
        page = 1 << page_shift if page_shift else code_limit
        for slot in range(n_code):
            start = slot * page
            chunk = data[offset + start: offset + min(start + page, code_limit)]
            want = data[cd + hash_offset + slot * hash_size: cd + hash_offset + (slot + 1) * hash_size]
            if hashlib.sha256(chunk).digest()[:hash_size] != want:
                errors.append(f"{arch}: code page {slot} does not match its CodeDirectory hash")
                break
        if n_code != (code_limit + page - 1) // page:
            errors.append(f"{arch}: CodeDirectory covers {n_code} pages, codeLimit {code_limit} needs more")
        if runtime and not flags & CS_RUNTIME:
            errors.append(f"{arch}: CodeDirectory flags 0x{flags:x} lack the hardened runtime (0x10000)")
        described.append(f"{identifier} sha256 flags=0x{flags:x}"
                         + (" adhoc" if flags & CS_ADHOC else "") + (" runtime" if flags & CS_RUNTIME else "")
                         + f" {n_code} pages")
    if not checked:
        errors.append(f"{arch}: no SHA-256 CodeDirectory")
    return "; ".join(described), errors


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


def check_slice(data: bytes, offset: int, minos: str, signed: bool,
                runtime: bool) -> tuple[str, str, list[str], list[str]]:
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
    signature = None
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
                # Harmless when nothing loads via @rpath (every dylib must be an absolute system path,
                # checked below); SwiftPM adds its toolchain's back-deployment dir, as it does on a Mac.
                print(f"warning: {arch}: LC_RPATH {rpath} (unused: no @rpath dylib loads)", file=sys.stderr)
        elif cmd == LC_BUILD_VERSION:
            build = struct.unpack_from("<III", data, pos + 8)
        elif cmd == LC_CODE_SIGNATURE:
            signature = struct.unpack_from("<II", data, pos + 8)[0]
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
    summary = (f"{arch}: platform macOS minos {version(build[1])} sdk {version(build[2])}"
               if build else f"{arch}: no build version")
    if signed:
        if signature is None:
            errors.append(f"{arch}: no LC_CODE_SIGNATURE")
        else:
            described, signature_errors = check_signature(data, offset, signature, arch, runtime)
            errors += signature_errors
            summary += f"; signature {described}"
    return arch, summary, [d + (" (weak)" if d in weak else "") for d in dylibs], errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("binary")
    parser.add_argument("--arch", action="append", required=True, help="Expected slice (repeat)")
    parser.add_argument("--minos", required=True, help="Expected deployment target, e.g. 13.0")
    parser.add_argument("--signed", action="store_true", help="Require a valid code signature in every slice")
    parser.add_argument("--hardened-runtime", action="store_true", help="With --signed: require the runtime flag")
    args = parser.parse_args()
    with open(args.binary, "rb") as fp:
        data = fp.read()
    errors: list[str] = []
    seen: list[str] = []
    for offset, _ in slices(data):
        arch, summary, dylibs, slice_errors = check_slice(data, offset, args.minos, args.signed, args.hardened_runtime)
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
              + ("; code signature hashes verified" if args.signed else "")
              + ("; hardened runtime" if args.hardened_runtime else ""))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
