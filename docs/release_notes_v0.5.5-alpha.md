# Linux Validation Suite v0.5.5-alpha

This prerelease consolidates changes since the published v0.5.3-alpha,
including the scoped v0.5.4-alpha checkpoint.

## Environment Manager

The portable POSIX `setup.sh` bootstrap delegates to the normal-user
Environment Manager. It supports interpreter selection, health checks, guided
repair and rebuild, recoverable backups, pinned dependencies and local
wheelhouses. Optional system-prerequisite reporting includes trusted
`smartctl` for Thermal Assist. Implementation and software validation are
complete. Broader real-host environment deployment remains separately scoped.
[Environment Manager guide](environment_manager.md)

## Completed-work measurements

Native SSE2 FP32 and integer workers count executed iterations, including
completed work from partial batches. Native RAM workers record logical bytes
processed and successfully compared. Versioned sidecars and trimmed-stage
analysis report observed deltas and coverage independently of primary verdicts.
SSE2 FP32 algorithmic work and verified RAM readback are specific to those
instrumented workers. Physical DRAM throughput, retired instructions and
other ISA or backend work rates require separate evidence.
[Measurement contract and validation](primary_completed_work.md)

## Experimental CPU ISA workloads

| ISA | Selection | Physical scope |
| --- | --- | --- |
| AVX-VNNI and AVX-512 VNNI | `avx_vnni`, `avx512_vnni` | Arithmetic and sustained-stress acceptance for 256-bit AVX-VNNI on tested Core Ultra and Ryzen systems and 512-bit AVX-512 VNNI on the tested Ryzen system. [VNNI evidence](vnni_dot_product_contract.md) |
| NEON DotProd, I8MM, FP16, FHM and BF16 | `neon_dotprod`, `neon_i8mm`, `neon_fp16`, `neon_fhm`, `neon_bf16` | Arithmetic and sustained-stress acceptance on tested GB10 Spark and Snapdragon X1 Plus configurations. [DotProd](neon_dotprod_contract.md), [I8MM](neon_i8mm_contract.md), [FP16/FHM](neon_fp16_fhm_contract.md), [BF16](neon_bf16_contract.md) |
| SVE2 signed widening and SVE I8MM | `sve2_smlal`, `sve_i8mm` | Arithmetic and sustained-stress acceptance on GB10 Spark at 128-bit VL. Snapdragon evidence covers baseline helper portability and explicit unsupported-request rejection. [SVE2 SMLAL](sve2_smlal_contract.md), [SVE I8MM](sve_i8mm_contract.md) |

These additions are explicit-only and fail closed when required capabilities
are unavailable. Ordinary Auto, generic vector intents and Power Auto keep
their established policies. The operator-selected `highest_verified_vector`
intent continues to consider SVE FP32/FMA on eligible AArch64 systems.
Wider SVE vector lengths, other implementations, SVE BF16, SVE2 QRDMLA, SME
and the planned x86 specialized workloads remain outside the accepted scope.

## Thermal Assist

The normal CLI and TUI prepare the protected helper on demand using trusted
system tools or a private build of qualified fio. Run review shows privileged
eligibility, exact bounds and the consent scope before admission. The lifecycle
guards reconcile revocation, ownership, cleanup and terminal evidence.
Legacy installed-runtime retirement is supported within its documented scope.
[On-demand and migration workflow](storage_thermal_on_demand.md)

Thermal Assist adds guarded shared reads on physical members of qualified Linux
md, linear LVM and imported ZFS layouts, including overlapping ownership. Each
physical drive gets one worker and one budget. The seven production profiles
use shared read-only access, automatic aggregate budgets and required monitoring
across 41 stages. Automatic eligible internal data drives use 50% intensity.
Ordinary review can authorize system-drive reads across enabled stages at 25%
intensity, with explicit run-local consent and privileged eligibility checks.
Thermal Assist reports independently of primary validation and Storage Benchmark.
[Operator workflow](storage_thermal_on_demand.md)

## Physical qualification

- **Linux md RAID10 with ext4.** All four members completed 84.001 seconds of
  authenticated reads at 7.9999 IOPS each. Each worker recorded 672 reads and
  44,040,192 bytes. All four used hwmon. Worker writes, discards, flushes and
  I/O errors were zero. Revocation and same-boot canonical CLEAN recovery passed.
- **Enterprise data and SAS SMART.** Mounted XFS and NTFS3, an SSD with active
  linear LVM and imported ZFS, and a SAS HDD in a separate imported ZFS pool
  each completed 78.001 seconds at 7.9999 IOPS with clean recovery. The SAS HDD
  used SMART monitoring. This establishes physical compatibility. The separate
  80-second duration floor remained unmet for all four data drives.
- **Prior qualification.** The accepted native Bazzite Samsung system-drive,
  HDD and NVMe data-drive, and mixed-media evidence retains its original scope.
  [v0.5.4-alpha evidence](release_notes_v0.5.4-alpha.md)

The shared read-only witnesses retain `COMPLETED_WITH_WARNINGS` and report
their shortened lease-bound worker intervals. The original records and
canonical reconciliation are retained in the private evidence archive.
[Release-readiness evidence](release_readiness_v0.5.5-alpha.md)

## Individual-drive thermal validation

Ordinary stages collect per-drive temperatures with native hwmon and admitted
SMART access, including drives without Thermal Assist activity. The reports
include temperature ranges, first and last observations, coverage and
per-drive thermal assessments. An observed emergency temperature contributes
a system thermal failure independently of primary worker execution. Unavailable
telemetry stays unassessed. CSV, text, parsed data, and standalone reports use
the same physical-drive records. Passive Bazzite confirmation reconciled nine
drives through raw CSV, parsed results, standalone HTML and interactive charts.
Eight drives used hwmon and the SAS HDD used SMART. The SAS observation was
counted once across five covered rows. Physical sampling stayed below warning
thresholds. Individual overtemperature failure was verified in automated
report tests. [Telemetry and configuration](storage_thermal_on_demand.md#drive-temperatures-in-ordinary-runs)

## Temperature policy

LVS prefers the hottest associated native sensor and supports identity-validated
SMART JSON fallback. Run review can explicitly authorize bounded operation on
identified drives with genuinely unavailable telemetry. Loss of established
monitoring and measured overtemperature retain their safety stops.

| Media | Warning | Emergency stop |
| --- | ---: | ---: |
| HDD | 50°C | 70°C |
| SATA/SAS SSD | 60°C | 90°C |
| NVMe | 70°C | 90°C |

Warnings report elevated temperature. The configured emergency stop governs
admission and terminates the auxiliary workload at the same threshold. These
are configurable LVS policy values. Operators must use lower overrides where
hardware requires them. Firmware-reported thresholds are diagnostic and native
hardware protections remain active.

## Scope and limitations

Supported physical drives can be blank, initialized, uninitialized, formatted
or unformatted. Eligibility follows device identity, media, protocol and
authoritative storage ancestry. Multi-device Btrfs, multi-namespace NVMe,
external devices, unverified hardware RAID, and unsupported md, LVM and ZFS
layouts remain outside this scope. Further heating optimization and workload
interference measurements remain deferred. [Storage compatibility](storage_thermal_shared_data.md)
