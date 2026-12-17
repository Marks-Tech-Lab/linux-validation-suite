# Linux Validation Suite (LVS)

Linux Validation Suite (LVS) is a profile-based hardware validation and
stress-test orchestrator for Linux systems. It runs repeatable CPU, RAM, GPU,
VRAM, and storage validation workflows, collects Linux telemetry, checks
dependencies and readiness, and exports structured result folders for later
review.

## Current Platform Support

Linux Validation Suite supports x86_64 and AArch64 Linux. Support is
architecture-specific: x86 vector execution covers the verified SSE/AVX
families available across the complete targeted CPU set, while AArch64 native
vector execution includes integer NEON and verified NEON FP32/FMA. Explicit architecture-specific ISA
requests fail closed when unavailable rather than silently substituting
another ISA or backend.

This is not a generic guarantee for every ARM architecture or platform. SVE
FP32/FMA remains experimental: explicit `sve`/`sve_fp32_fma` requests and the
operator-selected ARM64 `highest_verified_vector` intent may select it when
common native capabilities permit. Spark functional and sustained acceptance
passed at 128-bit VL; current Snapdragon non-SVE portability passed. Wider VLs
remain physically unvalidated. Selection and software verification do not imply
physical acceptance of a machine or vector length. Baseline/high-throughput
intents retain NEON policies; ordinary Auto and Power Auto exclude SVE.
The operator-selected highest-vector integration is physically confirmed on
Spark (SVE) and Snapdragon (NEON FP32/FMA).
Experimental explicit-only CPU options include AVX-VNNI and AVX-512 VNNI on
x86-64, plus NEON DotProd, I8MM, FP16, FHM and BF16, SVE2 SMLAL and SVE I8MM
on AArch64. These specialized options stay outside ordinary Auto, generic
vector intents and Power Auto. Spark SVE2 SMLAL and SVE I8MM acceptance is
scoped to 128-bit VL. Snapdragon evidence for those two paths covers baseline
execution and unsupported-ISA rejection. SVE2 QRDMLA, SVE BF16 and SME remain
unimplemented. Architectures such as RISC-V
are outside the current support guarantee. Hardware and telemetry coverage
still depends on the CPU, GPU, driver, kernel, firmware, and system tools
available on each host.

## Current Release Preparation

The public repository is
[`Marks-Tech-Lab/linux-validation-suite`](https://github.com/Marks-Tech-Lab/linux-validation-suite),
with `main` as the published branch. Version `v0.5.5-alpha` adds qualified enterprise storage support and SMART
temperature fallback to Thermal Assist. [Release scope and limitations](docs/release_notes_v0.5.5-alpha.md)

The `v0.2.0-alpha` tag contains the Storage Health and Storage Benchmark
baseline. The `v0.3.0-alpha` release builds on that historical boundary. See
[ROADMAP.md](ROADMAP.md) for completed, deferred, and undecided project status.

Linux Validation Suite (LVS) is licensed under the MIT License. Hardware-sensitive
and experimental areas remain explicitly bounded; the version does not imply
universal hardware coverage or maximum stress saturation.

## Hardware Scalability

LVS is designed to scale from old, weak, and memory-constrained hardware to
modern high-end workstations and compute platforms. Workload intensity,
concurrency, duration, and CPU, GPU, RAM, VRAM, and storage allocations must be
derived from the relevant capabilities and available resources rather than
model-specific assumptions. Shared and dedicated memory remain distinct, and
available-memory budgets, competing allocations, safety reserves, runtime
guards, real execution, and integrity verification remain authoritative.

Optional ISA instructions, GPU extensions, drivers, telemetry providers, and
hardware features may be unsupported or unavailable. LVS preserves portable
fallbacks where they are valid and reports unsupported, unavailable, untested,
insufficient-evidence, and failed states separately. See the
[hardware scalability contract](ARCHITECTURE_MAP.md#hardware-scalability-contract)
for the persistent design and regression requirements.

## Fresh Clone And First Run

### Core and Python requirements

Python 3.14 is the currently tested version. The code requires Python 3.10 or
newer because it uses modern typing syntax. Newer Python versions are allowed,
but run the smoke tests before relying on an untested interpreter version. The
baseline Python requirements include the established Textual dependency used by
the TUI.

LVS is one portable, versioned application. From the repository root, use
`setup.sh` to set up, repair, update and maintain its dependencies in the checkout.
It starts in POSIX `/bin/sh` and opens the standard-library-only manager when a
compatible Python is available.

```bash
./setup.sh
./setup.sh --check
./setup.sh --wheelhouse /path/to/local/packages
# Optional explicit interpreter
PYTHON=/path/to/python ./setup.sh
```

Choose **1. Set up or repair LVS**. LVS recommends the maintenance needed and
keeps a verified environment as-is. Approve the complete operation with **1** or
cancel with **2 / Enter**. Use **2. Update LVS dependencies** to synchronize the
required pins. **3. Google Drive support** handles prerequisite Python setup and
the optional packages in one operation, then shows package, import and uploader
readiness separately.

**4. Check system readiness** inspects Python and optional on-demand Thermal Assist
prerequisites without changing local files or starting workloads. Interpreter
and package source controls, packaging-tool updates, forced rebuild, native
helper builds and the full dependency report are in **5. Advanced maintenance**.
Results stay visible until acknowledged. Technical details are optional, and
redirected output stays plain. `--check` emits the version-1 bootstrap JSON.

Keep LVS and external installers stopped during maintenance. Compatible Python
patch updates can be reused after verification. A minor/ABI change uses fresh
site-packages and retains a backup. Setup leaves host packages to the supported
host, image or container administrator. Runtime tools are prepared on demand
through existing privilege authorization. See the
[Environment Manager contract](docs/environment_manager.md).

The existing noninteractive Bash workflow remains available:

```bash
./scripts/setup_venv.sh
```

The shell setup script prefers `python3.14`, falls back to `python3`, and stops with a clear
error if the selected interpreter is older than Python 3.10. Override
interpreter selection when needed:

```bash
PYTHON=/path/to/python ./scripts/setup_venv.sh
```

Activate the environment, or call its Python directly:

```bash
source .venv/bin/activate
.venv/bin/python linux_validation_suite.py
.venv/bin/python linux_validation_suite_tui.py
.venv/bin/python smoke_tests/run_smoke_tests.py
```

### Native helper build requirements

Source provenance is automatic. Copy and run the complete LVS project normally;
no stamping command, metadata file, Git installation, packaging step, or network
connection is required. Results record the observed source fingerprint even on
Git-less test machines. Normal review/comparison tools display matching,
different, incomplete, or unavailable source evidence and can verify bounded
local Git correlations. Source identity does not attest native binaries or
external dependencies. See [Automatic source provenance](docs/source_build_provenance.md).

Native CPU/RAM executable identities are also collected automatically at launch
and completion, including Linux process-executable observations where available.
No extra capture step or binary attachment is required. See
[native executable provenance](docs/native_executable_provenance.md) for the
separate evidence and its limitations, including historical runs without hashes.

A fresh clone needs `gcc` or a compatible `cc` when LVS must build its native
CPU and memory helpers. Helpers are built for the architecture on which LVS is
running. An AArch64 host therefore needs an AArch64-capable native compiler; it
does not need an x86 cross-compiler merely because LVS also supports x86_64.

### Capability-dependent system backends

System backends are installed and configured separately from the Python virtual
environment. They are capability dependent rather than universal requirements:

- `stress-ng` enables applicable CPU/RAM workloads and participates as a Power
  Auto candidate.
- A Vulkan loader and usable hardware GPU driver enable Vulkan compute,
  transfer/readback, and stateful-memory workloads.
- An OpenCL ICD loader and applicable GPU runtime enable OpenCL workloads.
- EGL/GLES libraries and a hardware renderer enable EGL/GLES workloads.
- `fio` with the `libaio` engine enables Storage Benchmark.
- On-demand Thermal Assist requires native systemd with cgroup v2 and dynamic-user
  NSS, sudo, and a trusted native C toolchain with headers and a linker. It
  uses system fio 3.42 when qualified, or builds the bundled fio 3.42 source
  privately with GNU make. The ordinary LVS setup manages Python dependencies.
  Host tooling missing from the OS image must be supplied by its administrator
  through the supported distro or image workflow.
- `nvme-cli` and `smartmontools` provide applicable storage-health coverage.
- Vendor utilities such as `nvidia-smi` and `intel_gpu_top` add telemetry where
  the matching hardware and driver expose it.

LVS does not silently install system packages. Use Dependency Check and
Readiness/Dry Run to determine which capabilities are available on a particular
host and which are required by the selected profile.

On first launch, the suite uses `settings/global_settings.example.json` as the
initial settings payload and writes the ignored local file
`settings/global_settings.json`. The committed example uses end-user mode and
leaves Google Drive credentials and destination settings empty, with upload
prompts and move-after-upload disabled.

Google Drive integration is optional. Without credentials and a configured
destination it remains unavailable, while local execution and result review
continue normally. Install its optional Python dependencies only when needed:

```bash
.venv/bin/python -m pip install -r requirements-google.txt
```

Storage tooling is also optional for the base suite. `fio` with the `libaio`
engine is required to run Storage Benchmark. `nvme-cli` enables NVMe SMART
health, while `smartmontools` provides the preferred optional `smartctl`
provider for ATA/SATA/SAS and fallback SMART coverage. If all detected NVMe
drives are covered by `nvme-cli`, missing `smartctl` is reported as a missing
preferred provider rather than a failure.

The repository scaffolds these local runtime locations with `.gitkeep` files:

- `results/`
- `results/Archived/`
- `results/Uploaded/`
- `sensor_probe_logs/`

Their runtime contents are ignored. Result, upload, archive, and sensor-probe
workflows create their required output directories as needed.

Old retained results are not required for normal use or public smoke tests.
Maintainers may optionally keep ignored local retained-result mappings in
`hardware_result_validation_state.json` and refresh them from current results
with:

```bash
.venv/bin/python -m Modules.lvs_hardware_matrix_state rebuild
```

## Current Focus

- CPU and memory stress validation with Linux telemetry
- suite-native Vulkan/OpenCL/EGL GPU workloads
- VRAM allocation and verification workloads
- internal-drive inventory and normalized SMART/NVMe health enrichment
- fio-backed, file-based Storage Benchmark workflows
- result folder summaries and legacy-compatible JSON
- diagnostics and dependency checks for field troubleshooting
- optional Google Drive upload support
- public-safe support summaries and guarded local migration/restore tooling
- QA review payloads for result readiness, import readiness, comparison
  context, and escalation decisions

## Supported Operator Entrypoints

Use the QA wrapper for non-interactive JSON review payloads:

```bash
.venv/bin/python linux_validation_suite_qa.py review "results/<result-folder>"
.venv/bin/python linux_validation_suite_qa.py batch "results/<result-a>" "results/<result-b>"
```

`linux_validation_suite.py` remains the CLI compatibility entrypoint.
`linux_validation_suite_tui.py` is the operator TUI.
`linux_validation_suite_qa.py` is for external QA tooling and should not be
used as an import-policy automation layer or hardware-specification judge.

The CLI provides both profile-based validation runs and a standalone Storage
Benchmark utility at **Run Tests > Run Storage Benchmark**. The TUI supports
profile selection, editing, readiness review, run execution, and result review;
Storage Benchmark is available there as a completion-based profile module.

On-demand Thermal Assist is available in the normal CLI and TUI stage settings
and in run-local Stage Overrides. Launch LVS from a trusted source copy with
its managed `.venv`. Enable Thermal Assist and select drives and an intensity.
**Review and run** reuses startup source approval or asks for authorization,
then prepares the protected helper and shows effective coverage before execution.
Advanced per-drive settings are optional. On a host with the platform
prerequisites above, users need no separate fio install for Thermal Assist.
In setup, **Check system readiness** shows Thermal Assist prerequisites.

Thermal Assist is auxiliary and non-gating for CPU/GPU/RAM verdicts. Qualified
internal data drives use shared read-only access. Eight production profiles
enable automatic budgets and required monitoring. **PL Validation 16hr** repeats
the four-stage production sequence three times with 80-minute stages, for 16 hours
of configured workload. At 50%, the provisional
64 KiB/QD1 data-drive settings are 40 IOPS for HDDs, 1,024 IOPS for SATA/SAS
SSDs, and 2,048 IOPS for NVMe SSDs. System-drive rates retain their
conservative policy. In Stage Overrides, one
run-local system-drive choice can cover all enabled shared stages and preserves
automatic data selection. Privileged readiness and final confirmation still
apply. Version v0.5.5-alpha extends physical selection to qualified Linux
md, linear LVM, and imported ZFS layouts. Native temperature sensors take
precedence over SMART fallback. Run review can acknowledge bounded operation for
specific drives when telemetry is unavailable. Configurable LVS warning and stop
defaults are 50°C/70°C for HDD, 60°C/90°C for SATA/SAS SSD and 70°C/90°C for NVMe.
Use lower settings where hardware requires them. [On-demand workflow](docs/storage_thermal_on_demand.md)

Ordinary runs also record individual physical-drive temperatures, including
drives that Thermal Assist does not exercise. Per-stage and run reports show
temperature coverage and separate system thermal assessments. SMART access can
reuse enhanced telemetry authorization. [Drive temperature reporting](docs/storage_thermal_on_demand.md#drive-temperatures-in-ordinary-runs)
The reports also show measured block busy time and total read and write rates
separately from auxiliary fio activity. [Physical-drive activity contract](docs/storage_thermal_stage2b5_calibration.md#physical-drive-activity-contract-for-baselines-v4)

### Profile editing and one-off run configuration

In the TUI, **Save As** and **Copy** validate and save the named profile when
the name is submitted. The source stays unchanged; an existing destination is
never overwritten by these operations. The saved profile is immediately
discoverable. Later edits remain unsaved until **Save**.

For a single run, use **Setup → Stage Overrides → Configure Stage Workloads**,
then select the stage and setting. Applicable CPU, memory, GPU and VRAM controls
reuse the profile editor's mutation rules. This includes **CPU Instruction
Intent** (`highest_verified_vector` clears the explicit instruction set to
`auto`). The profile editor exposes the same controls through **Configure
workload settings**; **O** remains its CPU Instruction Intent shortcut.

Run-only changes are shown in the effective setup and captured execution
profile, not written to the source profile or reused after the attempt.
Advanced Debug and automatic pre-launch validation, identity checks and memory
guards continue to apply. No extra profile copy or manual Dry Run is required.

The CLI offers the same applicable workload settings from **Review Run Settings
→ O (Stage Overrides) → 5 (Configure stage workloads)**. Select a stage, then a
setting; Enter keeps its value and Back cancels. The effective settings are shown
before execution and remain run-only. In the CLI profile stage editor, **W**
opens the same shared workload settings. CLI **Copy Profile** and **F (Save As)**
save immediately after the new name, preserving the source; blank names cancel.

## Result Folders And Artifacts

Runs write timestamped folders under `results/` by default. A complete result
commonly includes:

- `run_summary.txt`
- `parsed_results_custom.json`
- `parsed_results_extended.json`
- `run_manifest.json`
- `telemetry_source_map.json`
- `raw_telemetry.csv`
- `system_info.json`
- `profile_used.json`
- `worker_results/`

For QA review, prefer the QA wrapper payload over parsing report text or dense
raw telemetry directly. The wrapper summarizes suite evidence and existing
validation outcomes; it does not look up or infer external hardware standards.

Storage Benchmark writes normalized JSON and TXT summaries, before/after
storage-health snapshots, a manifest, separate raw fio JSON, and optional
storage telemetry. Profile-stage artifacts are placed under
`storage_benchmark/` in the normal validation result. Raw fio and raw SMART
provider payloads are not embedded in normal `system_info.json` or parsed
results; system inventory contains only normalized storage-health fields and
source/status notes.

## Storage Health / SMART

LVS enriches local whole-drive inventory with internal/removable/USB
classification and read-only health evidence where the operating system and
optional providers expose it:

- `nvme-cli` supplies NVMe SMART/health data.
- `smartctl` from `smartmontools` is the preferred optional provider for
  ATA/SATA/SAS devices and fallback SMART coverage.
- Normalized fields may include overall SMART health, temperature, power-on
  hours, wear or percentage used, available spare, media errors, unsafe
  shutdowns, host reads, host writes, and lifetime write totals/TBW where available.
- Unsupported devices, permission limits, sleeping drives, and absent optional
  providers are reported as coverage/status notes rather than invented values.

Missing `smartctl` is not a failure when detected NVMe drives have health
coverage through `nvme-cli`. Installing both optional providers gives the
broadest coverage.

## Storage Benchmark

Storage Benchmark is a KDiskMark/CDM-style workload implemented with `fio`. It
is available as a standalone CLI utility and as a completion-based profile
module. It supports a selected eligible internal-drive workspace or a
sequential all-internal-drive run.

The benchmark is file-backed: it creates real, bounded LVS-owned temporary
files in the selected filesystem, performs direct I/O through `fio`, and removes
only its validated session files afterward. Raw block-device paths are never
accepted. Test size is limited to 1–8 GiB, and the CLI previews estimated
maximum writes before confirmation.

Root/system-drive benchmarking is excluded by default. Including it requires
explicit opt-in (`BENCHMARK ROOT` in the standalone CLI, or the corresponding
profile setting), and a completed root/system-drive result is forced to at
least `WARN`. Single-device CoW/Btrfs workspaces are supported with warnings;
their results may differ from raw-device or simpler non-CoW filesystem
behavior. Unresolved multi-device, virtual, removable, USB, and network-backed
mappings are ineligible.

Profiles may also opt into
`target_mode: all_internal_non_root_low_occupancy`. This mode selects only
eligible internal non-root drives whose deterministically selected writable
filesystem/workspace is at or below `max_used_percent`, which defaults to
`3.0`. Occupancy is measured from that selected filesystem/workspace, not
inferred from raw disk contents, and does not account for unmounted filesystems
on the same physical drive. Root/system drives are always excluded. Occupancy
and free space are rechecked immediately before each drive starts; if usage has
risen above the threshold, that drive is skipped before `fio` runs. Existing
USB, removable, network, virtual, ambiguous multi-device, and CoW/Btrfs safety
policies remain in effect.

Committed storage profiles are:

- `Storage Benchmark Quick`: one-run completion-based sequential benchmark of
  eligible internal drives; root/system drives are excluded by default.
- `Storage Benchmark Sequential`: five-run completion-based sequential
  benchmark of eligible internal drives; root/system drives are excluded by
  default.
- `Quick Test`: now ends with a one-run Storage Benchmark stage. Its committed
  profile explicitly opts into the root/system drive, so that stage is reported
  with at least `WARN` when the system drive is benchmarked.

`Storage Benchmark Quick` and `Storage Benchmark Sequential` remain unchanged
`all_internal` profiles. The low-occupancy mode is available for explicitly
configured profiles but is not their default.

## Enhanced Telemetry

Enhanced telemetry is session-scoped. At CLI or TUI launch, the suite may ask
whether to enable it for that session. Enabling it prepares sudo-backed
telemetry probes where available; the suite does not store the sudo password.

Enhanced telemetry can produce
`telemetry_privilege.source_mode: sudo_telemetry` when sudo-backed sources are
actually used. Skipping it produces normal-user telemetry and should be
expected to omit some privileged CPU package power or DIMM identity evidence
on some systems.

Advanced debug logging is separate from enhanced telemetry. Debug logging
affects additional logs/artifacts; it is not the control for sudo telemetry.

## Safety

Stress testing can expose unstable hardware, cooling, driver, firmware, or
power-delivery issues. Run with appropriate cooling, supervision, and data
backups. The suite reports telemetry where Linux exposes it, but missing or
limited telemetry is common across vendors and distributions.

## Current Status

Available workflows include:

- CLI profile selection, dry run/dependency checks, run setup, execution,
  result review, standalone Storage Benchmark, upload prompts, and pre-import
  sanity.
- TUI operator workflow for profile review, setup recall, dry run, run launch
  and cancellation, structured live telemetry and run-level elapsed/estimated
  remaining status, post-run review, result review, validation, pre-import
  sanity, comparison, artifacts, upload workflow, and core settings.
- Guided and advanced profile authoring with native stage display labels; active
  profiles no longer depend on label sidecars.
- Deterministic standalone report data, reusable chart-data JSON, and a
  self-contained offline HTML telemetry explorer for existing result folders:

  ```bash
  .venv/bin/python -m Modules.lvs_report "results/<result-folder>"
  ```
- QA wrapper JSON contracts for single-result and batch review.
- A public hardware/result coverage matrix with optional local result mappings.
- Storage Health inventory enrichment plus standalone and profile-based Storage
  Benchmark workflows, including sequential all-internal mode.
- Distinct CLI and TUI workflows for **Create Public-Safe Support Summary** and
  **Migrate LVS State**. Migration discovers bundles only in the configured
  bundle directory (with manual external-path entry), labels v1/v2 coverage,
  previews structured settings/profile/history changes, resolves only
  backend-approved conflicts, and requires explicit confirmation for destructive
  replacement. Applies use validated transactions with rollback and require an
  LVS restart. When deliberately included, v2 also restores the Shared Drive
  target and service-account credentials into a destination-owned private
  location. Results, archived profiles, sensor logs, and derived hardware state
  remain excluded.

The runtime version is `0.5.5-alpha`. Passing smoke runs capture expected
interactive output. Failures retain their assertion diagnostics.

Private migration export asks explicitly whether configured upload credentials
should be included. A credential-bearing bundle contains secret authentication
material and must be protected accordingly; excluding credentials makes upload
restoration incomplete. Result contents, sensor logs, vendor/test data, `.venv`,
and caches remain excluded. The public-safe support export never contains
credentials or private identifiers and is shareable; a migration bundle is not.

Still experimental or hardware-sensitive:

- GUI support is not currently implemented; future scope is TBD.
- Some GPU backend variants and lab profiles.
- Sensor coverage that depends on vendor/kernel exposure.
- Automated packaging and dependency installation.

Future hardware validation modules are TBD. Future work may include additional
workload modules and hardware-specific validation flows, but they are not
committed release scope.

Phase 1 contract clarification and Phase 2A artifact identity work are complete.
The coordinated canonical `parsed_results.json` migration remains deferred;
`parsed_results_custom.json` and its compatibility aliases remain unchanged.
New feature fields must continue to follow the forward-only snake_case and
semantic-unit policy in `OUTPUT_CONTRACT_INDEX.md`.

## Release Notes — v0.5.5-alpha

The release also includes the portable Environment Manager, native SSE2 and RAM
completed-work measurements, and experimental CPU ISA implementations.
See [the full release scope](docs/release_notes_v0.5.5-alpha.md)
and [the prior v0.5.4-alpha qualification](docs/release_notes_v0.5.4-alpha.md).

Normal direct project copying and execution require no provenance stamp,
packaging step, Git metadata or network access. The recorded physical-source
fingerprint and metadata-only release differences are documented in the notes.

## Release Notes — v0.5.2-alpha (historical)

These notes describe the unchanged release checkpoint, where SVE was explicit-only
and physically unverified. Subsequent Spark functional/sustained acceptance,
Snapdragon portability and the development-only highest-vector policy are documented
in [the SVE contract](docs/sve_fp32_fma_contract.md); they do not change that release.

This corrective alpha consolidates the six development checkpoints since
v0.5.1-alpha. Detailed commit scope, acceptance evidence, known limitations,
and a manual GitHub prerelease draft are in
[the v0.5.2-alpha release notes](docs/release_notes_v0.5.2-alpha.md).

- Genuine independently verified ARM64 NEON FP32/FMA, per-thread integrity,
  timestamped verified progress, and trimmed sustained-throughput analysis.
- Strict FP32/FMA evidence checks and additive compatibility retention.
- Bounded Vulkan slow-operation diagnostics; the historical GPU interruption's
  cause remains unresolved, not claimed fixed.
- Authoritative, fail-closed Vulkan UUID/PCI targeting, physically accepted on
  the three-GPU Gigabyte system, including two identical-model cards.
- Correct GPU inventory UUID association and evidence-backed memory classification.
- Automatic source fingerprinting and normal result/QA comparisons, without
  stamping, Git, network access, or a deployment-procedure change.
- Implemented experimental SVE FP32/FMA remains available for explicit functional
  testing only; ARM compilation, instruction emission, and physical execution
  acceptance are pending. SVE2/SME remain unimplemented.

No universal GPU/CPU saturation calibration, exhaustive VRAM coverage, or
all-hardware guarantee is implied. Alpha status remains appropriate.

The older release notes below describe support at each historical release, not
the current SVE implementation status documented above.

## Release Notes — v0.5.1-alpha

Linux Validation Suite v0.5.1-alpha is a focused bugfix update to v0.5.0-alpha.

- Native RAM workers receive allocation-scaled shutdown grace: 10 seconds plus
  0.25 seconds per allocated GiB, capped at 120 seconds. SIGTERM is sent
  immediately; the bounded allowance permits large mappings to finish cleanup.
- Native RAM results are checkpointed atomically before unmapping and finalized
  after cleanup. Completed verification, cleanup state, and process exit remain
  distinct evidence. Interrupted passes do not count as completed passes.
- SIGKILL, nonzero exits, missing verification, incomplete cleanup, and shutdown
  timeouts remain blocking failures. Historical results are not rewritten or
  reclassified, and established output fields remain compatible.
- Run summaries distinguish compute-stress purpose, backend-selection
  confidence, and analysis evidence instead of implying demonstrated GPU
  saturation. PL Validation's description now identifies its unchanged
  35-minute schedule.

### Validation and scope

- All 262 smoke tests and all 23 active profiles pass validation. Native helper
  compilation, shutdown/readback, safety, reports, imports, and output-contract
  regressions pass.
- Physical shutdown confirmation passed on Threadripper PRO 7965WX with a
  181.83 GB allocation and 9.52-second shutdown, and on Threadripper PRO 9995WX
  with a 242.55 GB allocation and 4.49-second shutdown. Both recorded completed
  verification and cleanup, zero errors, and exit code zero.
- The hardware-scalability contract, memory budgets, safety reserves, runtime
  guards, immediate safety handling, and historical compatibility are preserved.
  No new ISA implementation or numerical GPU saturation calibration is included.
- This remains an alpha. The hardware-coverage and telemetry limitations listed
  for v0.5.0-alpha still apply; the two confirmations do not establish universal
  hardware coverage.

## Release Notes — v0.5.0-alpha

Linux Validation Suite v0.5.0-alpha is a hardware-correctness and GPU-workload
alpha release. It builds on v0.4.0-alpha without changing the established
compatibility-era result contract.

### CPU and platform correctness

- Corrected AArch64 native CPU execution, fallback shutdown, worker-result
  persistence, instruction intent, and Power Auto fallback ordering.
- Added evidence-based ACPI thermal-zone provenance so ambiguous `acpitz`
  readings remain distinct platform zones rather than fabricated CPU-package
  temperatures, while preserving firmware trip safety.
- Added authoritative per-CPU MIDR discovery and Cortex-X925/A725 decoding,
  separating architectural identity from neutral capacity tiers, topology, and
  ISA capabilities.

### GPU discovery, telemetry, and memory semantics

- Preserved stable physical-GPU identity across telemetry, Vulkan/OpenCL
  providers, worker routing, compatibility output, and multi-GPU results.
- Corrected NVIDIA partial-telemetry and `N/A` handling so measured zero,
  unavailable measurements, unsupported fields, and query errors remain
  distinct without discarding valid power, temperature, clock, or utilization
  readings.
- Corrected unified/shared-memory presentation and budgeting: Vulkan
  device-local and OpenCL global capacities remain API measurements, not
  invented dedicated VRAM.
- Added generic non-PCI platform-GPU inventory and reporting while excluding
  software Vulkan devices, and preserved valid Vulkan memory type/heap index
  zero in compatibility serialization.

### Evaluation and Vulkan workload effectiveness

- Added explicit analysis intent and post-trim evidence quality, separating
  worker execution, functional validation, telemetry quality, threshold
  analysis, and sustained conclusions.
- Corrected GPU evaluation eligibility so functional and legacy stages cannot
  manufacture saturation verdicts, missing telemetry is not a measured miss,
  and verified allocation/readback remains independent of utilization
  heuristics.
- Improved sustained Vulkan compute stress with legal device-specific dispatch
  geometry, bounded adaptive batching, command-buffer reuse, time-based initial,
  periodic, and final readback verification, and low-overhead worker timing and
  GPU timestamp provenance.
- Corrected workload reporting so compute-stress intent is not presented as
  proof of numerical saturation or power saturation.

### Validation

- The complete non-hardware smoke suite passed: 262/262.
- All 23 active profiles and archived profile fixtures passed validation.
- Physical validation covered AArch64 CPU/Power Auto behavior and GPU execution,
  identity, telemetry, memory semantics, safety, and Vulkan worker integrity on
  materially different NVIDIA, AMD, Intel, and Qualcomm systems. This is broad
  acceptance evidence, not a claim of universal hardware coverage.

### Known limitations

- Universal numerical GPU saturation calibration was not performed.
- Extremely old and very small-memory GPU compatibility is not yet
  comprehensively physically tested.
- A legacy `card1` physical-identity label inconsistency remains a nonblocking
  follow-up.
- SVE, SVE2, and SME remain future AArch64 capability work. Alpha status remains
  appropriate.

## Release Notes — v0.3.1-alpha

Linux Validation Suite v0.3.1-alpha is a corrective alpha release for the
Heatsoak startup regression in v0.3.0-alpha. It preserves the architecture,
Power Auto, profile, and result behavior introduced in that release.

### Fixes

- Fixed Heatsoak exiting before worker launch because its unlogged runtime path
  referenced Python's `tempfile` module without importing it.
- Improved CLI launch-error containment so launch failures are reported to the
  operator without escaping the CLI session.
- Added regression coverage through the real shared Heatsoak manager, runner,
  Power Auto materialization, CLI, and TUI execution paths.

### Validation

- Confirmed a real AArch64 Heatsoak launch using the shared service path.
- Power Auto selected the expected `thermal_validated_fallback` path when
  package-power telemetry was unavailable.
- Real Python CPU and Qualcomm Adreno Vulkan workers launched, ran briefly, and
  were cleanly reaped through normal cancellation.
- The complete non-hardware smoke suite passed: 241/241.
- All 65 profiles validated successfully.

### Compatibility

No profile, configuration, result-schema, workload-policy, or operator migration
is required. Ordinary CPU Auto and existing v0.3.0-alpha compatibility behavior
remain unchanged.

This remains an alpha release.

## Release Notes — v0.3.0-alpha

Linux Validation Suite v0.3.0-alpha adds first-class AArch64 execution alongside
x86_64 and substantially improves CPU, power, memory, GPU, profile, and result
evidence behavior. It remains an alpha release intended for early hardware
validation and operator feedback.

### Highlights

- Added supported AArch64 execution, validated on Qualcomm Oryon and a Qualcomm
  Adreno integrated GPU.
- Added architecture-aware CPU instruction intent and heterogeneous-core-safe
  targeting.
- Added measured cross-backend Power Auto selection with truthful fallbacks
  when package-power telemetry is unavailable.
- Unified RAM and shared-GPU memory planning to prevent double counting and
  unsafe overcommit.
- Improved Vulkan compute, transfer/readback, stateful-memory, APU, and
  multi-GPU execution.
- Expanded verification, affinity, utilization, allocation, and worker evidence
  while preserving legacy result compatibility.
- Converted the standard PL, QA, and Quick profiles to architecture-portable
  CPU intent.
- Added an optional low-occupancy, non-root internal-drive Storage Benchmark
  target mode.

### Supported architectures

- x86_64 Linux
- AArch64 Linux

Support is architecture-specific rather than generic support for every ARM
version or unrelated architecture. At the v0.3.0-alpha checkpoint, AArch64
native vector execution covered NEON. Explicit ISA requests remain
architecture constrained and fail closed when unavailable.

### AArch64 support

- Added AArch64 architecture detection, helper readiness, topology, targeting,
  affinity, telemetry, and result-evidence policy.
- Added native AArch64 scalar and NEON CPU paths, verified stress-ng and Python
  CPU paths, and native, stress-ng, and Python RAM paths.
- Added platform plus PCI/DRM GPU discovery and verified Vulkan operation on
  Qualcomm Adreno.
- Preserved truthful behavior when CPU clocks, package watts, or other platform
  telemetry are unavailable.

### CPU and Power validation

- CPU targets now use the intersection of online CPUs and the process-allowed
  affinity set, including sparse and nonzero allowed CPU sets.
- Improved physical/logical topology, SMT grouping, Intel P/E hybrid-core
  detection, and CPUID-based P/E classification.
- Native ISA selection uses the common safe capability set across every
  targeted CPU, supporting heterogeneous-core-safe execution across verified
  SSE, AVX, AVX2, and AVX-512 tiers.
- Added `baseline_vector`, `high_throughput_vector`, and
  `highest_verified_vector`. On AArch64, the current baseline and
  high-throughput tiers both resolve to NEON and disclose that tier collapse.
- Exact ISA requests keep their explicit meaning and fail closed when the
  architecture or complete target CPU set cannot provide them.
- Power Auto is separate from ordinary CPU Auto. It compares viable native
  kernels, stress-ng matrixprod, and Python PBKDF2 candidates using measured
  CPU/package power when trustworthy telemetry exists.
- When trustworthy package-power telemetry is unavailable, Power Auto uses an
  explicitly reported architecture-appropriate fallback. The validated
  AArch64 fallback is based on thermal testing, while x86_64 uses a
  compatibility/capability fallback.

### Memory and GPU improvements

- Unified RAM and shared-GPU memory budgeting with one system reserve, exact
  worker assignments, launch-time planning, and a runtime allocation guard.
- Prevented shared system memory from being counted independently as both RAM
  and integrated-GPU memory, while keeping dedicated VRAM outside the shared
  system-memory pool.
- Fixed Python RAM continuous verification across the zero-pattern transition,
  retained stress-ng final verification and metrics, and improved native RAM
  final verification evidence.
- Added platform plus PCI/DRM GPU discovery, including Qualcomm Adreno, and
  improved integrated/discrete classification, AMD APU selection, and
  small-dGPU selection.
- Improved Vulkan compute/readback, transfer/readback, stateful-memory,
  shared-heap selection, allocation-count splitting, buffer planning, and
  integrated-GPU memory handling.
- Stabilized GPU telemetry association by physical platform/card/slot identity
  and improved multi-GPU execution across exercised Intel, AMD, NVIDIA, and
  platform paths.

### Profiles and workflow

- The PL Validation family, QA System Test Short v2, and Quick Test use
  architecture-aware CPU intent without requiring duplicated x86 and AArch64
  profile variants.
- Power Test explicitly uses Power Auto.
- Completed hardware campaign and confirmation profiles were archived outside
  normal discovery, but retained for historical reproduction rather than
  deleted. Normal discovery now presents the active operator set instead of
  campaign-only profiles.
- Added `all_internal_non_root_low_occupancy` for explicitly configured Storage
  Benchmark profiles, with unconditional root/system-drive exclusion and
  execution-time occupancy and free-space rechecks.
- TUI Results-view `G Upload` now targets the selected result path rather than
  relying only on the latest run directory. Successful moves refresh result
  inventory/selection while preserving the shared uploader and readiness flow.

### Reliability and evidence

- Added meaningful stress-ng `--verify` and metrics behavior, independent
  Python CPU/RAM verification, and native canary evidence.
- Expanded CPU utilization, target-set, affinity, worker-count, memory,
  allocation, and verification evidence.
- Improved Readiness, Dry Run, materialized launch-plan, and Advanced Debug
  evidence.
- Added memory-plan, telemetry, and worker evidence to
  `parsed_results_extended.json` while preserving the existing
  `parsed_results_custom.json` compatibility contract and aliases.
- Added contract identities to run manifests, dependency reports, and telemetry
  source maps.
- Added unit-correct `_gib` telemetry aliases while retaining existing `_gb`
  compatibility fields.

### Compatibility

Existing user profiles remain loadable. New profile fields are additive:
`cpu.power_auto` and `cpu.instruction_intent` are opt-in and use safe defaults
when absent. Explicit historical `instruction_set` values retain their original
meanings, and architecture-specific requests continue to fail closed rather
than silently downgrade.

`parsed_results_custom.json` and existing compatibility aliases remain intact.
`parsed_results_extended.json`, manifests, worker artifacts, and telemetry
outputs gain additive evidence.

Completed campaign profiles were moved, not deleted. Scripts or external tools
that hard-code their former paths may need adjustment because those historical
profiles now reside below `profiles/Archived/2026 Hardware Validation/`.

### Known limitations

- AArch64 native vector support in this historical release covered NEON.
- ARM GPU OpenCL was not hardware validated during this campaign. The OpenCL
  loader uses normal system discovery, but its hard-coded fallback list does
  not yet include common AArch64 multiarch paths.
- TUI selected-result Google Drive upload is software/regression validated.
  Physical end-to-end Google Drive integration was not exercised on the current
  host because the optional dependency and integration setup was incomplete.
- CPU/package-power telemetry availability varies by platform. Power Auto
  reports the selection mechanism it used and falls back truthfully where watts
  are unavailable.

These are capability boundaries and future expansion areas, not unresolved
release failures.

### Validation

AArch64 and x86_64 were exercised across five materially different final
Power Auto/instruction-intent confirmation systems. All 20 confirmation stages
were accepted: 17 `VALIDATED`, 3 `VALIDATED WITH EXPLAINED WARNING`, and no
current unresolved acceptance failures.

Real hardware acceptance included Qualcomm Oryon/NEON, Qualcomm Adreno Vulkan,
Intel hybrid P/E common-safe ISA behavior, x86 AVX-512 selection where common
and supported, measured Power Auto on multiple Intel and AMD systems, and the
AArch64 no-package-power fallback. This coverage does not imply validation of
every hardware combination.

The v0.3.0-alpha release audit passed all 240 non-hardware smoke tests.

## Default Configuration

The committed settings example uses `environment_mode: "end_user"`, so the CLI
starts with the public-facing operator workflow on a fresh clone. Local settings
can be adjusted after their initial creation.
