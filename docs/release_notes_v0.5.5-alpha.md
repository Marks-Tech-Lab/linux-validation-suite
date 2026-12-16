# Linux Validation Suite v0.5.5-alpha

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
