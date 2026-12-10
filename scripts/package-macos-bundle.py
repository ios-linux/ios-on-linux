#!/usr/bin/env python3
"""Assemble, sign (rcodesign), and package (.app / .dmg / .pkg) macOS apps on Linux.

Runs 100% on Ubuntu Linux (ubuntu-24.04) with zero macOS host dependencies:
  - Universal (fat) Mach-O creation via `llvm-lipo`
  - Standard `.app` bundle layout (`Contents/MacOS`, `Contents/Resources`, `Info.plist`, `PkgInfo`)
  - Code signing via `rcodesign` (ad-hoc or Developer ID `.p12`)
  - Hybrid HFS+/ISO `.dmg` creation via `xorriso` / `genisoimage`
  - Standard Apple flat component `.pkg` creation (pure-Python xar v1 + gzipped odc cpio Payload + PackageInfo)
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path


def run(cmd: list[str], cwd: str | None = None, env: dict[str, str] | None = None) -> None:
    print(f"+ {' '.join(cmd)}", flush=True)
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def find_lipo() -> str:
    for cand in ("llvm-lipo-18", "llvm-lipo", "lipo"):
        found = shutil.which(cand)
        if found:
            return found
    sys.exit("package-macos-bundle: llvm-lipo not found on PATH (install llvm-18)")


def assemble_app_bundle(
    app_name: str,
    bundle_id: str,
    version: str,
    min_macos: str,
    executable_path: Path,
    out_dir: Path,
    info_plist: Path | None,
    resources_dir: Path | None,
) -> Path:
    app_dir = out_dir / f"{app_name}.app"
    if app_dir.exists():
        shutil.rmtree(app_dir)
    macos_dir = app_dir / "Contents" / "MacOS"
    res_dir = app_dir / "Contents" / "Resources"
    macos_dir.mkdir(parents=True, exist_ok=True)
    res_dir.mkdir(parents=True, exist_ok=True)

    dest_exe = macos_dir / app_name
    shutil.copy2(executable_path, dest_exe)
    os.chmod(dest_exe, 0o755)

    if resources_dir and resources_dir.is_dir():
        for item in resources_dir.iterdir():
            dst = res_dir / item.name
            if item.is_dir():
                shutil.copytree(item, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(item, dst)

    (app_dir / "Contents" / "PkgInfo").write_bytes(b"APPL????")

    plist_dst = app_dir / "Contents" / "Info.plist"
    if info_plist and info_plist.is_file():
        shutil.copy2(info_plist, plist_dst)
    else:
        plist_data = {
            "CFBundleDevelopmentRegion": "en",
            "CFBundleExecutable": app_name,
            "CFBundleIdentifier": bundle_id,
            "CFBundleInfoDictionaryVersion": "6.0",
            "CFBundleName": app_name,
            "CFBundlePackageType": "APPL",
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
            "LSMinimumSystemVersion": min_macos,
            "NSHighResolutionCapable": True,
        }
        with open(plist_dst, "wb") as fp:
            plistlib.dump(plist_data, fp, fmt=plistlib.FMT_XML)
    return app_dir


def sign_bundle(
    app_dir: Path,
    sign_mode: str,
    p12_path: Path | None,
    p12_password_env: str | None,
    entitlements: Path | None,
) -> None:
    if sign_mode == "none":
        return
    rcodesign = shutil.which("rcodesign")
    if not rcodesign:
        sys.exit("package-macos-bundle: rcodesign not found on PATH (run actions/setup-toolchain)")

    cmd = [rcodesign, "sign"]
    env = {k: v for k, v in os.environ.items() if k != "RCODESIGN_BIN"}
    if sign_mode == "p12":
        if not p12_path or not p12_path.is_file():
            sys.exit("package-macos-bundle: --sign-mode p12 requires --p12-path")
        cmd.extend(["--p12-file", str(p12_path)])
        if p12_password_env:
            pw = env.get(p12_password_env, "")
            if pw:
                cmd.extend(["--p12-password", pw])
        cmd.extend(["--code-signature-flags", "runtime"])
    elif sign_mode != "adhoc":
        sys.exit(f"package-macos-bundle: unsupported --sign-mode {sign_mode!r}")

    if entitlements and entitlements.is_file():
        cmd.extend(["--entitlements-xml-path", str(entitlements)])

    cmd.append(str(app_dir))
    run(cmd, env=env)


def build_dmg(app_dir: Path, dmg_path: Path, volume_name: str) -> None:
    if dmg_path.exists():
        dmg_path.unlink()
    with tempfile.TemporaryDirectory(prefix="dmg-stage.") as stage:
        stage_dir = Path(stage)
        shutil.copytree(app_dir, stage_dir / app_dir.name, symlinks=True)
        os.symlink("/Applications", stage_dir / "Applications")

        xorriso = shutil.which("xorriso")
        geniso = shutil.which("genisoimage") or shutil.which("mkisofs")
        if xorriso:
            run([
                xorriso, "-as", "mkisofs",
                "-V", volume_name,
                "-hfsplus",
                "-r", "-J",
                "-o", str(dmg_path),
                str(stage_dir),
            ])
        elif geniso:
            run([
                geniso,
                "-V", volume_name,
                "-D", "-R", "-apple", "-no-pad",
                "-o", str(dmg_path),
                str(stage_dir),
            ])
        else:
            sys.exit("package-macos-bundle: neither xorriso nor genisoimage found (install xorriso)")


def _make_odc_cpio_gz(root_dir: Path) -> tuple[bytes, int, int]:
    """Create a gzip-compressed POSIX odc (070707) cpio archive for Apple flat .pkg Payload."""
    buf = bytearray()
    nfiles = 0
    total_bytes = 0
    ino = 1

    def emit(rel_path: str, st: os.stat_result, data: bytes) -> None:
        nonlocal ino
        name_bytes = rel_path.encode("utf-8") + b"\x00"
        hdr = (
            f"070707"
            f"{0:06o}"
            f"{ino & 0o777777:06o}"
            f"{st.st_mode & 0o777777:06o}"
            f"{0:06o}"
            f"{0:06o}"
            f"{1:06o}"
            f"{0:06o}"
            f"{int(st.st_mtime) & 0o77777777777:011o}"
            f"{len(name_bytes):06o}"
            f"{len(data):011o}"
        ).encode("ascii")
        buf.extend(hdr)
        buf.extend(name_bytes)
        buf.extend(data)
        ino += 1

    root_st = os.lstat(root_dir)
    emit(".", root_st, b"")
    for cur, dirs, files in os.walk(root_dir):
        dirs.sort()
        files.sort()
        cur_p = Path(cur)
        for name in dirs + files:
            full = cur_p / name
            rel = "./" + full.relative_to(root_dir).as_posix()
            st = os.lstat(full)
            nfiles += 1
            if full.is_symlink():
                target = os.readlink(full).encode("utf-8")
                emit(rel, st, target)
            elif full.is_dir():
                emit(rel, st, b"")
            else:
                raw = full.read_bytes()
                total_bytes += len(raw)
                emit(rel, st, raw)

    trailer = b"TRAILER!!!\x00"
    buf.extend(f"07070700000000000000000000000000000000000100000000000000000{len(trailer):06o}00000000000".encode("ascii"))
    buf.extend(trailer)
    return gzip.compress(bytes(buf), compresslevel=6), nfiles, (total_bytes + 1023) // 1024


def _write_xar(out_path: Path, entries: list[tuple[str, bytes]]) -> None:
    """Write a standards-compliant Apple xar! v1 archive (TOC + heap) in pure Python."""
    xar_el = ET.Element("xar")
    toc_el = ET.SubElement(xar_el, "toc")

    heap = bytearray()
    for idx, (name, raw) in enumerate(entries, start=1):
        offset = len(heap)
        heap.extend(raw)
        sha1_hex = hashlib.sha1(raw).hexdigest()

        fe = ET.SubElement(toc_el, "file", id=str(idx))
        ET.SubElement(fe, "name").text = name
        ET.SubElement(fe, "type").text = "file"
        ET.SubElement(fe, "mode").text = "0644"
        data_el = ET.SubElement(fe, "data")
        ET.SubElement(data_el, "offset").text = str(offset)
        ET.SubElement(data_el, "size").text = str(len(raw))
        ET.SubElement(data_el, "length").text = str(len(raw))
        ET.SubElement(data_el, "encoding", style="application/octet-stream")
        ET.SubElement(data_el, "extracted-checksum", style="sha1").text = sha1_hex
        ET.SubElement(data_el, "archived-checksum", style="sha1").text = sha1_hex

    toc_xml = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(xar_el, encoding="utf-8")
    toc_compressed = zlib.compress(toc_xml, level=6)
    toc_sha1 = hashlib.sha1(toc_compressed).digest()

    # Checksum block sits at heap offset 0, so shift file offsets by len(toc_sha1)
    csum_el = ET.SubElement(toc_el, "checksum", style="sha1")
    ET.SubElement(csum_el, "offset").text = "0"
    ET.SubElement(csum_el, "size").text = str(len(toc_sha1))
    for fe in toc_el.findall("file"):
        off_el = fe.find("data/offset")
        off_el.text = str(int(off_el.text) + len(toc_sha1))

    toc_xml = b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(xar_el, encoding="utf-8")
    toc_compressed = zlib.compress(toc_xml, level=6)
    toc_sha1 = hashlib.sha1(toc_compressed).digest()

    # xar header: magic(4), size(2)=28, version(2)=1, toc_len_c(8), toc_len_u(8), csum_alg(4)=1(SHA1)
    header = struct.pack(">4sHHQQI", b"xar!", 28, 1, len(toc_compressed), len(toc_xml), 1)
    with open(out_path, "wb") as fp:
        fp.write(header)
        fp.write(toc_compressed)
        fp.write(toc_sha1)
        fp.write(heap)


def build_pkg(app_dir: Path, pkg_path: Path, bundle_id: str, version: str) -> None:
    if pkg_path.exists():
        pkg_path.unlink()
    with tempfile.TemporaryDirectory(prefix="pkg-stage.") as stage:
        root = Path(stage) / "root"
        (root / "Applications").mkdir(parents=True)
        shutil.copytree(app_dir, root / "Applications" / app_dir.name, symlinks=True)
        payload_gz, nfiles, install_kbytes = _make_odc_cpio_gz(root)

    pkg_info = (
        f'<?xml version="1.0" encoding="utf-8"?>\n'
        f'<pkg-info format-version="2" identifier="{bundle_id}" version="{version}" '
        f'install-location="/" auth="root">\n'
        f'  <payload numberOfFiles="{nfiles}" installKBytes="{install_kbytes}"/>\n'
        f'  <bundle-version>\n'
        f'    <bundle id="{bundle_id}" CFBundleIdentifier="{bundle_id}" '
        f'path="./Applications/{app_dir.name}" CFBundleShortVersionString="{version}" '
        f'CFBundleVersion="{version}"/>\n'
        f'  </bundle-version>\n'
        f'</pkg-info>\n'
    ).encode("utf-8")

    _write_xar(pkg_path, [("PackageInfo", pkg_info), ("Payload", payload_gz)])


def main() -> int:
    ap = argparse.ArgumentParser(description="Assemble, sign, and package macOS .app/.dmg/.pkg on Linux.")
    ap.add_argument("--app-name", required=True, help="Application name (without .app)")
    ap.add_argument("--bundle-id", required=True, help="CFBundleIdentifier")
    ap.add_argument("--version", default="1.0.0", help="CFBundleShortVersionString / CFBundleVersion")
    ap.add_argument("--min-macos", default="15.0", help="LSMinimumSystemVersion")
    ap.add_argument("--arm64-bin", type=Path, help="Path to aarch64-apple-darwin Mach-O executable")
    ap.add_argument("--x86-64-bin", type=Path, help="Path to x86_64-apple-darwin Mach-O executable")
    ap.add_argument("--app-bundle", type=Path, help="Existing .app bundle directory to sign/package")
    ap.add_argument("--info-plist", type=Path, help="Custom Info.plist path")
    ap.add_argument("--resources", type=Path, help="Optional directory copied into Contents/Resources")
    ap.add_argument("--out-dir", type=Path, required=True, help="Output directory")
    ap.add_argument("--sign-mode", choices=["adhoc", "p12", "none"], default="adhoc")
    ap.add_argument("--p12-path", type=Path, help="Path to Developer ID .p12 when --sign-mode=p12")
    ap.add_argument("--p12-password-env", default="APPLE_P12_PASSWORD")
    ap.add_argument("--entitlements", type=Path, help="Optional entitlements.plist for rcodesign")
    ap.add_argument("--make-dmg", action="store_true", help="Build a .dmg disk image")
    ap.add_argument("--make-pkg", action="store_true", help="Build a flat .pkg installer")
    args = ap.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)

    if args.app_bundle:
        app_dir = args.out_dir / f"{args.app_name}.app"
        if app_dir.exists():
            shutil.rmtree(app_dir)
        shutil.copytree(args.app_bundle, app_dir, symlinks=True)
    else:
        bins = [p for p in (args.arm64_bin, args.x86_64_bin) if p is not None]
        if not bins:
            sys.exit("package-macos-bundle: provide --arm64-bin, --x86-64-bin, or --app-bundle")
        for b in bins:
            if not b.is_file():
                sys.exit(f"package-macos-bundle: binary not found: {b}")
        with tempfile.TemporaryDirectory(prefix="lipo.") as tmp:
            if len(bins) == 2:
                lipo = find_lipo()
                exe_path = Path(tmp) / args.app_name
                run([lipo, "-create", str(bins[0]), str(bins[1]), "-output", str(exe_path)])
            else:
                exe_path = bins[0]
            app_dir = assemble_app_bundle(
                app_name=args.app_name,
                bundle_id=args.bundle_id,
                version=args.version,
                min_macos=args.min_macos,
                executable_path=exe_path,
                out_dir=args.out_dir,
                info_plist=args.info_plist,
                resources_dir=args.resources,
            )

    sign_bundle(app_dir, args.sign_mode, args.p12_path, args.p12_password_env, args.entitlements)
    print(f"APP_BUNDLE={app_dir}")

    if args.make_dmg:
        dmg_path = args.out_dir / f"{args.app_name}.dmg"
        build_dmg(app_dir, dmg_path, args.app_name)
        print(f"DMG_PATH={dmg_path}")

    if args.make_pkg:
        pkg_path = args.out_dir / f"{args.app_name}.pkg"
        build_pkg(app_dir, pkg_path, args.bundle_id, args.version)
        print(f"PKG_PATH={pkg_path}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
