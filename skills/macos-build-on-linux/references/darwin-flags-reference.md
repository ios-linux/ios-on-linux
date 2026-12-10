# Darwin Cross-Compilation Flags & Environment Reference (`ubuntu-24.04`)

All variables below are exported automatically by `ios-linux/ios-on-linux/actions/setup-apple-sdk@main`.

## 1. Core SDK Variables
| Variable | Value |
|---|---|
| `SDKROOT` / `MACOSX_SDKROOT` | Resolved path to `MacOSX<ver>.sdk` (or `nosdk-darwin` in `nosdk` mode) |
| `MACOSX_DEPLOYMENT_TARGET` | Deployment target (default `15.0`) |
| `PKG_CONFIG_ALLOW_CROSS` | `1` |
| `PKG_CONFIG_SYSROOT_DIR` | `$SDKROOT` (blocks Ubuntu host `/usr/lib/x86_64-linux-gnu/pkgconfig` leakage) |
| `PKG_CONFIG_LIBDIR` | `$SDKROOT/usr/lib/pkgconfig` |

## 2. `aarch64-apple-darwin` (Apple Silicon)
| Variable | Value |
|---|---|
| `CC_aarch64_apple_darwin` | `clang-18` |
| `CXX_aarch64_apple_darwin` | `clang++-18` |
| `AR_aarch64_apple_darwin` | `llvm-ar-18` |
| `CFLAGS_aarch64_apple_darwin` | `--target=arm64-apple-macos15.0 -isysroot $MACOSX_SDKROOT --sysroot=$MACOSX_SDKROOT -mmacosx-version-min=15.0` |
| `CXXFLAGS_aarch64_apple_darwin` | Same as `CFLAGS_aarch64_apple_darwin` |
| `OBJCFLAGS_aarch64_apple_darwin` | Same as `CFLAGS_aarch64_apple_darwin` |
| `BINDGEN_EXTRA_CLANG_ARGS_aarch64_apple_darwin` | Same as `CFLAGS_aarch64_apple_darwin` |
| `CARGO_TARGET_AARCH64_APPLE_DARWIN_LINKER` | `apple-clang-aarch64-darwin` wrapper (`clang-18 --target=arm64-apple-macos15.0 -isysroot $MACOSX_SDKROOT -fuse-ld=lld`) |
| `CARGO_TARGET_AARCH64_APPLE_DARWIN_RUSTFLAGS` | `-C link-arg=--target=arm64-apple-macos15.0 -C link-arg=-isysroot -C link-arg=$MACOSX_SDKROOT -C link-arg=-fuse-ld=lld` |
| `CMAKE_TOOLCHAIN_MACOS_ARM64` | Generated CMake toolchain file (`CMAKE_SYSTEM_NAME=Darwin`, `arm64`, `clang-18`, `lld`) |

## 3. `x86_64-apple-darwin` (Intel Mac)
Identical variables with `x86_64_apple_darwin` / `X86_64_APPLE_DARWIN` / `x86_64-apple-macos15.0` and `CMAKE_TOOLCHAIN_MACOS_X86_64`.

## 4. Packaging & Code Signing Commands
```bash
# Universal Mach-O binary:
llvm-lipo -create target/aarch64-apple-darwin/release/app target/x86_64-apple-darwin/release/app -output MyApp

# Sign .app bundle (ad-hoc):
rcodesign sign MyApp.app

# Sign .app bundle (Developer ID .p12 with hardened runtime):
rcodesign sign --p12-file cert.p12 --p12-password "$APPLE_P12_PASSWORD" --code-signature-flags runtime MyApp.app
```
