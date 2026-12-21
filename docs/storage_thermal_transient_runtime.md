# On-demand Thermal Assist data runtime

This experimental path reuses normal LVS, its repository-managed `.venv`, the
foreground `RunLaunchCoordinator.prepare_execution()` boundary, and the accepted
protected service/guard/fio engine. It creates no permanent LVS unit, boot
activation, installed executable tree or static worker account. It does not
migrate an existing installation automatically.

## Authorization and source approval

Passive profile inspection reads endpoint and native-systemd/tool metadata only.
An absent endpoint can be a startup candidate, not proof of eligibility. Unsafe
existing endpoints remain blocked. There is no sudo, service activation,
subprocess, temperature probe or bootstrap loading during this inspection.

The existing startup authorization names enhanced telemetry and read-only Thermal
Assist. The existing privilege manager records this consent separately from
telemetry-only permission and binds the source fingerprint displayed before
consent, the stager, and the two out-of-scope preparation scripts. Git-less
copies use the same byte verification and operator authorization. A verified
Git association is recorded when a clean local checkout provides it. Trust in
the release or copy comes from the operator's independent approval, separate from
the observed fingerprint and any local Git association. Review and run rechecks
the approved identities after effective overrides, binds the
qualified fio source and native toolchain identities, and automatically prepares
the runtime using noninteractive sudo. The operator confirms the effective
coverage in the same review screen.
Fingerprints and build commands are retained in diagnostics. Qualified system
fio and the bundled-source fallback both work offline. CLI/TUI and primary
execution stay unprivileged.

**Trust boundary.** Startup consent covers the trusted LVS checkout and platform
toolchain. LVS resolves its native compiler and any system fio or GNU make
under `/usr/bin`, checks root ownership and safe modes on resolved paths and
ancestors, and records their hashes. Without qualified system fio LVS verifies
the digest of its [bundled upstream source](../third_party/fio/README.md), safely
extracts it in the private preparation workspace, and builds with a clean
environment. It records the build inputs, flags and exact binary identity.
The version gate and regular-file kernel and final-exec proofs still apply.
Tool paths on the operator's PATH and the legacy approval cache supply no authority.
Organizations with a separate signature or package trust policy must apply it
to the checkout and OS tools.

The fixed reviewed stager runs through isolated root-owned OS Python, with no
shell interpolation or arbitrary command option. It does not load or execute a
Python file at a user-writable repository path. It pins source entries with
`O_PATH`/`O_NOFOLLOW`, rejects nonregular files before opening them for data,
bounds paths/counts/bytes, and copies into a root-owned snapshot beneath
`/run/lvs-thermal-on-demand`. Every approved file digest and the exact v1 execution
source fingerprint are verified **before any snapshot code is imported**. Unknown
executable inventory is rejected. Only protected approved snapshot code then
starts the fixed service. The worker cannot replace the snapshot or tool paths.
Failed pre-start copies can remain root-protected beneath `/run` for diagnostics;
they are not installations or cleanup certificates and disappear on reboot.

The root service measures the actual protected tool files during authenticated
readiness inspection and checks them against the staged manifest. The frontend
compares the reported hashes and source to the approved candidate and binds
readiness to the held runtime generation. The protected fio copy is root-owned
and execute-only for the operator before the stager publishes snapshot traversal.
The client also verifies the launcher it loads.

The legacy `installed_runtime` wire/evidence field name is retained for contract
compatibility; `runtime_mode` identifies this transient provider. It does not mean
a permanent installation was made.

## Supervision and worker identity

On supported native systemd/unified-cgroup-v2 systems, two transient units are
used: a root supervisor and a process-free active identity reservation. The latter
uses `DynamicUser=yes`, a unique name, `Type=oneshot` and `RemainAfterExit=yes`.
No `/etc/passwd` or `/etc/group` entry is created. NSS dynamic identity support is
required; a missing or inconsistent reservation fails closed. The allocated
private UID/GID, source and tools are recorded by trusted root code. This is not
an assertion that the identity unit's filesystem sandbox covers the separate root
service's children: the workers' restrictions are the existing native guard and
post-exec confidentiality filter.

The root service keeps native-host namespace/peer checks, generation-bound IPC,
strict bounded configuration, descriptor-bound read-only/direct access, admission
v2, revocation, immutable ownership and required monitoring. Every worker drops
into the reserved non-root identity, clears groups/capabilities and establishes
locked post-exec nondumpability before receiving the target. No arbitrary fio
arguments, executable override, target-path fallback or writable workload is
introduced. One physical target remains one worker/budget/temperature association.

**Data drives are the default.** In the system-drive candidate, the existing
run review can authorize one individually selected, supported internal system
drive for shared read-only access. This requires explicit co-location consent,
the current peer and readiness generation, a verified temporary identity and
required temperature monitoring. Conventional disk-backed swap files and
partitions can share the selected drive when their ancestry and ownership
are verified and included in the same run review. Occupancy changes caused by
ordinary paging do not change the authorization. All existing topology,
media and transport checks continue to apply.
The earlier dedicated-identity evidence and the sealed selected-root fixtures
retain their recorded scopes. See the [test scope and remaining gates](storage_thermal_system_access.md#transient-selected-root-fixture).
No global core-dump/security policy is changed.

## Lifetime, evidence and recovery

A run holds an authenticated liveness connection through setup, primary execution
and terminal publication. The liveness connection follows the foreground
process lifetime, including profiles of 24 hours or longer. Stage admission
leases remain independently bounded; EOF or unexpected hold data releases the
hold, and the transient supervisor's idle retirement grace begins after its
last child has been reaped with confirmed group cleanup.
It conveys no admission or CLEAN authority. Cancellation,
heatsoak failure, metadata failure, normal return and process exit release it.
Escape cancels TUI preparation and Ctrl-C cancels synchronous CLI preparation.
Preparation checks cancellation before requesting startup and before issuing a
readiness receipt. Startup already in progress reaches a bounded ownership
handoff, after which a cancelled review releases any hold. Before submission of
the supervisor, the bootstrap can release a confirmed temporary identity after
checking its unit, cgroup, process credentials and the absence of a supervisor or
endpoint. Uncertain submission or cleanup retains the reservation. After
submission, cleanup belongs to ExecStopPost.
The protected runtime manifest records the systemd invocation ID of the
process-free DynamicUser reservation. Readiness, execution construction, and
cleanup verify that invocation, the unit properties, and the resolved UID/GID.
A re-created reservation with the same name and numbers cannot substitute for
the original invocation. System-drive authorization requires this verified
reservation and the independently verified post-exec confidentiality tools.
Active handler/worker ownership prevents idle shutdown. After 30 idle seconds,
with no owned handlers/groups and no canonical recovery blocker, the service exits.
A mapped client bootstrap can be reused after recreation only when its bytes
exactly match the new trusted bootstrap; source and protocol checks remain.

Transient `ExecStopPost` confirms cgroup quiescence and canonical recovery under
the existing never-unlinked anchor. Only then can it remove its protected snapshot
and queue release of the dynamic identity. The release is nonblocking because
systemd's stop ordering places it after root-service shutdown. Unconfirmed group
membership, persistence or ARMED retains protection, snapshot and identity; no
maintenance operation publishes CLEAN. Abrupt death can therefore leave an
intentional unresolved obligation requiring operator review.

The canonical `/var/lib/lvs-thermal` journal/anchor and root-owned session evidence
remain persistent across helper versions and frontend instances. Terminal evidence
is not deleted with `/run` code. Fresh-process recovery continues to block unresolved
ARMED. Missing/corrupt/orphan state never becomes CLEAN through startup or cleanup.
An approved manual read is a point-in-time observation. Inspect on the native host
with the units quiescent, validate root ownership and safe modes on the directory
chain, then read the fixed journal and anchor paths without following links. Check
their identity before and after the read and compare matching device/inode entries
in `/proc/locks`. Leave files and locks untouched. A subsequent launch must still
pass the canonical gate under its own lock.
Unclassified stale sockets are refused. A stale socket owned by the just-stopped
transient service is removed only after quiescence, CLEAN and kernel refusal of a
connection, with inode revalidation.

## Host artifact inventory

| Classification | Artifacts and ownership |
| --- | --- |
| Required persistent safety state | Root-owned `/var/lib/lvs-thermal`, the canonical `storage_thermal_recovery_required.json` journal and `.json.scope` anchor once established, and `install.lock` for startup and legacy maintenance serialization. Root-owned `integrated/<operator>/<session>` evidence survives teardown. A lock file's presence conveys no ownership or CLEAN certificate. |
| Automatically managed preparation or cache | Ordinary LVS checkout and managed `.venv`, and operator-owned `build/thermal-on-demand/<snapshot>/bundle`. A session can reuse its verified manifest and tool bytes. Stored snapshots and historical records survive session exit. |
| Temporary runtime resource | Root-owned `/run/lvs-thermal-on-demand` snapshot and `startup.lock`, `/run/lvs-thermal/<uid>.sock`, `lvs-thermal-demand-<uid>.service` and its cgroup and handlers, plus the `lvs-ta-<token>.service` reservation and its dynamic UID/GID. Unresolved obligations can retain resources for investigation. |
| Obsolete legacy installation | `lvs-thermal-<uid>.service` unit fragments or enablement links, deployments under `/opt/lvs-thermal` or its trusted OS alias, the installer-provisioned private `lvs-thermal-worker` account/group when present, and the old operator-owned `build/thermal-runtime` fio approval cache and bundles. The older transient variant used a manager-generated unit and could have no dedicated account or installation record. |
| Retained legacy safety and audit state | After explicit retirement, the persistent service mask, `installation-<uid>.json` tombstone and `retirements/` archive document that handoff. Keep them with the canonical journal and anchor. |
| Unnecessary permanent integration | Current LVS provisions no boot-enabled unit, permanent worker account or executable deployment, sudoers rule, periodic job or separate package updater. Trusted OS systemd/NSS, Python, sudo and native build tools remain platform prerequisites. GNU make is required for bundled fio preparation. |

Concurrent startups serialize. Existing matching helpers can serve bounded
concurrent clients; canonical admission still excludes competing owned workloads.
A busy, stale, incompatible or missing component is auxiliary unavailability,
not a primary CPU/GPU/RAM failure. All rate ceilings remain provisional and unchanged.

## Legacy conflict and qualification scope

A fresh host needs no installer record, legacy executable tree, unit, account or
group. When the current operator has an installer record, startup requires the
verified retired record. Loaded numeric legacy units must be inactive or failed
and installed unit entries under those names must be persistently masked.
Units owned by other operators also matter because recovery is global. Unknown
endpoints and pending or inconsistent records block startup. Startup leaves all
such artifacts alone. The separate [retirement contract](storage_thermal_legacy_retirement.md)
requires authoritative idle, cgroup and recovery inspection before any handoff.

Disposable writable-VM qualification uses a separate system/control volume and
mounted LUKS2/Btrfs data volumes backed by one emulated NVMe. Guarded data reads,
normal/canceled completion, repeated use, same-frontend helper recreation,
transient cleanup and abrupt-death ARMED refusal are genuine. Primary commands and
temperatures are synthetic; telemetry callbacks and elapsed time are real. Static
account databases and permanent unit paths are checked unchanged. Separate negative
proofs reject inconsistent source before importing hostile snapshot code, invalid
tool-version evidence, legacy ownership conflicts and unknown stale endpoints.
These are software proofs, not physical thermal, power-loss or scalability acceptance.

Ordinary data-drive physical screening through this transport still needs separate
approval. System-drive alternative-identity qualification, authorized legacy
migration, broader hardware/drive classes, calibration/percentage scaling and
multi-drive/definitive interference acceptance remain open. No earlier accepted
Samsung campaign needs to be repeated merely to validate this software change.

Systemd's [dynamic identity contract](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#DynamicUser=)
and [service lifetime/ordering](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html#RemainAfterExit=)
are dependencies, not substitutes for the recorded VM checks.

## Diskless first-use lifecycle fixture

On the Fedora x86-64 qualification environment, the managed LVS interpreter
can build the isolated candidate and launch native systemd in QEMU with no
disks, host mounts, shared directories or network:

```sh
.venv/bin/python -B -m smoke_tests.storage_thermal_systemd_vm --kernel /path/to/vmlinuz
.venv/bin/python -B -m smoke_tests.storage_thermal_systemd_vm --bundled-fio --kernel /path/to/vmlinuz
```

The host harness runs as the ordinary operator and uses trusted OS tools and
disposable regular files. It supplies Git metadata for the review source copy
while still hashing its actual bytes. The guest runs the production stager with
fixture operator credentials; CLI/TUI tests separately check consent, expiry
and cancellation. Guest tests cover native systemd startup and new generations,
NSS reservations, authenticated root measurement of execute-only fio, competing
ownership, synchronous failure rollback, idle and orderly cleanup, legacy
conflict and persistent mask handling, and simulated ARMED refusal. This fixture
does not establish real distro sudo policy, persistence across a guest power
loss, or storage-device acceptance.

A separate diskless Fedora-based fixture used a clean checkout of
`81ce6faacc30e430e59c7fafc91a3280912cef1e`, ordinary offline LVS setup, and
password-authenticated sudo with a terminal-scoped timestamp. The CLI and TUI
startup adapters each prompted once. Shared execution preparation reached
authoritative no-device readiness twice per authorized session. The TUI guest
reused the Python packages produced by ordinary setup. These checks cover the
published system-fio checkpoint. The bundled-fio fixture above covers the
private-build path separately.

The combined x86-64 diskless follow-up booted native systemd with no system fio
or previous Thermal Assist deployment. Ordinary offline setup created the
environment from a clean Git checkout with execution-source digest
`677817c92ce6d873ae3c3276158c023015937d517fddeed3f3bebe5fa9908aae`.
The production CLI review loop and Textual TUI review worker each built the
private candidate after one real run-startup sudo password. The second review
in each session reused the verified bundle. The root peer measured the
execute-only fio and returned authoritative no-device readiness. Review
cancellation and idle cleanup left no transient endpoint, snapshot or identity.
The guest's account and sudoers files were unchanged. One preliminary guest
image lacked standard C linker inputs; the complete guest toolchain resolved
that fixture failure. Physical admission remains a separate qualification.

## Historical software validation

The qualified execution source contains 400 files with fingerprint
`d5ddddc341e21bbe4bc821bf8af00d82814d5fa5442580f923ba4a5c567fd723`.
The final full smoke run passed 513 checks, including the existing evidence matrix,
native read-only/post-exec checks, ownership and revocation regressions. Four new
focused groups cover passive candidates, explicit source approval despite cached
sudo, fixed startup commands, sealed research clients and run-hold cleanup.

On the final source, the VM's configured 35-second normal stage lasted 35.082
seconds, with 208 guarded reads / 13,631,488 bytes in 26 seconds of actual fio
activity at 8 IOPS. Its STOPPED classification truthfully reports the shortened
auxiliary window. The cancellation case completed 27 reads over 3.375 seconds of
fio activity, with confirmed cleanup. Both had zero worker mutations/errors and
verified guard/provenance. After deliberate supervisor death during reads, the
synthetic primary continued for 35.122 seconds with 169 genuine telemetry
callbacks; the auxiliary outcome was ERROR with unconfirmed cleanup. Fresh
inspection of the durable system-volume journal found ARMED and restart refused.
The private identity and protected runtime remained retained.

A separate concurrent-client check completed 210 guarded reads while a second
unprivileged LVS execution-preparation client was blocked by the active canonical
owner. The original helper PID was preserved; final durable state was CLEAN and
idle cleanup succeeded. Static account databases were unchanged throughout.

Serial Base64/gzip exports for these final VM runs were corrupted and were not
accepted as evidence. Valid records were recovered read-only from the stopped
private regular-file ext4 images using `debugfs`, without mounting or host block
device access. Image/extracted-file SHA-256 manifests and independent durable
journal reconciliation accompany those recovered records. The production VM
verifier passed on both recovered result sets. Raw images and the failed serial
exports remain retained; no conclusions rely on the damaged archives.

The subsequent [explicit legacy retirement tool](storage_thermal_legacy_retirement.md)
provides a recovery-gated, reversible handoff for recognized routine installations.
Startup shares `install.lock` serialization and accepts only a completed protected
retirement transaction with the old unit persistently masked. It does not migrate
or stop an installation itself. Legacy metadata, account and tree remain retained.

## Protected-tool regression

The diskless QEMU regression exercises real root and unprivileged guest
identities and the authenticated Unix socket. It uses an existing x86-64 kernel,
builds a temporary initramfs, and attaches no drives or network. Hardware
readiness and systemd lifecycle tests have their own fixtures and gates.

```sh
.venv/bin/python -B smoke_tests/storage_thermal_permissions_vm.py --kernel /path/to/vmlinuz --baseline b4c5c88
```
