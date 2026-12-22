# Thermal Assist on-demand execution boundary

LVS prepares and starts a short-lived, protected systemd helper only when a
configured stage needs Thermal Assist. The ordinary managed `.venv` setup,
startup authorization and **Review and run** are the operator workflow.
Previously qualified deployments and recovery evidence remain historical records.

## Inspection versus execution

Profile display, editing and shared preflight never call an interactive privilege
callback. Thermal Assist inspection reads only local trusted-endpoint metadata:
no sudo, RPC, temperature probe, bootstrap load, subprocess or host write. A socket
is only a preparation candidate, not proof of a live/compatible service, eligible
device or execution authority. Its result is `DEFERRED` with
`inspection_only=true`, `execution_ready=false`. An absent endpoint on a supported
native systemd host can be an on-demand startup candidate; an untrusted endpoint
remains unavailable. Timed Thermal Assist-only stages can reach confirmation with
a deferred candidate, but require real readiness before execution; genuinely empty
stages remain rejected.

The startup privilege prompt covers enhanced telemetry and the trusted
on-demand Thermal Assist helper. A successful grant stays in the running LVS
session when settings reload. **Review and run** reuses a valid grant or
offers foreground authorization when the grant is missing or its sudo
credentials have expired. A telemetry-only grant or an existing sudo
timestamp still requires explicit Thermal Assist consent. LVS displays the
exact observed fingerprint before consent and binds it to the fixed bootstrap
and preparation sources. A trusted extracted release or copied LVS directory can be used offline
with no Git metadata. When Git metadata is present, LVS verifies the scoped
association and clean tracked state. The fingerprint identifies the bytes.
The operator approves the source only after establishing trust in the release
or copy independently. With an enabled stage, both frontends use **Review and run** to verify the source again,
select a verified fio source and native toolchain, qualify the exact prepared
bytes and reuse session credentials noninteractively. Review shows the drives
that will run and the reasons for blocked or excluded drives. If coverage is
reduced, the technician can accept the displayed scope, retry preparation, or
return to setup. Changed source requires a new review of the exact bytes.
Changed platform tools still require renewed preparation under the existing
tool and runtime verification rules. Inspection allows up to 180 seconds for
read-only topology, backend, and per-drive temperature checks. Drive
workloads remain inactive during review.

Before importing the protected snapshot, the privileged bootstrap verifies the
approved source fingerprint, exact prepared manifest, and every listed file. Full source, compiler, tool and file evidence is retained in
`build/thermal-on-demand/<snapshot>/bundle/` in `preparation.json`,
`manifest.json` and the associated checksum list. Run evidence retains the resulting readiness and
provenance, including the startup and run-review authorization disposition.
Preparation runs in the background in the TUI. Only an actual foreground sudo
prompt needs the terminal temporarily.

When a stage is blocked before I/O admission, the normal manifest, parsed JSON,
text and standalone HTML retain its BLOCKED / NOT_RUN / not_admitted disposition.
There is no worker report to publish through the protected launcher. For stages
with genuine fio evidence, the same reports keep per-drive final active
duration, read count and bytes, assigned rates, achieved rates and stop reasons.
Activity fields remain unavailable wherever evidence is absent. These fio totals
describe Thermal Assist reads. Total physical-device I/O and kernel busy time
are separate measurements.

LVS uses qualified, trusted `/usr/bin/fio` if it reports 3.42. If it is absent
or reports an older or newer version, LVS builds the [pinned bundled fio
source](../third_party/fio/README.md) privately with the OS compiler, native build
prerequisites and GNU make. Both paths work offline and retain the 3.42 behavior
family and block/psync, kernel policy and post-exec confidentiality proofs.
Storage Benchmark's system fio selection stays independent. A cache left by
the old installer supplies no authority. The current session reuses its verified
bundle after rechecking the manifest and input identities. A corrupt candidate
can be rebuilt from those inputs. A new session qualifies its own candidate.
**Dependency Check** and **Check system readiness** in setup report the detected preparation path.
They leave compilation, complete build qualification and helper startup to
**Review and run**. The OS administrator supplies any missing native toolchain.

Only this confirmed phase performs the existing authoritative runtime readiness
and verified native-bootstrap loading. Preparation is bound to the effective
Thermal Assist configuration and duration, consumed once when execution starts,
and transferred to the executor's scoped context. Changed configuration, missing
preparation or inspection-only plans cannot authorize a stage session. Server-side
identity, source, configuration, native admission and recovery checks are retained.
Existing run-local storage/system authorizations and bounded unmonitored consent
remain mandatory; sudo readiness is not a substitute for any of them.

Unavailable/declined auxiliary preparation is reported as blocked/NOT_RUN and
cannot introduce primary commands or change primary verdicts. A Thermal Assist-only
stage with no executable activity remains unavailable rather than pretending to
have run. Background service execution checks enhanced-telemetry sudo readiness
noninteractively; it cannot request authentication inside a timed stage or the TUI
worker.

## Access modes and final preparation review

The stage workload screen has one **Storage Thermal Assist…** entry in both
CLI and TUI. In O / Stage Overrides these edits affect only the pending run;
saved-profile editing remains unsaved until the existing Save/Save As action.
No standard profiles, labels or menu descriptions are rewritten.

The normal screen contains:

- **Enabled**: Off, or On — recommended data setup. Explicitly selecting On
  opts into the existing experimental shared data provider, automatic aggregate
  budgets and required monitoring. The current effective provider is displayed.
- **Drives**: internal data groups or **Choose physical drives…**. The picker
  shows device node where known, model, capacity and system/data/unknown status.
  It uses passive metadata. Run overrides can request one positively identified
  system drive, including when the passive picker cannot read PID 1's mount
  namespace. Privileged readiness must confirm topology and identity. Saved
  settings carry configuration only.
- **Intensity (%)**: the ordinary-drive percentage policy, 0–100. Changing this
  returns from custom rates to percentage mode. For monitored shared data
  drives at 64 KiB/QD1, 50% assigns 40 IOPS (HDD), 1,024 IOPS (SATA/SAS SSD),
  or 2,048 IOPS (NVMe SSD). Higher percentages share the same provisional
  ceiling. This setting expresses requested activity. The 25% system-drive
  setting keeps its prior absolute rates. See the
  [rate policy and calibration limits](storage_thermal_stage2b5_calibration.md#provisional-moderate-use-production-policy).
- **System drive access**: excluded by default. In a pending run, the physical
  picker can allow shared reads alongside co-located LVS records and verified
  disk-backed swap on one system drive. **Review and run** shows the exact
  target and swap sources. Existing paging continues normally. Unresolved
  ownership or unsupported swap backing blocks readiness.
- **Temperature protection**: Required by default. On authorized run review, LVS
  offers one acknowledgment that lists the affected physical drives, limits and
  stages if telemetry is genuinely unavailable. Declining keeps eligible monitored
  coverage and primary validation. Approval is scoped to the pending run.
- **Emergency stop temperature**: The configurable LVS warning and stop
  defaults are 50°C and 70°C for shared HDDs, 60°C and 90°C for shared
  SATA/SAS SSDs, and 70°C and 90°C for NVMe. A warning reports elevated
  temperature while work continues. The emergency stop prevents admission
  or terminates the running Thermal Assist workload. Review shows each
  drive's effective stop, which uses the hottest associated sensor at
  admission and during execution. Use lower overrides where appropriate for
  the manufacturer's operating limits and the current conditions. Exclusive
  HDD access requires an explicit stop. Firmware thresholds remain
  diagnostic, and hardware-native protections remain active. Complete associated
  native hwmon readings take precedence. On supported ATA, SAS and NVMe devices,
  a trusted `smartctl` from `smartmontools` can supply temperature when native
  channels are absent. LVS validates identity and sample age, bounds command time,
  and records the source, hottest measurement and any reported firmware limits.
  Query/identity failures and loss of established monitoring stop the affected
  auxiliary workload. [smartctl manual](https://github.com/smartmontools/smartmontools/blob/main/src/smartctl.8.in)
- **Advanced…**: explicit provider, automatic/manual aggregate budgets, custom
  per-drive IOPS and MiB/s, read size in KiB, optional temperature warning and
  individual percentage overrides. Optional rates accept `auto`, temperature
  settings accept `unset`, and percentage overrides accept `default`.
  Choose individual drives before adding overrides; saved overrides can be cleared.
  Switching to Manual prompts for both caps together. Automatic budgets and
  percentage mode hide inactive rate fields. Custom mode starts at 1 IOPS
  until edited. Every edit is validated transactionally, including threshold order.

Profiles without an access setting retain the legacy `exclusive` default:
inactive physical SATA/SAS HDDs only, excluding mounted drives, SSDs and NVMe.
The eight designated production profiles explicitly request shared read-only
access, automatic aggregate budgets and required monitoring in all 53 stages.
They retain automatic internal data selection, 50% data intensity and 25%
system intensity. The guided On action explicitly
selects `shared_readonly_opt_in`, supporting qualified internal data HDD/SSD/NVMe,
mounted or unmounted. It does not add any eligibility or silently fall back to a
weaker method. Filesystem names do not select a provider. Qualified Linux md,
linear LVM and imported ZFS may share the same physical provider. Ambiguous
ownership, external devices and unsupported layouts have explicit exclusions.
Authoritative readiness uses bounded read-only superblock probes on selected
endpoints to exclude unmounted multi-device Btrfs, including missing peers.
An NVMe controller enumeration failure is target-local when host ancestry
resolves. See [storage compatibility and exclusions](storage_thermal_shared_data.md#filesystem-and-attachment-compatibility).
Automatic mixed-provider selection/global legacy-default promotion is not implemented.
Shared automatic groups request data drives by default. In **Run Setup →
Thermal Assist system drive** (I), choose one identified system drive and
explicitly allow shared reads and co-located LVS records for this run. Run Setup
shows inclusion or exclusion and the number of enabled shared stages covered.
The request adds the named system drive to the existing data selection
in every currently enabled shared Thermal Assist stage. For a stage enabled
later, reapply the run-wide choice or configure that stage individually.
**Review and run** still requires privileged eligibility and final confirmation
of the effective scope. Unknown system status and blocked requested data drives
remain visible as coverage exclusions. Saved profiles and setup history do not
carry this authorization.
Reapplying the current enabled state, provider or drive group preserves the
request. Changing a setting that clears system authorization displays a notice
on the affected stage. A changed effective plan still requires final review.

The run-wide picker and combined system/data planning are software-verified.
The accepted physical system-drive witness exercised one drive and kept the
other connected drives unselected. The earlier mixed-media physical evidence
covers data drives.

`budget_mode=automatic` is saved profile intent, **not** a new privileged protocol
field or an execution authorization. Before authorized preparation it uses
non-executable probe caps (1 IOPS / 1 B/s). After the existing source/privilege
approval, authoritative readiness identifies qualified monitored physical data
targets. The client sums their exact established `pilot_rate` results with no
capacity/model proxies or new ceilings, then performs the normal authoritative
readiness pass again with explicit numeric aggregate limits. Duplicate or
contradictory rate evidence is rejected. Reviewed unmonitored coverage uses the
same calculation once the operator acknowledges the pending run. The existing
privileged provider revalidates all limits, topology, recovery and admission.
No qualified targets means blocked auxiliary execution, never an uncapped fallback.
The resolved limits live only in the one-use effective preparation and its evidence;
saving/reloading a profile requires fresh resolution. A changed effective schedule
cannot reuse the receipt. Numeric caps are retained in diagnostic evidence.
These workload caps do not bound all initialization, kernel or application traffic.

The standalone expert menu also uses human drive descriptions, KiB and MiB/s
prompts and displays the current access contract. Its command-line JSON format
remains available for automation; it is not the normal profile-editing workflow.
Its existing explicit manual caps and start confirmation remain required.

The existing **Review and run** displays authoritative coverage after effective
stage overrides, before heatsoak or primary timers. It identifies ready drives,
unavailable requested coverage or preparation failure. Review shows planned
coverage, and the run's diagnostic artifacts retain the exact rates and readiness.
Use the same run action again to start with the reviewed coverage. Existing
exceptional consent requirements, final admission and revalidation still apply.
Use the arrow keys and Enter to select an action, or Escape to return.

The review uses the authoritative plan to determine whether Start is available.
A blocked Thermal Assist-only plan cannot enter heatsoak. A mixed configuration
can proceed with its runnable primary stages, subject to the profile's existing
stage-completeness policy. The executor checks the plan before heatsoak, and the
run and storage supervisor revalidate at launch. Unexpected exceptions produce
a short message and a diagnostic report when results storage is available.

To review without launching a workload, return from the review using the usual
CLI Back or TUI Escape. The next review obtains fresh preparation. Readiness may
observe temperatures and topology and qualify the backend using disposable
regular files.

Returning, EOF, interruption or review failure discards the one-use receipt and
closes this run's transient liveness hold. Unexpected preparation failures also
release an acquired hold. This is not a cleanup certificate or permission to
write CLEAN: the existing service waits for quiescence and canonical recovery
safety, respects other clients, and performs its existing idle shutdown. No
permanent unit, account or installed executable tree is introduced.

## Implemented transport

The foreground boundary now supports the separately qualified temporary data-drive
runtime described in [the transient runtime contract](storage_thermal_transient_runtime.md).
Its explicit source approval, private dynamic identity reservation and transient
supervision do not install or boot-enable a permanent service. Existing installations
remain untouched and conflicting ownership is refused. Native system-drive
selection is qualified within the Bazzite Samsung scope in the
[release notes](release_notes_v0.5.4-alpha.md). The transient provider requires
one explicitly selected system drive with required temperature monitoring
and verified ancestry, including any authorized conventional disk-backed swap.

The boundary itself performs no installation or automatic migration. Legacy-service
handoff requires its separate explicit approval, preserving canonical recovery,
previous deployments and evidence. Physical use is separately authorized.

## Drive temperatures in ordinary runs

Ordinary runs sample identifiable physical drives independently of Thermal
Assist eligibility. The drive view includes unexercised drives and uses
whole-device identity and discoverable attachment information. Complete hwmon
takes precedence. The paced SMART reader can fill in measurements when
native sensors are absent or incomplete. SMART access uses existing enhanced
telemetry authorization when the device requires elevated access. The
collector uses noninteractive access and runs its probes outside the primary
timed path. A timeout allows one early asynchronous retry per consecutive timeout
sequence. Successful readings and repeat failures retain the normal polling cadence. During admitted Thermal Assist activity it can consume the
auxiliary supervisor's SMART observations for the affected drives. The
supervisor keeps its own authoritative monitoring and stop decisions.

Stage reports use trimmed analysis windows and observation timestamps.
Raw CSV retains temperature, source, status and sample time. Status codes
are 0 unavailable, 1 available, 2 cached, 3 stale, 4 query failed, 5 identity
mismatch, 6 pending and 7 incomplete associated channels. Source codes are 1 hwmon, 2 SMART and 3 both. Cached
observations contribute coverage where they remain usable and count once in
statistics for their original stage window. The parsed, text and HTML reports
identify per-drive results, temperatures, coverage and which drives Thermal
Assist exercised. Missing telemetry is unassessed.

The default limits are 50/70°C for HDDs, 60/90°C for SATA/SAS SSDs and 70/90°C
for NVMe. Set per-drive overrides in global settings under
`drive_temperature_overrides`, keyed by the reported physical drive identity.
For example, `{"wwn:naa.example": {"warning_c": 45, "stop_c": 55}}` lowers the
ordinary validation limits for that drive. Use the actual reported identity.
These settings are local to each host. Thermal Assist stage temperature
overrides still govern the worker's own safety policy. An ordinary emergency
temperature on a selected drive also ends auxiliary admission. The system
thermal result records an error at the emergency limit, with whole-run
interruption governed by the existing fail-threshold setting. Worker
execution evidence remains independent. Firmware-reported values remain
diagnostic.

## Portable deployment and production confirmation

Copy the complete committed LVS source tree for the deployment revision,
including `third_party/fio/`. The copy can omit `.git`. Prepare a local Python
environment with `./setup.sh`, using `--wheelhouse PATH` for offline setup.
Keep each destination's local settings, results, credentials and recovery state
on that system. Use the normal CLI or TUI startup grant and **Review and run**
for the intended production profile.

Physical confirmation of Git-less Thermal Assist is pending real-world
production testing. Normal validation runs replace the dedicated confirmation.
Collect evidence of committed admission, nonzero fio reads, active duration,
assigned and achieved rates, temperature and provider, and orderly cleanup.
The previously published storage qualification retains its recorded scope.
