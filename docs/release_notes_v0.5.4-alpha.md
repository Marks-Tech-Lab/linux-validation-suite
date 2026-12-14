# Linux Validation Suite v0.5.4-alpha

This release qualifies a bounded native system-drive Thermal Assist path on
Bazzite and closes the scoped data-drive and mixed-media production milestone.
Use ordinary CLI or TUI startup authorization, select one system drive in
Stage Overrides, acknowledge co-located records, and confirm the privileged
readiness result in **Review and run**. The physical witness used the CLI.
Thermal Assist remains an experimental shared read-only auxiliary workload.

## Qualified physical evidence

| Coverage | Accepted scope |
| --- | --- |
| Native system drive | On x86-64 Bazzite Kinoite with OSTree composefs, single-device Btrfs and unbacked zram, the internal Samsung MZVL8512HELU-00BH1 was the sole selected and exercised drive. Six other drives stayed connected and unselected. On `1cb82db73feaa88c47457ef69fb5ba7aab2f0c9d`, the 90-second stage delivered 84.001 seconds of authenticated work at 7.9999 IOPS, 672 reads and 44,040,192 bytes. The hottest sensor rose from 47.85°C to 56.85°C. Revocation, worker reaping, zero outstanding descriptors and canonical CLEAN recovery were confirmed. |
| Samsung data drive | The mounted Samsung 9100 PRO integrated shared-read trial delivered 8 IOPS for 87.002 seconds with matched whole-device read counts and clean recovery. Earlier Samsung standalone, mounted LUKS/Btrfs, low-rate heating and temperature-stop evidence retains its recorded scope. [Integrated functional acceptance](storage_thermal_stage2b5_functional_acceptance.md) |
| HDD data drive | The dedicated bench HDD qualified at 7 IOPS for 87.001 seconds. The matched screens recorded approximately 7, 15, 22 and 30 IOPS. The combined 22 → 30 IOPS campaign completed both arms with independent byte reconciliation and CLEAN recovery. The measured heating remained below the 3°C pilot usefulness floor. [HDD evidence and calibration](storage_thermal_stage2b5_calibration.md) |
| Kioxia data drive | The bounded arm on `b0bc96c` delivered 38,336 reads and 2,512,388,096 bytes in 599.001 seconds at 64 IOPS. Independent counters matched the authenticated reads, and final recovery was CLEAN. Temperature held at 29.85°C at the available resolution. The 256 IOPS arm reached passive observation only. Its 1.94°C baseline drift exceeded the approved 1°C match tolerance, and no workload was admitted. |
| Mixed HDD/NVMe | On `4202d3f`, the HDD and Kioxia ran concurrently for at least 894.986 seconds in the trimmed primary window at approximately 15 and 7 IOPS. Independent counters matched exact worker bytes, aggregate cap rejection was verified, and canonical recovery was CLEAN. The ON auxiliary outcome remains `STOPPED` for stage-lease expiry. Both primary runs passed. The adjacent pair is descriptive evidence because starting temperatures differed, so reciprocal interference and nominal mixed-arm completion remain deferred. |

The native witness retains `COMPLETED_WITH_WARNINGS`. The shared read-only
provider is experimental, and the stage reserved six seconds for startup and
teardown. The worker completed its configured 84-second interval. The
terminal replay found no temperature warning, worker writes, discards,
flushes, I/O errors, or cleanup failure. A Thermal Assist-only stage carries
a primary verdict of `not_applicable`.

## Temperature policy and limits

NVMe defaults to a **70°C warning** and **90°C emergency stop**. Operators
can override both. Other media require a configured stop. Required monitoring
uses the hottest associated sensor and the same effective stop for admission
and runtime. Firmware-reported thresholds are diagnostic. Hardware-native
protections remain active. These defaults are LVS policy values.

Support is scoped to the tested topology and parameters. Native ext4 and
encrypted-root fixtures provide software evidence. Physical qualification
of those layouts, disk-backed swap on the selected system drive, ambiguous
or unsupported storage stacks, and external drives are outside this release
scope. The 256 IOPS Kioxia experiment, higher-rate HDD work, further heating
optimization, broader native and multi-drive qualification, and reciprocal
interference characterization are deferred. Thermal Assist supplies bounded
read activity. Storage integrity and benchmark claims require their own
evidence.

The release commits after the physical witness update presentation and
release metadata. The witness originals and canonical reconciliation are
retained in the private evidence archive. [On-demand workflow](storage_thermal_on_demand.md)
