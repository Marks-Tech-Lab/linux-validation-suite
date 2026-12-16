# v0.5.5-alpha release readiness

Enterprise workload qualification and the passive mixed-source drive telemetry
confirmation are complete. The release is ready for tag disposition review. The accepted
v0.5.4-alpha data-drive, mixed-media, and native Bazzite Samsung system-drive
evidence remains the baseline. [Accepted v0.5.4-alpha scope](release_notes_v0.5.4-alpha.md)

The release uses guarded physical reads for qualified Linux md, linear LVM,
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
| Linux RAID10 | Four physical members of the mounted ext4 md array | Healthy idle array verified before the run. All four members passed the authenticated active-duration, read-only, budget and temperature checks. Same-boot canonical CLEAN recovery confirmed after transient shutdown. |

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
| `sde` | Mounted XFS | 33°C peak, hwmon |
| `sdf` | Mounted NTFS3 | 39°C peak, hwmon |
| `sdg` | Active linear LVM and imported ZFS on separate partitions with one physical worker | 36°C peak, hwmon |
| `sdh` | Imported ZFS on SAS | 31°C peak, SMART, diagnostic trip 65°C |

The 90-second stage allowed four guarded starts, staggered launch spacing, and
cleanup. This left 78 whole seconds for the workload after pre-admission work.
The retained `COMPLETED_WITH_WARNINGS` outcome includes the shortened stage
and shared access. The original verifier's 80-second predicate rejected the first
row and stopped before reporting the other targets. The corrected replay retains
the duration failure and reports all four authenticated read results. Originals,
the replay and checksums are retained in the private qualification archive.

### Retained RAID10 witness

The 96-second stage on `8fc2f398a97ce1e4ae946e02d81093f56bdfd017` left 84
configured seconds per worker. Each member completed 84.001 seconds, 672 reads
and 44,040,192 bytes at 7.9999 IOPS. The authorized caps were 8 IOPS and 524,288
bytes/s per member, with aggregates of 32 IOPS and 2,097,152 bytes/s. All four
used hwmon, with peak temperatures of 38°C, 35°C, 38°C and 38°C in member order
`sda` through `sdd`. Worker writes, discards, flushes and I/O errors were zero.
Native admission revocation, worker cleanup and production terminal replay passed.

The first recovery probe ran while the transient helper and identity reservation
were still active. The journal records both stopping successfully at 09:37:32
EST, and both units were inactive on the subsequent SSH inspection. The helper
allows a 30-second idle interval before shutdown. The revised post-run probe
waits up to 45 seconds for the two transient unit types, then applies the full
canonical recovery checks. The original witness and failed capture, journal,
activity verification, privileged CLEAN record and successful replay are retained in the private qualification archive.

## Passive individual-drive telemetry confirmation

The Bazzite bench produced a six-sample ordinary telemetry window without a
workload. Eight hwmon drives each recorded six distinct observations. The SAS
HDD reported 26°C through identity-validated SMART with a 65°C diagnostic
firmware trip. Its one distinct observation covered five rows, including four
cached rows, and the first row was pending. The nine drive assessments passed
within the observed window. No drive was marked exercised.

Reconciliation matched raw readings and timestamps to individual stage
minimums, averages, maximums, first and last readings, sample counts and
coverage. It checked physical identities, sources, secondary channels, thermal
assessments, standalone HTML and its embedded interactive chart payload. The
failed initial attempt and successful confirmation are preserved separately in
the private archive. Individual overtemperature failure and unassessed
telemetry are covered by the automated report fixture. The passive bench
confirmation exercised temperatures below policy thresholds.
