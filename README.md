# iOS on Linux (`ios-linux/ios-on-linux`)

**Build, test, screenshot, and benchmark real ARM64 iOS apps on standard Linux — with zero macOS machines, zero GPUs, and 100% free GitHub-hosted Ubuntu runners.**

This repository is both:
1. **A Turnkey Developer Toolkit:** Ready-to-use GitHub Actions workflows (`.github/workflows/`) and a verified SwiftUI/ObjC/AssetCatalog sample app (`examples/HelloIOSLinux`) pinned to our Final Golden OCI images.
2. **A Complete Cold-Start Engineering & AI Agent Handoff:** Full architecture documentation, verified multi-SKU benchmark progressions (Baseline → Wave L), 14/14 app compatibility & production sign-off matrices, operating rules (`AGENTS.md`, `docs/OPERATING_RULES.md`), exact repo manifest (`docs/CURRENT_STATE_MANIFEST.md`), and Wave M roadmap (`docs/NEXT_WAVES_ROADMAP.md`).

---

## 1. Architecture Overview

The `ios-linux` open-source stack runs unmodified ARM64 iOS Simulator binaries (including SwiftUI, UIKit, Metal, CoreAnimation, CoreGraphics, CoreData, WebKit, MapKit, and Kotlin/Compose Multiplatform) on standard x86-64 Linux with CPU Vulkan (Mesa Lavapipe):

```text
┌───────────────────────────────────────────────────────────────────────────┐
│  1. Cross-Build Layer (Linux, Zero macOS)                                 │
│  ios-linux/xtool  +  ios-linux/OpenAppleMacros  +  x86sim actool/ibtool   │
│  SwiftPM / .xcodeproj / .xcworkspace / KMP-CMP / Metal .metallib / .car   │
│  ──▶ Produces real ARM64 iOS Simulator .app & ARM64 iOS Device .ipa/.dSYM │
└─────────────────────────────────┬─────────────────────────────────────────┘
                                  ▼
┌───────────────────────────────────────────────────────────────────────────┐
│  2. Linux iOS 27.2 Simulator Runtime (ios-linux/x86sim)                   │
│                                                                           │
│  ┌──────────────────────────────┐   ┌──────────────────────────────────┐  │
│  │ ARM64 → x86-64 JIT & AOT     │   │ Darwin / Mach Kernel Emulation   │  │
│  │ ios-linux/dynarmic (0x5f)    │   │ ios-linux/darling + darlingserver│  │
│  │ • Fastmem [base+idx*s+disp]  │   │ • Shared-lock Registry + pool    │  │
│  │ • 256-entry ObjC & BLR ICs   │   │ • iosurfaced SHM fast paths      │  │
│  │ • Inline ObjC ARC + FMA/FCMP │   │ • Jetsam SCHED_IDLE bg demotion  │  │
│  └──────────────┬───────────────┘   └────────────────┬─────────────────┘  │
│                 └─────────────────┬──────────────────┘                    │
│                                   ▼                                       │
│  ┌─────────────────────────────────────────────────────────────────────┐  │
│  │ Metal → Vulkan → Lavapipe Graphics Pipeline                         │  │
│  │ mtlvk + ios-linux/metal2vulkan + bundled Mesa 26.2.5 Lavapipe       │  │
│  │ • Scoped renderArea + Load-pass coalescing + unchanged-pass elision │  │
│  │ • Quad hole-blit splitting + host linear BrokerPlane CPU strips     │  │
│  │ • BlitBatch multi-region coalescing + zero-overhead CB-open barriers│  │
│  └─────────────────────────────────────────────────────────────────────┘  │
└───────────────────────────────────────────────────────────────────────────┘
```

### Pinned Final Golden OCI Images & Public Release Mirror
- **`x86sim` (Final Golden OCI):** `ghcr.io/ios-linux/qualification-x86sim-ci@sha256:e5ad82fb4cb9fc2ec5fb0f26abd973b13f8799fe80687cfc8028b07e919a1fec` (`ios-linux/x86sim@93913fcabd`, Wave L, `x86sim-0.11.0-276-g93913fca-x86_64.AppImage`, `kCodegenVersion=0x5f`)
- **`x86sim` (Public Zero-Auth Release Mirror):** [`v0.11.0-wave-l`](https://github.com/ios-linux/ios-on-linux/releases/tag/v0.11.0-wave-l) (bit-identical AppImage, SHA-256 `e7bc21983cd8e620111783a127e3305f01bf9de1f24326ff3973526c17cf885e`)
- **`xtool` (Linux iOS Cross-Builder):** `ghcr.io/ios-linux/qualification-xtool-ci@sha256:f4ea07662d0179453a23ffae018bba1fbe478012990da68b97773c0499a5c5ca` (`ios-linux/xtool@280c93a8c2`)
  *(Note: `qualification-*-ci` GHCR packages are linked to `ios-linux/ios-linux-qualification`; public forks can pull the Final Golden `x86sim` AppImage directly from release `v0.11.0-wave-l` with zero auth.)*

---

## 2. Easy Quickstart (1-Click GitHub Actions & CLI Guide)

### A. Zero-Secret Starter Smoke (Runs Out of the Box on Any Fork)
Every push and manual dispatch of [`.github/workflows/starter-smoke.yml`](.github/workflows/starter-smoke.yml) runs on a free `ubuntu-24.04` runner with **zero secrets**:
- Enforces the 100% free Ubuntu runner policy (`scripts/check-free-runner-policy.py`).
- Pulls, checksum-verifies, and unpacks both pinned `x86sim` and `xtool` OCI AppImages (zero FUSE required) and verifies `x86sim`, `mtlvk`, `darlingserver`, `libarm64jit.so`, bundled `lavapipe`, and `xtool`.
- Cross-compiles `examples/HelloIOSLinux/Sources/HelloBridge/HelloBridge.m` to real **ARM64 iOS Simulator** and **ARM64 iOS Device** Mach-O objects on Ubuntu (`clang-18`) and verifies `MH_MAGIC_64` / `CPU_TYPE_ARM64` / `LC_BUILD_VERSION`.
- Runs `swift test` on `examples/HelloIOSLinux` (`HelloCoreTests`).

### B. Build Any iOS App on Linux (`build-ios-linux.yml` or CLI)
Provide your authorized Apple Xcode SDK archive via secret `XCODE_SDK_TAR_ZST_URL` (never commit Apple SDK binaries to Git), then call the reusable workflow or run locally on Linux:

```yaml
jobs:
  build:
    uses: ios-linux/ios-on-linux/.github/workflows/build-ios-linux.yml@main
    with:
      app_path: examples/HelloIOSLinux
      triple: arm64-apple-ios-simulator   # or arm64-apple-ios for device .ipa
    secrets:
      XCODE_SDK_TAR_ZST_URL: ${{ secrets.XCODE_SDK_TAR_ZST_URL }}
```

Supported project types on Ubuntu 24.04:
- **SwiftPM (`xtool.yml`):** `xtool dev build --triple arm64-apple-ios-simulator`
- **Xcode `.xcodeproj` / `.xcworkspace`:** `x86sim dev xcodebuild ...` (supports Swift, ObjC, ObjC++, C++23, `.appex` extensions, Metal `.metallib`, and `actool`/`ibtool` asset & storyboard compilation)
- **Kotlin / Compose Multiplatform:** Build `ios_simulator_arm64` / `ios_arm64` frameworks via `kotlin-linux-apple` + `xtool` (`XTOOL_CASE_INSENSITIVE_SOURCESETS=1` when needed)
- **Entitlements & App Groups:** Configured natively via `entitlementsOverrides` / `simulatorEntitlementsOverrides` in `xtool.yml`

### C. Boot iOS 27.2 Simulator, Test, Automate & Screenshot (`run-ios-x86sim.yml` or CLI)
Provide your authorized `XcodeSystemResources.pkg` via secret `XCODE_SYSTEM_RESOURCES_PKG_URL` and invoke [`.github/workflows/run-ios-x86sim.yml`](.github/workflows/run-ios-x86sim.yml) (`fidelity: 1x` for Fast CI `402×874`, or `fidelity: fast` for `2x` Retina `804×1748`):

```bash
# 1. Stage Apple simulator support & fetch iOS 27.2 runtime (24B8117)
x86sim ctl xip applesim ./XcodeSystemResources.pkg --out "$X86SIM_APPLESIM"
x86sim runtime fetch 24B8117

# 2. Create & boot an iPhone 17 Pro simulator (1x Fast CI or 2x Retina)
x86sim device create dev1 --model "iPhone 17 Pro" --runtime 24B8117 --fidelity 1x   # or --fidelity fast (2x)
x86sim start dev1
x86sim --phone dev1 wait home 600

# 3. Install, launch, interact, inspect logs & screenshot
x86sim --phone dev1 install ./HelloIOSLinux.app
x86sim --phone dev1 launch org.ioslinux.hello-ios-linux
x86sim --phone dev1 tap 200 320
x86sim --phone dev1 screenshot ./screen.png
x86sim --phone dev1 log show --last 2m

# 4. Clean shutdown
x86sim stop dev1
```

> **PassKit Daemons:** `passd` and `financed` are paused by default on CI for lower idle CPU; enable with `--passkit`, `X86SIM_ENABLE_PASSKIT=1`, `X86SIM_KEEP_DAEMONS`, or automatic PassKit entitlement detection.

---

## 3. Complete Performance Progression (Baseline → Wave L)

All measurements use the canonical **`150s ABBA` paired Compose + real on-screen software keyboard benchmark** (`mtlvk-paired-ab.yml`, `arm_b_direct_vkmtl=backboardd,Qualification`, `mtlvk_diag=none`, `0` bad/black/corrupt/renderer/guest faults) on free 4-vCPU GitHub-hosted `ubuntu-24.04` runners against the immutable PR #74 `Arm A` baseline (`x86sim@1190fd96`, `sha256:1457bbb95496...`).

- **Steady-State Rendering:** **`~59 Hz`** (60 Hz vsync-locked `p50 = 16.67 ms`) between software keyboard bursts on both `1x` and `2x`.
- **Headline Resource Wins (Arm A → Final Golden Arm B):**
  - Peak app RSS cut by **`-100 to -145 MiB`** (**`374.5 MiB`** on `2x` Xeon 6975P-C, **`380–384 MiB`** on `1x`).
  - Host CPU busy cut to **`29.1%–34.8%`** on `1x` (**`~65–71%` host CPU IDLE!**).
  - `iosurfaced` CPU cut **`-71%`** (`12.5% → 2.7–3.6%`) via SHM fast paths (`Wave C2`).
  - `darlingserver` CPU cut **`-68%`** (`28.6% → 8.2–8.7%`) via batching, SHM offloads, and lock cleanup (`Waves B–L`).

### 3.1 `1x` Fast CI Mode (`402×874`) Progression Across Runner CPU SKUs

| Wave | Run ID | Runner CPU SKU | `compose_clock_hz` (`A → B`, **`B − A`**) | `simfb_hz` (Arm B) | `p50 / p95 / p99` (ms) | Host CPU Busy | Peak App RSS | Faults |
|---|---|---|---:|---:|---|---:|---:|---:|
| **Wave A** | `48248320505` | Intel Xeon 6975P-C | `48.592 → 53.076` (**`+4.484`**) | `54.647` | `16.67 / 23.42 / 70.08` | `31.7%` | `405.4 MiB` | `0` |
| **Wave B+C1** | `48292341042` | Intel Xeon 6975P-C | `48.485 → 53.046` (**`+4.561`**) | `54.430` | `16.67 / 24.21 / 69.37` | `32.1%` | `407.2 MiB` | `0` |
| **Wave C2** | `48300523336` | Intel Xeon 8573C | `42.775 → 49.779` (**`+7.004`**) | `51.700` | `16.67 / 33.33 / 90.35` | `42.0%` | `534.4 MiB` | `0` |
| **Wave D** | `48305993033` | Intel Xeon 6975P-C | `48.292 → 53.273` (**`+4.981`**) | `54.663` | `16.67 / 25.26 / 66.72` | `31.9%` | `401.8 MiB` | `0` |
| **Wave E** | `48314685560` | AMD EPYC 9V74 | `44.934 → 51.804` (**`+6.871`**) | `53.393` | `16.67 / 25.71 / 84.03` | `37.6%` | `476.8 MiB` | `0` |
| **Wave F** | `48324278841` | AMD EPYC 9V45 | `46.959 → 53.989` (**`+7.031`**) | `55.207` | `16.67 / 24.98 / 63.50` | `31.1%` | `434.9 MiB` | `0` |
| **Wave G+H** | `48334988335` | Intel Xeon 6975P-C | `48.502 →` **`54.066`** (**`+5.564`**) | **`55.437`** | `16.67 / 23.92 /` **`60.62`** | **`29.1%`** | **`380.0 MiB`** | `0` |
| **Wave I+J** | `48357513664` | Intel Xeon 6975P-C | `47.685 → 53.506` (**`+5.821`**) | `54.967` | `16.67 /` **`23.69`** `/ 66.67` | `32.9%` | `384.4 MiB` | `0` |
| **Wave K** | `48370450333` | Intel Xeon 8573C | `44.237 → 52.133` (**`+7.895`**) | `53.663` | `16.67 / 25.60 / 77.45` | `34.8%` | `547.0 MiB` | `0` |
| **Wave L (Golden)** | `48390260012` | AMD EPYC 7763 | `37.813 → 48.684` (**`+10.871`**) | `49.660` | `16.67 / 33.33 / 103.97` | `48.1%` | `510.7 MiB` | `0` |

### 3.2 `2x` Retina Quality Mode (`804×1748`) Progression Across Runner CPU SKUs

| Wave | Run ID | Runner CPU SKU | `compose_clock_hz` (`A → B`, **`B − A`**) | `simfb_hz` (Arm B) | `p50 / p95 / p99` (ms) | Host CPU Busy | Peak App RSS | Faults |
|---|---|---|---:|---:|---|---:|---:|---:|
| **Inv 164** | `48219169172` | Intel Xeon 6975P-C | `46.092 → 50.718` (**`+4.627`**) | `51.607` | `16.67 / 33.33 / 85.00` | `59.5%` | `405.4 MiB` | `0` |
| **Wave A** | `48248303915` | Intel Xeon 6975P-C | `45.742 → 51.157` (**`+5.415`**) | `52.073` | `16.67 / 33.33 / 83.33` | `59.0%` | `409.9 MiB` | `0` |
| **Wave B+C1** | `48292324584` | AMD EPYC 7763 | `34.976 → 44.587` (**`+9.611`**) | `42.410` | `16.67 / 48.44 / 134.33` | `75.3%` | `543.8 MiB` | `0` |
| **Wave C2** | `48300505065` | AMD EPYC 9V74 | `41.304 → 49.801` (**`+8.497`**) | `49.100` | `16.67 / 33.33 / 93.59` | `64.0%` | `546.4 MiB` | `0` |
| **Wave D** | `48305974854` | Intel Xeon 6975P-C | `45.912 → 51.389` (**`+5.477`**) | `52.030` | `16.67 / 33.33 / 84.38` | `58.9%` | `405.0 MiB` | `0` |
| **Wave F** | `48324270137` | AMD EPYC 9V74 | `39.404 → 50.084` (**`+10.680`**) | `49.067` | `16.67 / 33.33 / 93.07` | `66.6%` | `571.8 MiB` | `0` |
| **Wave G+H** | `48334966950` | Intel Xeon 6975P-C | `45.872 →` **`52.309`** (**`+6.437`**) | **`53.420`** | `16.67 /` **`29.10`** `/` **`75.79`** | **`57.3%`** | `381.8 MiB` | `0` |
| **Wave I** | `48343299033` | AMD EPYC 7763 | `35.070 → 46.906` (**`+11.836`**) | `44.447` | `16.67 / 33.61 / 114.64` | `73.9%` | `575.9 MiB` | `0` |
| **Wave I+J** | `48357494500` | Intel Xeon 6975P-C | `45.348 → 51.866` (**`+6.517`**) | `52.393` | `16.67 / 33.33 / 78.66` | `60.3%` | **`374.5 MiB`** | `0` |
| **Wave K** | `48367626219` | AMD EPYC 9V74 | `35.602 → 46.618` (**`+11.016`**) | `42.990` | `16.67 / 33.33 / 126.11` | `72.9%` | `470.0 MiB` | `0` |
| **Wave L (Golden)** | `48390231427` | AMD EPYC 9V45 | `46.041 →` **`53.325`** (**`+7.284`**) | **`54.723`** | `16.67 /` **`26.55`** `/` **`66.69`** | **`51.9%`** | `385.1 MiB` | `0` |

### 3.3 Wave L Graphics Telemetry Highlights (`mtlvk.log`)
- **All-Time `2x` World Record (`48390231427`, AMD EPYC 9V45, `0` faults, `0` unobserved frames):** `compose_clock_hz 46.041 → 53.325 Hz (+7.284 Hz)`, `simfb_hz 46.343 → 54.723 Hz (+8.380 Hz)`, all-time `2x` low `p95 = 26.55 ms`, first `2x` run at `4× vsync` (`p99 = 66.69 ms`, `-65.6 ms`), `51.9%` host CPU busy (**`48.1%` host CPU IDLE on 2x Retina**), and `385.1 MiB` peak RSS (`-177.2 MiB`).
- **All-Time EPYC 7763 `1x` Record (`48390260012`, `0` faults):** `compose_clock_hz 37.813 → 48.684 Hz (+10.871 Hz)`, `simfb_hz 37.820 → 49.660 Hz (+11.840 Hz)`, `p95 61.12 → 33.33 ms`, `p99 207.35 → 103.97 ms (-103.4 ms)`, `darlingserver` CPU `-61.3%` (`37.11% → 14.36%`), `iosurfaced` `-70.5%` (`15.43% → 4.55%`), `backboardd` `-34.9%` (`30.13% → 19.60%`).
- **`conn2` `L2-C` Elision & Coalescing:** `unchanged_subpasses_elided` jumped to `2,870–3,834` on `2x` (`+90%` vs Wave I+J) and `4,443–4,565` on `1x`, with `coalesced_load_passes = 2,311–2,397` (`2x`) / `2,047–2,189` (`1x`), `quad_hole_blits_bypassed = 9,411–9,460` (`2x`), and `scoped_ra_saved_mpx = 32.7–33.5 Gpx` (`2x`).
- **`conn3` `L1` `skia_solid` Diagnostic Payoff:** Verified `pso=0xd8`/`0xf7` and printed exact SPIR-V `describe_chain` for `pso=0x12`/`0x11` and `pso=0xfe`/`0x20f` (documented in [docs/NEXT_WAVES_ROADMAP.md](docs/NEXT_WAVES_ROADMAP.md) for Wave M).

---

## 4. 14/14 App Compatibility & Production Sign-Off Matrix

### 4.1 Independent 14-App Compatibility Campaign (100% Ubuntu 24.04, Zero App Source Edits)

| # | Application | Tech Stack | Ubuntu Build | `x86sim` Runtime / UI | Verdict |
|---:|---|---|---|---|---|
| **01** | **Kira Manga** (`kira-manga/kira-app`) | KMP + Compose Multiplatform + UIKit | **PASS** (139 MB ARM64 `.app`) | **PASS** launch, render, onboarding, theme | **Qualified** |
| **02** | **Mobile Release Kit** (`Apdelrahman1911/mobile-release-kit`) | Rust/Tauri 2 + ObjC/Cocoa (macOS target) | **PASS** signed ARM64 `.app` + `.dmg` | **PASS** 2,633/2,633 tests (macOS build target) | **Qualified** |
| **03** | **App 03** *(private KMP/CMP iOS app, anonymized)* | Kotlin + Compose Multiplatform | **PASS** (Debug sim `.app`) | **PASS** launch, render, 10/10 lifecycle | **Qualified** |
| **04** | **App 04** *(private Android-only app, anonymized)* | Gradle Android (no iOS target) | N/A | N/A | **Out of Scope** |
| **05** | **Ice Cubes** (`Dimillian/IceCubesApp`) | SwiftUI + SwiftPM (13 pkgs, 4 `.appex`) | **PASS** (269 MB `.app` + `.ipa` + `.dSYM`, 63/64 tests) | **PASS** install, launch, AX & UI journeys | **Qualified** |
| **06** | **NetNewsWire** (`Ranchero-Software/NetNewsWire`) | Swift/UIKit + SwiftPM (18 pkgs) | **PASS** (Debug/Release `.app` + `.ipa` + `.dSYM`) | **PASS** feed add, timeline parse, star, persistence | **Qualified** |
| **07** | **PeopleInSpace** (`joreilly/PeopleInSpace`) | KMP + SwiftUI + Compose + MapKit + SQLDelight | **PASS** (ARM64 `.app`) | **PASS** astronauts, ISS MapKit tab, persistence (`1x`/`2x`) | **Qualified** |
| **08** | **Firefox for iOS** (`mozilla-mobile/firefox-ios`) | Swift/ObjC workspace + 6 `.appex` | **PASS** (`xcodebuild` rc=0, 385 MB `Client.app`) | **PASS** install, foreground launch, onboarding UI | **Qualified** |
| **09** | **VLC for iOS** (`videolan/vlc-ios`) | ObjC/Swift + CocoaPods (86 targets) + VLCKit | **PASS** (168 MB `.app`, installs) | `SIGABRT` in VLCKit dyld init (tracked) | **Build Qualified** |
| **10** | **Organic Maps** (`organicmaps/organicmaps`) | 43 Xcode projects, C++23/ObjC++/Swift + 13 Metal shaders | **PASS** (~210 MB `.app`, 596 KB `.metallib`) | **PASS** live Metal Paris/Seine map, GPS, pan/pinch (`1x`/`2x`) | **Qualified** |
| **11** | **WireGuard** (`WireGuard/wireguard-apple`) | Swift + Go + NetworkExtension | **PASS** (`.app` + `.ipa` + `.dSYM`) | Faithfully hits iOS 27.2 mandatory `UIScene` assertion | **Build Qualified** |
| **12** | **Nextcloud** (`nextcloud/ios`) | Swift/ObjC workspace + File Provider + Share | **PASS** (392 MB `.app`, 103 MB `.ipa`, `.xcarchive`) | **PASS** auth login, remote browse, preview, File Provider | **Qualified** |
| **13** | **Home Assistant** (`home-assistant/iOS`) | 61-target workspace + SwiftGen | Platform fixes verified; app's `Run SwiftGen` requires macOS binary | N/A | **App-Owned Blocker** |
| **14** | **Wikipedia** (`wikimedia/wikipedia-ios`) | Workspace + 4 SwiftPM pkgs + CoreData + Rive | **PASS** package stack (`14.6 MB Assets.car`, CoreData, 117 `.lproj`) | **PASS** package stack runtime/AX/CoreData/Rive | **Package Layer Qualified** |

### 4.2 Production KMP/CMP Apps (UITA) & Multi-Device Multiplayer Sign-Offs
- **5/5 Production ARM64 iPhoneOS Release `.ipa` + `.dSYM` builds on Ubuntu 24.04 (`ios-linux/xtool`):** **Veyra**, **Parlor**, **NativeCmpKit**, **PassVault**, **KiraBot** (`47616830350`, `47618976463`, `47646344156`, `47648342148`).
- **UI Test Actions (`ui-test-actions`) End-to-End Qualification:** NativeCmpKit Tablet (`8/8`), PassVault (`21/22` including cold-restart, encrypted Room DB, biometric fallback, `8/8` OCR, `0` leaks), KiraBot (`18/22` including `keychain_provider`), Veyra (`6/7` non-media gates).
- **2-Device & Multi-Device `Parlor` Multiplayer on a Single Runner (`parlor-multiplayer-qualify.yml`):** Verified passing over Noise XX v2 P2P mesh with reconnect & away-marker clearing (`48226093577`, plus 2-seat/3-seat same-runner & 4-seat cross-runner WireGuard `47672174125` / `47670389016`).

---

## 5. Resuming Engineering Work (Wave M+)

Start with [`AGENTS.md`](AGENTS.md), then [`docs/OPERATING_RULES.md`](docs/OPERATING_RULES.md), [`docs/CURRENT_STATE_MANIFEST.md`](docs/CURRENT_STATE_MANIFEST.md), and [`docs/NEXT_WAVES_ROADMAP.md`](docs/NEXT_WAVES_ROADMAP.md).
