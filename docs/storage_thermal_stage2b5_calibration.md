# Stage 2B-5 calibration and qualification sequence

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

At 64 KiB the current software policy resolves these illustrative inputs as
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
