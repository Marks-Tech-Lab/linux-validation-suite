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
| Enterprise data | Mounted XFS and NTFS3 SATA HDDs, a SATA SSD shared by an active ext4 LVM volume and ZFS, and the Toshiba SAS HDD in a separate ZFS pool | Mounts verified over SSH. Authenticated reads and live SMART fallback evidence pending operator execution. |
| Linux RAID10 | Four known physical members of the mounted ext4 md array | Kernel membership and running synchronization verified. Controlled measurement requires `sync_action=idle` and `degraded=0`. |

The two presets are staged on `lvs-native` in `~/LVS-Enterprise-Thermal`.
The operator enters sudo locally and uses ordinary LVS startup and **Review and
run**. Each preset requests 90 seconds at 8 IOPS per physical drive with 64 KiB
read-only requests. The second command is gated on an idle, healthy array.

```sh
ssh -t -o StrictHostKeyChecking=yes lvs-native '~/LVS-Enterprise-Thermal/.physical-acceptance/enterprise/operator.sh data'
ssh -t -o StrictHostKeyChecking=yes lvs-native '~/LVS-Enterprise-Thermal/.physical-acceptance/enterprise/operator.sh raid'
```

Select the named preset and verify its four listed identities. Exit LVS normally.
The wrapper captures same-boot recovery and checks authenticated reads, exact
physical coverage, revocation and canonical `CLEAN` before accepting either run.
