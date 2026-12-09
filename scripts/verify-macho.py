#!/usr/bin/env python3
"""Minimal zero-dependency Mach-O 64-bit ARM64 & LC_BUILD_VERSION verifier."""
from pathlib import Path
import struct
import sys

MH_MAGIC_64 = 0xFEEDFACF
CPU_TYPE_ARM64 = 0x0100000C
LC_BUILD_VERSION = 0x32
PLATFORM_NAMES = {
    1: "macOS",
    2: "iOS",
    7: "iOSSimulator",
}


def inspect(path: Path) -> dict:
    data = path.read_bytes()
    if len(data) < 32:
        raise ValueError(f"{path}: truncated Mach-O header")
    magic, cputype, cpusubtype, filetype, ncmds, sizeofcmds, flags, _ = struct.unpack_from("<IIIIIIII", data, 0)
    if magic != MH_MAGIC_64:
        raise ValueError(f"{path}: expected MH_MAGIC_64 (0x{MH_MAGIC_64:x}), got 0x{magic:x}")
    if cputype != CPU_TYPE_ARM64:
        raise ValueError(f"{path}: expected CPU_TYPE_ARM64 (0x{CPU_TYPE_ARM64:x}), got 0x{cputype:x}")
    platform = None
    off = 32
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, off)
        if cmd == LC_BUILD_VERSION and cmdsize >= 24:
            plat_id = struct.unpack_from("<I", data, off + 8)[0]
            platform = PLATFORM_NAMES.get(plat_id, f"unknown({plat_id})")
        off += cmdsize
    if platform is None:
        raise ValueError(f"{path}: missing LC_BUILD_VERSION load command")
    return {
        "file": path.name,
        "magic": f"0x{magic:x}",
        "arch": "arm64",
        "platform": platform,
        "bytes": len(data),
    }


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: verify-macho.py <obj1.o> [obj2.o ...]", file=sys.stderr)
        return 2
    for arg in sys.argv[1:]:
        info = inspect(Path(arg))
        print(f"Mach-O OK: {info['file']} arch={info['arch']} platform={info['platform']} ({info['bytes']} B)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
