# Stage 2B-5 calibration and qualification sequence

## Provisional moderate-use production policy

The maintainer adopted **`thermal_moderate_v2`** for monitored shared
internal data-drive stages using the existing 64 KiB random-read QD1 workload.
The 50% ordinary and 25% system-drive profile settings are unchanged.
Previously accepted admission, deployment, and recovery evidence retains its scope.

### What the existing evidence supports

| Witness | Measured result | What remains open |
| --- | --- | --- |
| B9G50G9F HDD matched screens | Approximately 7, 15, 22 and 30 IOPS for ten minutes each. Whole-device busy time was about 30% at 22 IOPS and 41% at 30 IOPS, with mean block-layer read time around 13.7 ms. The 30 IOPS arm rose 2°C over matched idle with 1°C sensor resolution and no intake ambient measurement. | 40 IOPS is a reasonable next point on a qualified bench HDD. The 60 IOPS point may approach saturation on slower disks. |
| December 17 production Power stage | Four SATA HDDs sustained approximately 15 IOPS each for 584 seconds. Mean fio read completion latency ranged from 16.7 to 18.6 ms and p95 from 20.3 to 23.9 ms. Three drives recorded p99 near 219–221 ms. SMART peaks were 41–44°C. CPU and both GPU workers completed with two GPU temperature warnings. | No matched off/on trial, intake ambient, continuous block busy data, or separate drive power measurement. Completion and verification counts alone do not measure interference. |
| Enterprise and RAID10 qualification | Four RAID10 members each delivered 8 IOPS for 84 seconds. The mounted SATA SSD used by LVM and ZFS and the other enterprise targets each delivered 8 IOPS for 78 seconds. The SATA SSD reached 36°C. | Physical execution at the qualified rates says little about moderate flash activity, latency or controller contention at scale. |
| Samsung / Kioxia NVMe | Samsung data-drive trial delivered 8 IOPS for 87 seconds. Kioxia delivered 64 IOPS and 4 MiB/s for 599 seconds with matching device counters and unchanged 29.85°C at the available resolution. The planned 256 IOPS arm never ran because its idle baseline drifted. A mixed HDD/NVMe arm overlapped for at least 895 seconds near 15 and 7 IOPS. | No high-rate SSD characterization, drive power comparison, or controlled primary-work interference result. |

Sources include the [enterprise qualification](release_readiness_v0.5.5-alpha.md),
[NVMe and mixed-media evidence](release_notes_v0.5.4-alpha.md), the HDD screens
below, and the saved December 17 12:05:24 PL Validation manifest. Retained CPU
and GPU power telemetry describes those components. Drive-rail power and
whole-system power attributable to storage are unavailable in these comparisons.

### Rates and calibration limits

The rates are provisional engineering defaults. The last column is one
second divided by assigned IOPS. It shows the mean time available per
request at QD1 before software and pacing overhead.

| Media | Historical data rate at 50% | Provisional data rate at 50% | System drive at 25% | Mean time budget at new rate |
| --- | ---: | ---: | ---: | ---: |
| SATA/SAS HDD | 15 IOPS | 40 IOPS / 2.5 MiB/s | 7 IOPS / 0.4375 MiB/s | 25 ms |
| SATA/SAS SSD | 64 IOPS | 1,024 IOPS / 64 MiB/s | 32 IOPS / 2 MiB/s | 0.977 ms |
| NVMe SSD | 128 IOPS | 2,048 IOPS / 128 MiB/s | 64 IOPS / 4 MiB/s | 0.488 ms |

For monitored shared data drives at 64 KiB, percentage settings scale from
zero to the moderate point at 50%, with whole-IOPS rounding down. Settings
from 50% through 100% share that provisional ceiling. Advanced requests
remain bounded by the same ceiling and their requested IOPS and throughput.
System drives retain their prior absolute policy in percentage and advanced
modes. Exclusive access, approved unmonitored plans, and alternate block
sizes retain the existing pilot bounds.

Source and result records retain the policy ID, configured intensity, media
class, assigned rates, and achieved fio counters. Historical configurations
and results retain `thermal_pilot_v1` calculations. The existing
`StorageThermal` activity projection keeps its Baselines v4 fields.

### Normal production follow-up

At the adopted rates, 24 HDDs would request 960 IOPS / 60 MiB/s. Twenty-four
SATA/SAS SSDs would request 24,576 IOPS / 1.5 GiB/s. Eight NVMe drives would
request 16,384 IOPS / 1 GiB/s. Automatic budgeting sums verified eligible
per-drive rates. Review shows the scheduled drives, per-drive rates, and
aggregate assigned traffic. Existing manual IOPS and bandwidth budgets,
memory and descriptor checks, and deadline reservations still apply.
Insufficient budget blocks the plan. Selecting fewer drives can reduce
aggregate demand while retaining each selected drive's assigned rate.
Automatic totals give no assurance about shared HBA, SATA/SAS expander,
PCIe switch, or root-port capacity.

These rates do not establish equal device utilization across media, a fixed
temperature increase, heating equivalence, or negligible primary-work
interference. QD1 can reach latency or controller limits before meeting the
assigned rate. Read-only traffic cannot reproduce flash programming, write
amplification or write-heavy SSD heat. Normal production runs will provide
evidence on achieved rates, kernel activity, latency, temperatures and
primary-work outcomes across available configurations. Effective cooling can
keep temperatures stable during meaningful activity. No separate physical
campaign or higher-intensity policy is scheduled.

December 17 production follow-up on SE-CC-0004 and AC-CC-0273 confirmed
approximately 40 IOPS per admitted HDD on six and four drives respectively,
with roughly 55–65% average measured kernel busy time. The two internal
data drives blocked by unverified LVM/ZFS ownership on SE-CC-0004 remained
idle. During AC-CC-0273 Power, all four HDD workers stopped after 555–559s
when SMART refreshes became stale. Fresh final readings were available and
cleanup was confirmed. The cause of the delayed refresh remains unconfirmed.
The eight-second freshness requirement and monitoring-loss safety stops are
unchanged. Stage-deadline stops in both runs corresponded to the fixed primary
stage lease, variable preparation time and staggered starts; these shortened
intervals remain visible in the auxiliary outcome. Candidate rates for
blocked drives remain in readiness diagnostics, with assignment unavailable
in the activity projection. SSD and NVMe rates retain their provisional status.

December 18 production observation on BB-SE-0005 used Bazzite 45, kernel
7.3.5-ogc3.1.fc45.x86_64, a dual AMD EPYC 9535 platform with 256 logical CPUs,
and five local PCIe NVMe drives. The two Solidigm SB5PH27X076T 7.68 TB U.2
drives (firmware G70YG150) each exposed one live namespace, NSID 1, with a
distinct controller, serial and NGUID. Both negotiated PCIe 5.0 ×4. The
protected readiness and execution records from the two manually aborted PL
Validation 24hr runs at 16:20:31 and 16:29:04 confirm all five NVMe targets
were ready, admitted and exercised under `thermal_moderate_v2`. The source
fingerprint `2e56c5b6c551afa17d87ac1bdf208b1e8ac671a0640f537a29404c496056578f`
matches revision `12fe9c8b9e1da935fb0279a21b9410801dfb83cc`.

The second run assigned 2,048 IOPS / 128 MiB/s to each drive. The following
are the actual worker and independently measured block-counter results.

| Solidigm endpoint | Active time | Reads | Achieved IOPS / MiB/s | Mean fio completion latency | Trimmed whole-device IOPS / busy | Temperature |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| nvme1n1, PHCP614000N37P6CGN, PCI 0000:74:00.0 | 113.910 s | 58,677 | 515.12 / 32.19 | 1.941 ms | 514.79 / 0.24% | 46.85°C |
| nvme2n1, PHCP614000FS7P6CGN, PCI 0000:04:00.0 | 112.703 s | 60,533 | 537.10 / 33.57 | 1.862 ms | 562.58 / 0.72% | 45.85°C |

The first attempt achieved 521 and 543 IOPS respectively. Both drives had
three associated native hwmon sensors, complete temperature observations
and no thermal stop. Both attempts confirmed read-only guards, stable
identities, zero fio errors or writes, revocation and cleanup. The USB system
drive and zram were excluded. In the second run the trimmed device activity
coverage was 94.5% (20 intervals), with zero device writes on both Solidigm
drives. The CPU and two GPU workers recorded successful verification before
the operator stopped the run, which retained its manually aborted verdict.

Direct SSH inspection after both attempts found 105,795 and 109,020 kernel
completed reads, consistent with the combined fio read counts of 105,359 and
108,584 plus other reads. Cumulative block-layer read times were 2,227 and
2,407 ms, about 21–22 µs per kernel request. The kernel busy counters therefore
represent a different measurement from the much longer end-to-end synchronous
fio completion latency. At QD1 the latter limits achieved IOPS before the
configured cap. The exact source of the extra latency is unconfirmed. Low
busy percentages and stable temperatures do not establish absent workload
activity. [Linux I/O statistics fields](https://docs.kernel.org/admin-guide/iostats.html).
The two attempts establish successful guarded execution and cancellation only.
Sustained heating effectiveness and primary workload interference remain
normal production observations. No rate, guard or eligibility change is
justified by these results.

#### BB-SE-0005 controlled CPU scheduling comparison

The December 18 17:10:01 comparison used the same portable `12fe9c8`
deployment, five physical NVMe drives and `thermal_moderate_v2` policy.
Two 60-second stage windows used the existing guarded 64 KiB random-read
QD1 engine at 2,048 IOPS / 128 MiB/s per drive. The first window had idle
CPUs. The second used the production native AVX-512 FMA CPU helper with
256 threads on the same 256 logical CPUs. GPU load was absent from both
windows. Observed CPU activity was approximately 0.28% and 100% respectively.
Actual fio runtimes were 48.0 and 47.0 seconds per worker after bounded
stage preparation and launch reservations.

| Physical endpoint | Idle → loaded fio IOPS | Idle → loaded mean fio latency (µs) | Idle → loaded kernel read latency (µs) | Idle → loaded kernel busy (%) | Loaded I/O-thread run-queue wait (s) | Idle → loaded peak temperature (°C) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| nvme0n1, Samsung 990 PRO 4 TB | 2,048 → 1,211 | 40.63 → 825.60 | 36.38 → 382.31 | 7.36 → 44.18 | 22.16 | 34.85 → 34.85 |
| nvme1n1, Solidigm 7.68 TB | 2,048 → 513 | 21.18 → 1,947.80 | 17.73 → 20.63 | 3.20 → 0.38 | 40.07 | 47.85 → 47.85 |
| nvme2n1, Solidigm 7.68 TB | 2,048 → 509 | 22.59 → 1,965.59 | 18.71 → 19.95 | 3.35 → 0.41 | 40.08 | 46.85 → 46.85 |
| nvme3n1, Samsung 990 PRO 2 TB | 2,048 → 1,509 | 92.61 → 662.40 | 88.38 → 393.03 | 17.79 → 58.88 | 16.24 | 42.85 → 40.85 |
| nvme4n1, Samsung PM9C1b 2 TB | 2,048 → 1,221 | 133.19 → 818.85 | 128.37 → 452.16 | 26.03 → 53.89 | 17.08 | 44.85 → 43.85 |

Fio results cover each worker's full active interval. Kernel and scheduler
measurements use the common all-five-worker intervals of 42.597 seconds
idle and 40.568 seconds loaded. All five I/O threads used normal Linux
scheduling (`SCHED_OTHER`, nice 0), CPU affinity 0–255, and allowed NUMA
memory nodes 0–1. Both Solidigm I/O threads were observed on their local
NUMA node during the loaded interval. Their loaded run-queue waits accounted
for approximately 98.8% of that interval, with 1.936 and 1.951 ms of mean
run-queue wait per completed block read. Idle waits were only 3–5 ms across
the full common interval. The two Solidigm devices thus delivered their
assigned rates under idle conditions and retained short kernel read times
under load. CPU scheduling delay was the principal cause of their reduced
achieved rates during concurrent saturation. Samsung threads also waited
substantially, with increasingly long block-layer request times under load.
The relative contributions of scheduler placement, wake-up behavior and
device-specific request paths to that difference need further isolation.

Both comparisons retained valid temperature monitoring and read-only guard
evidence, five exercised drives, zero fio errors and confirmed admission
revocation, worker cleanup and transient identity retirement. The CPU helper
exited and CPU utilization was measured, with no persisted CPU verification
result for this short comparison. Neither arm constitutes completed primary
validation or heating-effectiveness qualification.

The original comparison result JSON and two-second `/proc` scheduler,
context-switch, CPU activity, physical-drive counter and temperature samples
are preserved in the local evidence archive
`results/Archived/2026-12-18_17-10-01_BB-SE-0005_QD1_Scheduling_Comparison/`.
The archive includes a verified `SHA256SUMS` inventory.
The production deployment continues using the existing policy and engine.

**Targeted scheduling follow-up (deferred):** evaluate bounded, portable
ways to reduce auxiliary run-queue delay under concurrent primary workloads.
Any candidate must preserve primary CPU thread targeting, genuine execution,
integrity verification, useful throughput, clock behavior, power and thermal
characteristics, as well as GPU/RAM behavior and the existing storage safety
contract. Compare matched baseline and candidate conditions with per-worker
scheduler runtime, wait time, affinity, context switches, achieved I/O,
primary throughput, clock, power and temperature evidence. Establish limits
from real CPU and storage capabilities and demonstrate sensible behavior on
low-core-count, high-core-count, heterogeneous and dense-storage systems.
Keep reduced auxiliary coverage or achieved activity visible when resources
are constrained. Scheduling or I/O engine changes require a separately
reviewed design and focused verification before production adoption.

### Physical-drive activity contract for Baselines v4

The additive `linux_validation_suite.physical_drive_activity` version 1
object has scope `whole_device_block_io`. Compatibility JSON stores it at
`Segments[].StorageActivity`. Extended JSON stores it at
`storage_activity_by_stage[]` with `stage_id`. The normalized LVS report
stores it at `stages[].storage_activity`. Each drive is identified by
`physical_drive_id` and includes its block endpoint(s), attachment and
identity status. Join by stable physical identity within the stage. A
repeated ambiguous identity is diagnostic and carries no measured activity.

`raw_telemetry.csv` holds `storage_drive_N_activity_{busy_percent,read_iops,write_iops,read_bps,write_bps}`
plus `_end_monotonic`, `_interval_seconds` and `_status` under the same stem.
`telemetry_source_map.json` describes the device indexes, status codes,
provider, and units. Rates come from one `/proc/diskstats` snapshot per
collection interval and use 512-byte kernel sectors. Only complete sample
intervals within a stage's trimmed analysis window contribute to statistics.
The per-drive `metrics` entries contain `min`, time-weighted `avg`, `max`,
`sample_count`, `observed_seconds` and `coverage_fraction`. Missing values
are null; genuine idle measurements can be zero. Charts show interval data
without joining across unavailable spans. Integer tick and collection skew
can slightly overshoot 100% busy. The sampler limits an overshoot of at most
10 ms to 100% and leaves larger overshoots unavailable.

Virtual layers and partitions are omitted to avoid counting their underlying
drive traffic twice. Ambiguous multipath identities are unmeasured.
Known independent namespaces on one local NVMe controller contribute to the
controller's read and write rates, but overlapping namespace busy times
cannot be combined into physical busy time. Busy is therefore unavailable
for these groups. A newly visible namespace invalidates the existing group
until the original membership returns or LVS refreshes inventory on a new run.
Device disappearance, replacement, reset and missing
snapshots break the interval. Inventory is bound at run start, so hot-added
endpoints are picked up on a subsequent run. Unresolved native multipath or
controller-virtualized volumes do not establish complete physical coverage.
[Linux I/O statistics](https://docs.kernel.org/admin-guide/iostats.html) and
[block counter units](https://docs.kernel.org/block/stat.html).

Import these as informational `storage_busy_percent`, `storage_read_iops`,
`storage_write_iops`, `storage_read_bps` and `storage_write_bps`. Keep the
recorded coverage and unit for each statistic. The existing
`Segments[].StorageThermal` export supplies assigned rates and achieved
auxiliary fio counters. It remains separate from all-process device activity,
kernel busy time, and the configured intensity.
When authenticated terminal execution evidence is unavailable, the auxiliary
outcome remains ERROR, affected eligible drives appear in
`coverage.unconfirmed`, and their activity rows carry
`execution_disposition: unconfirmed`. Assigned and measured auxiliary values
are null in those rows. The per-drive temperature assessment remains usable;
its Thermal Assist exercised field is null when execution is unconfirmed.
Confirmed nonexecution continues to use NOT_RUN. Kernel device activity
does not establish authenticated auxiliary execution or cleanup.

## Historical physical evidence

The bounded integrated functional trial and earlier scoped physical milestones
remain accepted. The later mounted-drive completed-work pair remains diagnostic.
The representative reciprocal screen can run when a supported target and
repeatable baselines are available. The strict heating pilot can proceed
independently when its own prerequisites are met.

## Dedicated bench HDD functional qualification

Accepted on December 4, 2026 at production checkpoint
`ddf3b586d9beedf2adc9d4b0d068534b38d581c3`. The dedicated Bazzite bench
completed one 90-second Thermal Assist-only stage on the unmounted
WL2000GSA6472E-1, serial `B9G50G9F`, WWN `0x5000cca222c24796`. Shared
read-only work used 25% of the provisional HDD rate policy, yielding 7 IOPS,
458,752 B/s, 64 KiB reads and QD1 with matching aggregate caps. The worker
completed its 87-second allocation after stage startup. Fio recorded
609 reads and 39,911,424 bytes in 87.001 seconds. Independent whole-device
counters agreed, with zero observed writes, discards or flushes. Required
monitoring recorded 38°C throughout against the 40°C warning and 45°C stop.
Admission revocation, worker reaping and canonical CLEAN recovery were
confirmed. The shared access contract and reduced worker window account for
the auxiliary `COMPLETED_WITH_WARNINGS` result.

The bench-local supervisor completed the campaign across SSH status timeouts.
This acceptance covers the selected HDD, bench, access mode and bounded
rate. The earlier interrupted run remains `STOPPED` and retains its
cancellation evidence. Heating effectiveness, completed-work interference,
sustained operation, and storage integrity remain open.

## Matched HDD heating screens

Four preliminary screens on B9G50G9F at the pinned `ddf3b58` checkpoint
established the achieved rate for each existing intensity. Each used 64 KiB
random reads, QD1, matched monitored idle, worker-aligned analysis and cooling.
The HDD reports in 1°C steps. Intake ambient was unavailable.

| Intensity | Achieved IOPS | Fio time | Reads | Matched terminal-window rise |
| --- | ---: | ---: | ---: | ---: |
| 25% | 7.000 | 602.001 s | 4,214 | −0.32°C |
| 50% | 15.000 | 602.001 s | 9,030 | +0.78°C |
| 75% | 22.000 | 602.001 s | 13,244 | +1.32°C |
| 100% | 30.000 | 602.001 s | 18,060 | +2.00°C |

The December 7 combined 75% → 100% campaign passed both arms and completed
with canonical CLEAN and confirmed cleanup. Both matched idle windows held
40°C. The active arms peaked at 42°C, below the experimental 45°C warning
and 50°C stop. At the end of 300 seconds of cooling the HDD was at 40°C
after the 75% arm and 41°C after the 100% arm. Independent whole-device
bytes agreed exactly with authenticated fio bytes in both arms. Observer
replay confirmed the heating windows, and authenticated terminal replay
confirmed committed admission, revocation, zero worker mutations or I/O
errors, and no outstanding descriptors. The original evidence archive
has SHA-256 `5caf00f49e78bb6ca5a1f9efa93a5f2fa160f6c8463da5b7d436e5c9f327e88c`.

The 75% and 100% screens showed modest warming above one sensor step. Both
fell short of the 3°C pilot usefulness floor. The difference between those
arms is smaller than one sensor step, so repeatable separation by intensity
remains open. Whole-device busy time over the respective worker intervals
was approximately 30% and 41%, with a mean read request interval around
13.7 ms in both. These support evaluating a bounded higher read rate or a
transfer-oriented contrast after review. They do not establish heating
effectiveness across media, negligible interference, or storage integrity.

## Report planned and measured rates separately

The configured percentage selects a fraction of the provisional class ceilings
after accounting for read size. The planner floors to whole IOPS. It rejects a
positive sub-IOPS request without rounding it up. It applies explicit per-drive
overrides and checks aggregate IOPS, bandwidth, memory and descriptor limits
against the resolved plan. A percentage is an input to workload planning.
It does not represent device utilization, achieved throughput or expected
temperature rise.

Use final completed fio reads and bytes divided by the recorded fio read
runtime to calculate achieved IOPS and throughput. Process lifetime includes
startup and shutdown. Whole-device counters also include unrelated storage
activity and observe block-layer requests. Both are useful observations with
different scopes. Reports now display the authorized planned rate and achieved
fio rate separately. Terminal validation checks supplied achieved rates
against the final counters and runtime. Historical records with only an active
interval can still be read. Internally consistent results below the planned
rate remain visible for calibration and investigation.

The retained worker record can also include fio's completion latency mean,
95th and 99th percentiles, and depth distribution. The latency sample count
must agree with the completed reads. Fio's histogram values are approximate.
Its depth distribution describes work at fio, while Linux block-layer time
and backlog describe the whole device. Missing optional diagnostics stay
unavailable and do not decide admission, a stop, or a primary verdict.

At 64 KiB the historical pilot policy resolves these illustrative inputs as
follows. These values are planning references with no authorization for a run.

| Media class | 25% IOPS / MiB/s | 50% IOPS / MiB/s |
| --- | ---: | ---: |
| HDD | 7 / 0.4375 | 15 / 0.9375 |
| SATA/SAS SSD | 32 / 2 | 64 / 4 |
| Supported NVMe | 64 / 4 | 128 / 8 |

## Order of remaining physical work

### Two-target software qualification

The December 7 sealed native-systemd guest exercised an unmodified data-drive
admission policy against private HDD and NVMe images. The resolved rates were
15 and 7 IOPS with 64 KiB reads and one outstanding I/O per worker. Reducing
either aggregate limit independently blocked both selected targets. The normal
fixture arm recorded approximately 35 seconds of overlapping guarded I/O.
In a second arm a synthetic 51°C NVMe reading triggered the configured 50°C
stop. The HDD continued for more than 30 seconds after the NVMe exited and
the primary fixture verdict stayed independent. Both arms confirmed revocation,
worker and descriptor cleanup, and CLEAN recovery on transient systemd.
This fixture used synthetic temperature and primary inputs. It establishes
software behavior, while the bench must still demonstrate simultaneous
physical activity, policy observations under measured conditions, and sustained
workload interference.

### Physical execution

1. Qualify a controlled non-system internal data target on supported Linux
   with checkout, build, results, observer output and protected runtime and
   recovery on non-target storage. Record device location, identity, firmware,
   airflow and sensor set. A spare partition on a busy namespace shares its
   physical backing. Keep the established access and eligibility rules for
   each media class, including the inactive-HDD restriction for exclusive
   access and required monitoring for experimental shared read-only access.
   The representative mounted-drive screen and the strict work may use
   different targets. Record each scope independently.
2. Compare an equal monitored-idle sham with one separately approved 8 IOPS
   heating exposure using the existing observer and protected executor.
   Retain stable pre-arm intervals, contemporaneous ambient readings, a
   worker-aligned fixed terminal window, and cooling observations. Use
   the strict background checks. Treat uncertain sensor coverage, a
   continuing temperature rise, or missing recovery observations as open
   evidence. Reuse the accepted guard and cleanup evidence. A longer
   exposure still requires explicit approval.
3. Approve compatible characterization points together with explicit
   conditional progression. For the next bench scope, review one private
   40 IOPS HDD point and the 64 and 256 IOPS NVMe points within production
   limits. Use 64 KiB and QD1 with matching budget caps, fresh idle/active
   matching, required monitoring and confirmed cleanup between arms. Use
   measured latency, achieved depth and read-only activity to decide
   whether a separately qualified transfer-oriented contrast is worthwhile.
   The 3°C pilot target helps prioritize heating work. It is not a release
   threshold or a substitute for repeatability and ambient controls.
4. Qualify sustained operation at the lowest informative rate first.
   Compare early, middle and terminal fixed windows for thermal drift,
   authenticated final worker rate, monitor coverage, observer/SSE2/RAM
   overhead where measured, resource growth and terminal cleanup. The
   protected monitor continues its frequent checks during longer runs.
   Persisted progress can be less frequent on long runs, so use the
   independent observer when the acceptance analysis calls for denser
   coverage. Observer device counters cannot establish per-worker pacing.
   Increase duration in separately approved steps with declared stopping
   conditions and cooling time.
5. The first sustained two-target check can combine resolved HDD and
   low-rate NVMe activity with reciprocal native CPU/RAM arms. Its NVMe
   point establishes simultaneous execution only. Broader media and
   higher-rate characterization can proceed independently. Reconcile each
   authorized rate and the aggregate, staggered start times, coverage
   and worker budgets, resource pressure, independent temperature stops,
   descriptor reaping and durable recovery. Software budget tests can
   exercise large synthetic sets. They establish arithmetic and denials,
   without establishing physical concurrency or thermal scaling.
6. Keep transient system-drive qualification on a separately authorized
   disposable system. Requalify the actual temporary-identity boundary,
   target and co-location proof, root topology and any separately approved
   swap case, the post-exec confidentiality witness, admission revocation,
   cleanup and interruption-to-ARMED recovery. Reuse prior fixture evidence
   for its original scope. It cannot authorize selected-root physical
   access through the transient data provider.

Retain ordinary startup authorization and one informed run confirmation for any
future physical procedure. Preserve the original evidence and stop for review
when the measured environment cannot support the requested comparison.
