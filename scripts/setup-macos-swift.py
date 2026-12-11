#!/usr/bin/env python3
"""Install a Linux swiftc that cross-compiles for arm64/x86_64-apple-macosx from Apple CLT pieces.

Inputs come from `fetch-macos-sdk.py --swift-out`: MacOSX.sdk (stdlib and overlay .swiftinterface
files, .tbd stubs, SwiftShims) and the CLT's usr/lib/swift (macosx/ compatibility archives, API
notes) with its clang resource directory. This script adds the swift.org Linux toolchain whose
compiler version matches the SDK's swiftinterface files, checks its PGP signature (or a pinned
SHA-256), and writes:

  <out>/toolchain/usr/bin/swiftc       the Linux compiler (and swift, swift-build, plugins, ...)
  <out>/darwin-clt.artifactbundle      a Swift SDK for `swift build --swift-sdk <triple>`
  <out>/env                            KEY=VALUE lines for GITHUB_ENV

Linking uses ld64.lld (--ld64): swift.org's own lld refuses Mach-O. The macro plugins of the Linux
toolchain run on the host: Observation (@Observable) and the stdlib macros work; Foundation's
#Predicate/#Expression expand to FoundationEssentials symbols that Apple's Foundation does not
export under that module name, and SwiftUI's #Preview has no Linux plugin.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request

# Public release-signing keys from https://www.swift.org/keys/all-keys.asc, committed as the trust
# root so verification needs no key download. Refresh the file when swift.org adds a signing key.
KEYS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "swift-org-keys.asc")
TRIPLES = ("arm64-apple-macosx", "x86_64-apple-macosx")


def die(message: str) -> None:
    sys.exit(f"setup-macos-swift: {message}")


def ubuntu_platform() -> tuple[str, str]:
    """swift.org's (directory, file suffix) for this Ubuntu host, e.g. ('ubuntu2404', 'ubuntu24.04')."""
    info = {}
    with open("/etc/os-release") as fp:
        for line in fp:
            key, _, value = line.strip().partition("=")
            info[key] = value.strip('"')
    if info.get("ID") != "ubuntu" or info.get("VERSION_ID") not in ("20.04", "22.04", "24.04"):
        die(f"swift.org publishes Linux toolchains for Ubuntu 20.04/22.04/24.04; this host is "
            f"{info.get('ID')} {info.get('VERSION_ID')}")
    version = info["VERSION_ID"]
    return "ubuntu" + version.replace(".", ""), "ubuntu" + version


def download(url: str, dest: str) -> None:
    with urllib.request.urlopen(url, timeout=120) as resp, open(dest, "wb") as out:
        shutil.copyfileobj(resp, out, 1 << 20)


def sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fp:
        for chunk in iter(lambda: fp.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def dearmor(armored: str) -> bytes:
    """OpenPGP ASCII armor -> binary packets, for every block (a gpgv keyring is just key packets)."""
    packets = b""
    lines = iter(armored.splitlines())
    for line in lines:
        if not line.startswith("-----BEGIN PGP PUBLIC KEY BLOCK-----"):
            continue
        for header in lines:  # armor headers end at the first blank line
            if not header.strip():
                break
        body = []
        for row in lines:
            if row.startswith("-----END PGP PUBLIC KEY BLOCK-----"):
                break
            if not row.startswith("="):  # skip the CRC-24 checksum line
                body.append(row.strip())
        packets += base64.b64decode("".join(body))
    if not packets:
        die("no OpenPGP public key block in the swift.org keys file")
    return packets


def verify(archive: str, url: str, pinned: str, keys: str, tmp: str) -> str:
    if pinned:
        actual = sha256(archive)
        if actual != pinned.lower():
            die(f"{os.path.basename(archive)} SHA-256 {actual} does not match the pinned {pinned}")
        return f"sha256 {actual} (pinned)"
    if not shutil.which("gpgv"):
        die("gpgv is required to check the swift.org signature (or pass --sha256)")
    keyring = os.path.join(tmp, "swift-keys.gpg")
    download(url + ".sig", archive + ".sig")
    # gpgv checks against a plain binary keyring: no GNUPGHOME, trust database or gpg-agent involved.
    with open(keys, encoding="ascii", errors="replace") as fp, open(keyring, "wb") as out:
        out.write(dearmor(fp.read()))
    result = subprocess.run(["gpgv", "--status-fd", "1", "--keyring", keyring, archive + ".sig", archive],
                            capture_output=True, text=True)
    if result.returncode != 0 or "[GNUPG:] VALIDSIG" not in result.stdout:
        die(f"swift.org PGP signature check failed for {url} against {keys} (if swift.org added a "
            f"signing key, refresh that file from https://www.swift.org/keys/all-keys.asc):\n{result.stderr}")
    fingerprint = re.search(r"\[GNUPG:\] VALIDSIG (\S+)", result.stdout).group(1)
    return f"swift.org PGP signature {fingerprint}, sha256 {sha256(archive)}"


def install_toolchain(version: str, dest: str, archive: str | None, pinned: str, keys: str) -> str:
    directory, suffix = ubuntu_platform()
    name = f"swift-{version}-RELEASE"
    url = f"https://download.swift.org/swift-{version}-release/{directory}/{name}/{name}-{suffix}.tar.gz"
    with tempfile.TemporaryDirectory(dir=os.path.dirname(dest), prefix=".swift-toolchain.") as tmp:
        if archive:
            local = archive
            if not pinned:
                die("--archive needs --sha256 (a local archive has no detached signature to check)")
        else:
            local = os.path.join(tmp, os.path.basename(url))
            print(f"setup-macos-swift: downloading {url}", file=sys.stderr)
            try:
                download(url, local)
            except OSError as error:
                die(f"no swift.org toolchain for Apple Swift {version} at {url} ({error}). The CLT's "
                    f"swiftinterface files need a compiler of the same version; pass swift_version to "
                    f"choose another release.")
        provenance = verify(local, url, pinned, keys, tmp)
        staged = os.path.join(tmp, "toolchain")
        os.mkdir(staged)
        with tarfile.open(local) as tar:
            members = []
            for member in tar.getmembers():
                parts = member.name.split("/", 1)
                if len(parts) < 2 or not parts[1]:
                    continue
                member.name = parts[1]
                members.append(member)
            tar.extractall(staged, members=members, filter="tar")
        if os.path.lexists(dest):
            shutil.rmtree(dest)
        os.rename(staged, dest)
    return f"{url} ({provenance})"


def write_bundle(out: str, sdk: str, resource: str, toolchain: str, ld64: str, libtool: str, version: str) -> str:
    bundle = os.path.join(out, "darwin-clt.artifactbundle")
    if os.path.lexists(bundle):
        shutil.rmtree(bundle)
    variant = os.path.join(bundle, "darwin-clt")
    os.makedirs(variant)
    os.symlink(sdk, os.path.join(variant, "MacOSX.sdk"))
    os.symlink(resource, os.path.join(variant, "swift-resources"))
    with open(os.path.join(bundle, "info.json"), "w") as fp:
        json.dump({"schemaVersion": "1.0", "artifacts": {"darwin-clt": {
            "type": "swiftSDK", "version": version, "variants": [{"path": "darwin-clt"}]}}}, fp, indent=2)
    with open(os.path.join(variant, "swift-sdk.json"), "w") as fp:
        json.dump({"schemaVersion": "4.0", "targetTriples": {t: {
            "sdkRootPath": "MacOSX.sdk", "swiftResourcesPath": "swift-resources",
            "swiftStaticResourcesPath": "swift-resources", "toolsetPaths": ["toolset.json"]} for t in TRIPLES}},
            fp, indent=2)
    with open(os.path.join(variant, "toolset.json"), "w") as fp:
        json.dump({"schemaVersion": "1.0", "rootPath": os.path.join(toolchain, "usr/bin"),
                   "swiftCompiler": {"extraCLIOptions": link_flags(sdk, ld64)},
                   # SwiftPM archives Darwin static libraries with a Darwin libtool.
                   "librarian": {"path": libtool},
                   "cCompiler": {"extraCLIOptions": ["-isysroot", sdk]},
                   "cxxCompiler": {"extraCLIOptions": ["-isysroot", sdk]}}, fp, indent=2)
    return bundle


def write_build_wrapper(out: str, toolchain: str, tools: str) -> str:
    """`swift-build-macos <triple> [swift build args]`: SwiftPM against the bundle, with the two Linux-host fixes."""
    path = os.path.join(out, "swift-build-macos")
    with open(path, "w") as fp:
        fp.write(f"""#!/usr/bin/env bash
# Usage: swift-build-macos arm64-apple-macosx|x86_64-apple-macosx [swift build arguments...]
# - SDKROOT is unset: SwiftPM compiles Package.swift for the Linux host, and the Linux swiftc honours
#   SDKROOT, which setup-apple-sdk exports (MacOSX.sdk) for clang.
# - --build-system native: SwiftPM 6.4's default Swift Build engine needs Xcode's MacOSX.platform
#   specs, which the Command Line Tools do not ship.
# - {tools} (libtool, dsymutil) goes first on PATH for SwiftPM's Darwin tool lookup.
set -euo pipefail
export PATH={shlex.quote(tools)}:"$PATH"
triple=${{1:?usage: swift-build-macos <arm64-apple-macosx|x86_64-apple-macosx> [swift build args]}}
shift
exec env -u SDKROOT {shlex.quote(os.path.join(toolchain, "usr/bin/swift"))} build --build-system native \\
  --swift-sdks-path {shlex.quote(out)} --swift-sdk "$triple" "$@"
""")
    os.chmod(path, 0o755)
    return path


# Apple ld (ld-prime) options that SwiftPM or swift-driver pass for Darwin and lld 18 rejects; dropping
# them changes no output (they only toggle warnings).
LD64_DROP = ("-no_warn_duplicate_libraries",)


def write_ld64_wrapper(tools: str, real: str) -> str:
    path = os.path.join(tools, "ld64.lld")
    if os.path.lexists(path):
        os.unlink(path)
    drop = " ".join(shlex.quote(flag) for flag in LD64_DROP)
    with open(path, "w") as fp:
        fp.write(f"""#!/usr/bin/env bash
# ld64.lld with the Apple-ld-only warning switches lld 18 rejects removed: {drop}
args=()
for arg in "$@"; do
  case " {drop} " in
    *" $arg "*) ;;
    *) args+=("$arg") ;;
  esac
done
exec {shlex.quote(real)} "${{args[@]}}"
""")
    os.chmod(path, 0o755)
    return path


def link_flags(sdk: str, ld64: str) -> list[str]:
    # swift-driver links Darwin through clang. --ld-path selects ld64.lld; -isysroot lets clang read
    # SDKSettings.json, so LC_BUILD_VERSION records the real SDK version instead of the deployment target.
    return ["-use-ld=lld", "-Xclang-linker", f"--ld-path={ld64}", "-Xclang-linker", "-isysroot",
            "-Xclang-linker", sdk]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sdk", required=True, help="MacOSX.sdk from fetch-macos-sdk.py")
    parser.add_argument("--clt-swift", required=True, help="--swift-out directory from fetch-macos-sdk.py")
    parser.add_argument("--out", required=True, help="Output directory (toolchain, bundle, env)")
    parser.add_argument("--ld64", required=True, help="ld64.lld that can parse the SDK's .tbd stubs")
    parser.add_argument("--libtool", default="llvm-libtool-darwin-18", help="Darwin libtool for SwiftPM")
    parser.add_argument("--dsymutil", default="dsymutil-18", help="dsymutil for SwiftPM release builds")
    parser.add_argument("--macos-min", default="13.0", help="Deployment target for the exported flags")
    parser.add_argument("--swift-version", default="auto", help="swift.org release (default: the CLT's)")
    parser.add_argument("--sha256", default="", help="Pin the toolchain archive instead of checking its signature")
    parser.add_argument("--keys", default=KEYS_FILE, help="swift.org public keys (ASCII armor)")
    parser.add_argument("--archive", help="Use this already-downloaded toolchain archive (requires --sha256)")
    args = parser.parse_args()

    sdk = os.path.realpath(args.sdk)
    clt = os.path.realpath(args.clt_swift)
    resource = os.path.join(clt, "swift")
    ld64 = shutil.which(args.ld64) or die(f"{args.ld64} not found")
    libtool = shutil.which(args.libtool) or die(f"{args.libtool} not found")
    dsymutil = shutil.which(args.dsymutil) or die(f"{args.dsymutil} not found")
    with open(os.path.join(clt, "clt-swift.json")) as fp:
        meta = json.load(fp)
    for required in (os.path.join(sdk, "SDKSettings.json"), os.path.join(sdk, "usr/lib/swift/shims"),
                     os.path.join(resource, "macosx"), os.path.join(resource, "clang/include")):
        if not os.path.exists(required):
            die(f"missing {required}")
    version = meta["swift_version"] if args.swift_version == "auto" else args.swift_version
    out = os.path.realpath(args.out)
    os.makedirs(out, exist_ok=True)
    toolchain = os.path.join(out, "toolchain")
    source = install_toolchain(version, toolchain, args.archive, args.sha256, os.path.realpath(args.keys))
    swiftc = os.path.join(toolchain, "usr/bin/swiftc")
    banner = subprocess.run([swiftc, "--version"], capture_output=True, text=True, check=True).stdout.strip()
    if f"Swift version {version}" not in banner:
        die(f"{swiftc} reports {banner!r}, expected Swift {version}")
    if version != meta["swift_version"]:
        print(f"setup-macos-swift: warning: Swift {version} differs from the CLT's {meta['swift_version']} "
              f"({meta['swiftlang']}); SDK swiftinterface files may not build", file=sys.stderr)
    # SwiftPM passes Darwin libtool arguments (-static -o out @filelist) only when the librarian's
    # basename is `libtool`; anything else gets ar-style `crs`, which llvm-libtool-darwin rejects.
    tools = os.path.join(out, "bin")
    os.makedirs(tools, exist_ok=True)
    libtool_link = os.path.join(tools, "libtool")
    # Release builds for Darwin also run dsymutil; SwiftPM finds it on PATH (the wrapper prepends tools).
    for name, target in (("libtool", libtool), ("dsymutil", dsymutil)):
        link = os.path.join(tools, name)
        if os.path.lexists(link):
            os.unlink(link)
        os.symlink(target, link)
    ld64 = write_ld64_wrapper(tools, ld64)
    bundle = write_bundle(out, sdk, resource, toolchain, ld64, libtool_link, version)
    build_wrapper = write_build_wrapper(out, toolchain, tools)
    common = ["-sdk", sdk, "-resource-dir", resource, *link_flags(sdk, ld64)]
    env = {
        "SWIFTC": swiftc,
        "SWIFT_TOOLCHAIN_DIR": toolchain,
        "SWIFT_VERSION_MACOS": version,
        "SWIFT_RESOURCE_DIR_MACOS": resource,
        "SWIFT_SDK_BUNDLE_MACOS": bundle,
        "SWIFT_SDKS_PATH_MACOS": out,
        "SWIFT_BUILD_MACOS": build_wrapper,
        "SWIFT_MACOS_ARM64_FLAGS": " ".join(["-target", f"arm64-apple-macos{args.macos_min}", *common]),
        "SWIFT_MACOS_X86_64_FLAGS": " ".join(["-target", f"x86_64-apple-macos{args.macos_min}", *common]),
    }
    with open(os.path.join(out, "env"), "w") as fp:
        for key, value in env.items():
            fp.write(f"{key}={value}\n")
    print(f"setup-macos-swift: {banner.splitlines()[0]}", file=sys.stderr)
    print(f"setup-macos-swift: toolchain {source}", file=sys.stderr)
    print(f"setup-macos-swift: CLT {meta['clt_product']} {meta['swiftlang']}, {meta['sdk']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
