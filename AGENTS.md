# AI Agent Continuity & Operating Manual (`ios-linux/ios-on-linux`)

This repository is the canonical cold-start entry point for any developer or AI engineering agent working on the **iOS-on-Linux** open-source stack (`ios-linux/xtool`, `ios-linux/x86sim`, `ios-linux/dynarmic`, `ios-linux/metal2vulkan`, `ios-linux/darling`, `ios-linux/darlingserver`, `ios-linux/OpenAppleMacros`, and `ios-linux/ios-linux-qualification`).

> **Mandatory Reading Order on Cold Start:**
> 1. Read this file (`AGENTS.md`).
> 2. Read [`docs/OPERATING_RULES.md`](docs/OPERATING_RULES.md) (execution constraints, 3-agent division of labor, benchmarking & codegen rules).
> 3. Read [`docs/CURRENT_STATE_MANIFEST.md`](docs/CURRENT_STATE_MANIFEST.md) (exact repo SHAs, `kCodegenVersion`, Final Golden OCI digest, Wave A → Wave L changelog).
> 4. Read [`docs/NEXT_WAVES_ROADMAP.md`](docs/NEXT_WAVES_ROADMAP.md) (ready-to-implement Wave M blueprint + Rejected / Dead-End Experiments Ledger).

## Hard Non-Negotiable Rules

1. **100% Free GitHub Actions Execution — Zero Local Builds/Simulators:**
   - NEVER run `cargo build`, `cargo test`, `cmake`, `ninja`, `swift build`, `x86sim`, Docker containers, or simulator boots on the local agent host/VPS.
   - ALL compilation, unit tests, OCI image builds, simulator runs, and paired benchmarks MUST execute exclusively on free standard GitHub-hosted Ubuntu runners (`ubuntu-24.04` / `ubuntu-24.04-arm`).
   - NEVER weaken `scripts/check-free-runner-policy.py` or `ios-linux/ios-linux-qualification/scripts/validation/check-free-runner-policy.py`.

2. **Strict `ios-linux/*` Organization Isolation:**
   - ALL forks, branches, PRs, issues, OCI images, and workflows stay strictly under `ios-linux/*`.
   - NEVER open PRs, issues, or push branches to upstream `xtool-org/xtool` or any external upstream repository without explicit user authorization.

3. **General Platform Fixes Only — Zero App-Specific Hacks:**
   - NEVER modify tested application source code or `ComposeGraphicsProbe.kt` to game benchmarks.
   - ALWAYS keep the real iOS on-screen software keyboard (`InputUI`/`kbd`) active during paired keyboard benchmarks.
   - Keep `passd`/`financed` daemon pausing configurable (`--passkit`, `X86SIM_ENABLE_PASSKIT=1`, `X86SIM_KEEP_DAEMONS`, plus entitlement auto-detection).

4. **Benchmarking & Promotion Discipline:**
   - Evaluate performance strictly via **`150s ABBA` paired benchmarks** (`mtlvk-paired-ab.yml`) against the pinned `Arm A` baseline (`sha256:1457bbb9549608591e9bab14ad0a50cd7ab6f71f4e298c954d9ebb99b742afaf`) with:
     - `arm_b_direct_vkmtl=backboardd,Qualification` (**NEVER** `all`!)
     - `mtlvk_diag=none`
     - FULL OCI refs (`ghcr.io/ios-linux/qualification-x86sim-ci@sha256:...`, never bare `sha256:...`).
   - Judge every wave by **matched-CPU `B - A` paired delta** (`Intel Xeon 6975P-C`, `Intel Xeon 8573C`, `AMD EPYC 9V45`, `AMD EPYC 9V74`, `AMD EPYC 7763`) — never compare raw Hz across different runner CPU SKUs.
   - Enforce a strict **`0`-fault gate** (`bad_simfb_frames == 0`, `black_simfb_frames == 0`, `corrupt_simfb_frames == 0`, `dmesg_renderer_faults == 0`, `renderer_log_faults == 0`, `guest_crash_reports == 0`).

5. **3-Agent Pipeline Architecture:**
   - **Primary Engineering Agent:** Owns code implementation, PR creation/CI verification/merging, OCI promotion, and coordination.
   - **Subagent 1 — Neon (Strictly Read-Only RCA):** Never edits source repos. Analyzes downloaded `mtlvk-paired-ab-evidence` artifacts (`perf`, timestamped Gecko JSON, `resource-samples.json`, `mtlvk.log`, `paired-ab-summary.json`) and produces ranked, zero-duplication wave blueprints.
   - **Subagent 2 — Hydrogen (CI Ops & Benchmarking):** Owns `x86sim-ci-image.yml` OCI builds, `mtlvk-paired-ab.yml` `2x`+`1x` dispatches, artifact harvesting, and qualification sign-off runs.

6. **Sanitization, Disk Hygiene & Non-Interactive CLI Safety:**
   - NEVER commit secrets, private repository names/identifiers, personal tokens, or Apple SDK/runtime binaries to any public repository.
   - NEVER download or unzip large CI artifacts into `/tmp` (`tmpfs`); always extract into a workspace scratch directory, pass `< /dev/null` to `unzip`, and delete temporary zip archives immediately after extraction.
   - NEVER run blocking commands without explicit timeouts, and NEVER poll GitHub Actions in tight shell loops (`gh run watch --interval 30` or reactive PR watch hooks).
