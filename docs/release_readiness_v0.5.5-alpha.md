# v0.5.5-alpha release readiness

Release packaging is pending enterprise physical acceptance. The accepted
v0.5.4-alpha data-drive, mixed-media, and native Bazzite Samsung system-drive
evidence remains the baseline. [Accepted v0.5.4-alpha scope](release_notes_v0.5.4-alpha.md)

The candidate uses guarded physical reads for qualified Linux md, linear LVM,
and imported ZFS, including mixed ownership on a single drive. It retains the
seven production profiles and their 41 stages, automatic aggregate budgets,
50% automatic data intensity, and 25% intensity for an explicitly authorized
system drive. [Topology and compatibility](storage_thermal_shared_data.md)

The preparation workflow prefers the hottest associated native reading, with
identity-validated SMART JSON fallback. The run review can acknowledge genuinely
unavailable telemetry for exact drives and stages. Probe failures, lost
monitoring, or a measured emergency stop are recorded separately. The configurable
warning and workload-stop defaults are HDD 50°C/70°C, SATA/SAS SSD 60°C/90°C,
and NVMe 70°C/90°C. Operators must apply lower overrides where appropriate for
their hardware. Firmware thresholds are diagnostic and native thermal protection
stays active. [Operator workflow](storage_thermal_on_demand.md)

## Prepared physical bench

| Witness | Reviewed endpoints | Evidence |
| --- | --- | --- |
| Enterprise data | Mounted XFS and NTFS3 SATA HDDs, a SATA SSD shared by an active ext4 LVM volume and ZFS, and the Toshiba SAS HDD in a separate ZFS pool | Authenticated physical reads and associated monitoring verified on all four targets. Canonical recovery is CLEAN. The separate 80-second witness floor was unmet on all four targets. |
| Linux RAID10 | Four known physical members of the mounted ext4 md array | Kernel membership and running synchronization verified. Controlled measurement requires `sync_action=idle` and `degraded=0`. |

### Retained enterprise data run

The run used candidate `8fc2f398a97ce1e4ae946e02d81093f56bdfd017`. Each drive
completed its assigned 78 seconds with 78.001 seconds of activity, 624 reads,
40,894,464 bytes and 7.9999 IOPS. All four guarded workers committed admission,
exited successfully, and were reaped. Worker write, discard, flush and error
counts were zero. The adapter and run manifest agree, confirm admission
revocation, and pass production terminal replay. The same-boot recovery records
show CLEAN, confirmed cleanup, and one unchanged canonical scope anchor.

| Target | Physical compatibility observed | Temperature |
| --- | --- | --- |
| `sde` · `00020TJ5` | Mounted XFS | 33°C peak, hwmon |
| `sdf` · `B8G8HJVW` | Mounted NTFS3 | 39°C peak, hwmon |
| `sdg` · `MB1903051004C7008` | Active linear LVM and imported ZFS on separate partitions with one physical worker | 36°C peak, hwmon |
| `sdh` · `86C2A02EF5RL` | Imported ZFS on SAS | 31°C peak, SMART, diagnostic trip 65°C |

The 90-second stage allowed four guarded starts, staggered launch spacing, and
cleanup. This left 78 whole seconds for the workload after pre-admission work.
The retained `COMPLETED_WITH_WARNINGS` outcome includes the shortened stage
and shared access. The original verifier's 80-second predicate rejected the first
row and stopped before reporting the other targets. The corrected replay retains
the duration failure and reports all four authenticated read results. Originals,
the replay and checksums are archived in `results/Archived/enterprise-bazzite-20261215`.

### Pending RAID10 witness

The operator enters sudo locally and uses ordinary LVS startup and **Review and
run**. The RAID-only preset uses a 96-second stage to leave time for four guarded
starts and cleanup. It keeps 8 IOPS per physical member, 64 KiB read-only
requests, required monitoring, the 80-second active floor, and the existing
90-second active ceiling. The command is gated on an idle, healthy array.

```sh
ssh -t -o StrictHostKeyChecking=yes lvs-native '~/LVS-Enterprise-Thermal/.physical-acceptance/enterprise/operator-v2.sh raid'
```

Select the named preset and verify its four listed identities. Exit LVS normally.
The wrapper captures same-boot recovery and checks authenticated reads, exact
physical coverage, revocation and canonical `CLEAN` before accepting the run.
