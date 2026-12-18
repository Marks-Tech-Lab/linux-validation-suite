# Shared read-only Thermal Assist for internal drives

Eight production profiles use shared read-only Thermal Assist across 53 stages.
They select eligible internal data drives automatically and allow explicit
run-local system-drive authorization. Other profiles keep their configured
access provider. The legacy exclusive inactive-HDD path retains its mutation stops.

## Explicit contract and status

`access_mode="shared_readonly_opt_in"` uses the same fixed guarded physical reads
in standalone and profile execution. Shared mode requires aggregate IOPS and
byte/s budgets. Monitoring is the default. An operator can acknowledge genuinely
unavailable telemetry for exact eligible drives and bounded stages at run review.

The previous [raw-access NO-GO](storage_thermal_active_access_research.md) and
[existing-file NO-GO](storage_thermal_file_access_research.md) remain historical
results under their original contracts. The raw observations demonstrate kernel
writeback, waiting and initialization activity; they do not demonstrate direct
workload data mutation or corruption. The following relaxation is explicit:

| Activity | Shared contract |
| --- | --- |
| fio write/trim/discard, initialization/formatting, flush/cache-control requests | Prohibited; fixed read-only job, descriptor flags and native restrictions remain authoritative |
| Kernel persistence of already dirty whole-device data | May be induced, accelerated or waited upon; not represented as a new application data write |
| Normal filesystem/application writes | Allowed concurrent OS activity; device-wide counters are observations, not attribution to fio |
| Executable/library/provenance and open/close initialization I/O | Included in the footprint; outside fio workload pacing, not hidden warmup or guaranteed zero |
| Performance interference | Must be measured; read success does not establish acceptable interference |
| Submitted I/O that completes late or cannot promptly be interrupted | Possible; finite submission/runtime intent does not guarantee kernel return; bounded supervision and unresolved-cleanup recovery remain required |

**Limits are per-drive and aggregate LVS fio-request budgets, not hard caps on
all device I/O, other applications, kernel writeback or initialization.** Startup
is staggered by one second in shared mode. Resource/FD safety reserves remain
independent from device-class rate ceilings. No CPU reservation is added.
Shared completion is always WARN / COMPLETED_WITH_WARNINGS, even when all intended
reads complete. The scoped data and system-drive witnesses are archived with
v0.5.4-alpha. The enterprise witness is tracked in the v0.5.5-alpha readiness notes.

## Implemented selection and remaining restrictions

| Target | Exclusive default | Explicit shared opt-in |
| --- | --- | --- |
| Independently identified inactive internal SATA/SAS HDD | Existing supported path | Software path available |
| Mounted internal SATA/SAS HDD data drive | Blocked | Software path available |
| Internal SATA/SAS SSD data drive, mounted/unmounted | Blocked | Software path available |
| Local PCIe NVMe SSD, one namespace/controller, data-only | Blocked | Software path available |
| Single-device conventional filesystem, including single-device Btrfs | Mounted excluded | Filesystem name alone does not exclude; physical mapping and membership must resolve |
| Root/boot/system/swap drive | Blocked | Explicit experimental system authorization and co-location qualification; see [system contract](storage_thermal_system_access.md) |
| Linux software RAID, linear LVM, and imported ZFS | Blocked | Qualified physical members are eligible when the kernel and ZFS prove complete local ancestry and ownership |
| Multipath and multi-device Btrfs | Blocked | Excluded pending separate ownership and admission support |
| NVMe fabrics, multiple namespaces, virtual/controller RAID volume | Blocked | Blocked: local independent physical-drive budgeting not established |
| External/USB | Excluded | Still blocked; future explicit external opt-in is a roadmap requirement |
| Missing identity, permissions, direct-I/O capability or backend | Blocked | Blocked with exact reasons |
| Genuinely unavailable temperature telemetry | Explicit bounded acknowledgment | Explicit run-local acknowledgment after privileged discovery |

Conventional directly backed LUKS mappings are covered by the [encrypted-data qualification and deployment workflow](storage_thermal_encrypted_deployment.md).

System classification resolves essential OS mount ancestry and swap, not broad data-directory prefixes or just the
root mount. Known container/namespace visibility problems and unresolvable active
storage remain blockers. The existing SAS end-device proof is retained. NVMe must
have a real local PCIe controller ancestor and a single namespace; an nvme-shaped
name is insufficient. Multiple namespaces would otherwise independently consume
one physical device's budget. No capacity or model-name performance proxy is used.

Raw physical descriptors identify the actual disk/namespace. Logical-filesystem
traffic is never presented as proven physical-member activity. The resolver uses
existing mount/Btrfs/sysfs topology; it does not scan personal files or write
workload data. Reading a selected physical device still requires operator
permission to read its contents; contents are not retained in reports.

### Filesystem and attachment compatibility

The fixture-verified path accepts an eligible blank or initialized device,
partitioned or unpartitioned, and formatted or unformatted. The guarded
workload addresses the whole block endpoint with direct read-only I/O. No
partition table, filesystem creation, mount, or filesystem writes on the
target are required. An uninitialized device still needs an addressable block
endpoint with valid geometry. Shared mode supports mounted conventional
single-device filesystems, including ext4, XFS, NTFS3 and single-device Btrfs,
and qualified one-to-one LUKS mappings. LVS logs and recovery records use a
separate control filesystem or the explicitly authorized system-drive
co-location path.

Classification follows the kernel's transport and media evidence. M.2 SATA,
PCIe AHCI SSDs and drives on PCIe SATA controllers qualify through direct
ATA ancestry. SAS HBAs must expose a direct addressed end device. Local PCIe
NVMe uses the single-namespace controller path across supported M.2, U.2 and
add-in-card devices. These are fixture and software-path findings. Actual
eligibility also requires stable identity and direct I/O. A connector, adapter label or SSD form factor does
not select the temperature policy.

Before readiness accepts a selected endpoint, LVS reads only the standard
conventional Btrfs superblock locations from that disk, its exposed
partitions, and qualified open LUKS, md and LVM endpoints. These bounded read-only
metadata probes can wake a drive and do not contribute to the guarded
workload counts. The passive drive picker performs no such reads. A
superblock that declares additional members blocks that physical drive
even if its peers are absent and the filesystem has never been mounted.
Unavailable, damaged or conflicting membership evidence is also
ineligible. Zoned layouts and recognized unopened LUKS containers lack
membership proof. The check does not mount a filesystem, register a
Btrfs device, or retain superblock contents. [Btrfs on-disk format](https://btrfs.readthedocs.io/en/stable/dev/On-disk-format.html)

### Linux software RAID, LVM and ZFS

- Linux md uses reciprocal kernel membership, known native metadata and complete
  member roles. Redundant arrays must be healthy and idle. Unmounted assembled
  arrays use the same proof. Recognized inactive members and external metadata
  formats are excluded. [Linux md sysfs](https://docs.kernel.org/admin-guide/md.html)
- LVM uses reciprocal kernel ancestry and live, key-free device-mapper status
  for active linear mappings. Unmounted active mappings use the same proof.
  Thin, cache, snapshot and device-mapper RAID targets remain excluded.
  Linear segments and supported nested holders contribute to the same ancestry
  proof.
- OpenZFS uses structured status, imported pool names from the running kernel,
  and matching device label GUIDs. Mounted and unmounted imported datasets use
  the same pool ownership proof. Members of unhealthy pools or pools
  undergoing maintenance are excluded. An imported pool whose
  physical ancestry cannot be resolved blocks host admission.
  [OpenZFS status](https://openzfs.github.io/openzfs-docs/man/v2.4/8/zpool-status.8.html)

Inactive LVM PVs and locally inactive ZFS members may participate in monitored
shared read-only activity when the entire physical drive has no active
ownership. Privileged host discovery requires complete mount and swap ancestry,
empty physical holder relationships, matching device-mapper sysfs and
`/proc/partitions` inventories, reciprocal mapper dependencies, and the complete
imported ZFS pool set. A missing ZFS kstat tree requires evidence that ZFS is
not loaded. A candidate ZFS pool GUID or vdev GUID must be absent from the
imported inventory. Cached udev member identities must be unambiguous and
match direct low-level `blkid` labels during readiness and before opening the
physical descriptor. Ambiguous or unavailable labels fail closed.
[OpenZFS kernel statistics](https://openzfs.github.io/openzfs-docs/Basic%20Concepts/Operations/Troubleshooting.html)
and [blkid low-level probing](https://man7.org/linux/man-pages/man8/blkid.8.html).

The proof binds each member to its physical endpoint, kernel device number,
geometry and PV UUID or ZFS pool/vdev GUID. Multiple inactive LVM and ZFS
partitions on one disk still receive one physical worker. Any unqualified
member blocks that disk. Active holders, mount/swap ancestry, system-drive
restrictions, unsupported signatures and conflicting identities retain their
existing protections. The shared runtime rechecks kernel ownership and stable
member identity/geometry through the existing discovery and launch checks.
Raw label probes occur during readiness and before opening claims, while
periodic discovery uses the shared kernel inventory and udev association.
There is no activation, import, export, metadata modification or discovery of
pools available for import. Verified inactive describes the absence of current
local kernel ownership of the member. Neither whole-VG inactivity outside
the target nor a clean historical pool export or ownership on another host
is established by this proof.

The SE-CC-0004 December 17 production evidence shows `sdh1` (LVM),
`sdh2` (ZFS) and `sdi1` (ZFS) were not exercised. It lacks the new
member-label/geometry and cross-checked global ownership evidence needed to
qualify them retrospectively. The saved results remain unchanged; the new
path requires fresh authoritative readiness on deployment.

December 18 SE-CC-0004 inspection found an unrelated LVM mapping with a
dangling dependency link to a removed SAS endpoint. A wholly detached,
unheld LVM mapping can be isolated from the inactive-member ownership proof
only when repeated kernel `DM_TABLE_DEPS` queries establish its exact stable
dependency numbers and those numbers are absent from the current sysfs and
kernel partition inventories. The missing links and mapping generation are
recorded with the ownership evidence and revalidated. Mixed live and missing
dependencies, unresolved mounted or swap ancestry, unknown dependency numbers,
and changing inventories still block the proof. This query returns dependency
numbers without exposing device-mapper table parameters or encryption keys.
[Linux device-mapper dependency query](https://github.com/torvalds/linux/blob/master/drivers/md/dm-ioctl.c).

Live privileged readiness on SE-CC-0004 confirmed the detached `dm-0`
mapping still referenced absent device `8:97` (`sdg1`). The Mushkin SSD's
LVM and ZFS partitions and Toshiba SAS HDD's ZFS partition were verified
inactive. All four captured PL Validation stage configurations resolved
eight runnable physical drives, including the original six HDDs. Automatic
budgeting resolved 1,304 IOPS and 85,458,944 bytes/s. SMART temperatures for
the newly eligible drives were 34 °C and 27 °C respectively. No storage
configuration was changed and no workload was launched for this inspection.

Each eligible whole physical endpoint gets one worker and one drive budget.
A physical disk backing several partitions, arrays, volumes, or pools contributes
once. Read evidence identifies that physical endpoint. Qualification of logical
array or filesystem throughput requires a separate workload and attribution model.

### Future compatibility extensions

| Stack | New work required |
| --- | --- |
| Hardware RAID | Establish member identity, per-disk telemetry and provable I/O attribution through the controller. Existing guards can be reused for individually addressable, qualified members. |
| Additional md/LVM/ZFS layouts | Extend ownership proof for external md metadata, non-linear device-mapper targets, and ZFS layouts whose leaf endpoints cannot yet be established. Proven physical endpoints can reuse the guard. |
| Multi-device Btrfs | Add a qualified multi-device ownership and admission provider. Detection and exclusion already cover visible members of conventional unmounted and incomplete layouts. |
| Multi-namespace NVMe | Add controller-wide identity, shared rate and temperature budgets, and controller-level exclusion across namespaces. The guarded read workload can be reused after admission. |

Known unsupported devices are excluded individually when host ancestry is
resolved. An unreadable NVMe controller enumeration also blocks its target
only. Unknown mount, system or swap ancestry still blocks execution globally.

## Descriptor, ownership and evidence boundaries

The exclusive opener still uses O_RDONLY|O_DIRECT|O_EXCL|O_CLOEXEC|O_NOFOLLOW.
Only the explicitly selected shared path omits O_EXCL. Both validate physical
identity, size, sector alignment and descriptor flags before and after acquisition.
Shared readiness additionally binds the canonical device-node inode, rejecting
node replacement even when its WWN and device numbers appear unchanged.

Shared acquisition obtains nonblocking exclusive `flock` on the **canonical block
node's open file description**. It follows the descriptor through duplication,
exec and native transfer, and is released on final close. Independent cooperating
openers of that inode conflict; closing one duplicated descriptor does not release
all references. Failure to lock rejects acquisition. This is advisory cooperation,
not filesystem ownership, not a security boundary against root/noncooperating
programs, and not global coordination across independently created device aliases.
Use one LVS recovery scope/checkout per host; do not bypass an unresolved journal
by launching another checkout or alias. The lock does not certify cleanup or
replace the existing durable journal. See [Linux flock semantics](https://man7.org/linux/man-pages/man2/flock.2.html).

The native guard, fixed descriptor-bound psync randread, QD1, privilege drop,
capability/seccomp/ioctl restrictions, executable pinning and invalidate=0 remain
unchanged. Its block ABI checks O_RDONLY/O_DIRECT and geometry; it does not need
exclusive ownership to enforce those properties. Trusted fio remains required;
this is not a sandbox for hostile executables. No new native proof is asserted.
Standalone shared workers use the existing immutable OwnedProcess lifecycle;
profile workers retain the native v2 admission/lease and ownership registry.
A group-existence utility moved into that lifecycle module to avoid an import
cycle; its behavior is unchanged and its runner import remains compatible.

ARMED precedes workload claims/admission, failed or uncertain cleanup retains
recovery obligations, and no terminal summary can authorize CLEAN by assertion.
Cancellation, deadline/revocation and publication isolation reuse the accepted
stage implementation. Shared inventory and I/O stay in the auxiliary supervisor,
not the primary timed thread. Storage outcomes remain non-gating.

Device-wide writes, discards and flushes no longer automatically abort **shared**
workers. They are retained as background counters with explicitly nonexclusive
attribution. fio's own nonzero write/trim/flush/error evidence still fails the
workload. The exclusive provider retains its device-wide unexpected-mutation
stop. Counter resets/missing observations, identity changes, lost temperatures,
critical temperatures, memory pressure and I/O errors retain their existing stops.

## Invocation and run-local stage configuration

Only disposable-VM workloads are permitted by the integration fixture. Obtain separate approval
for the specific hardware and limits before using these commands on real drives.
Example configuration for one internal data drive. Replace the ID with the
approved drive. Null selects the configurable policy default for the media
class. Use lower settings where hardware requires them.

```json
{
  "access_mode": "shared_readonly_opt_in",
  "aggregate_iops_limit": 128,
  "aggregate_bps_limit": 8388608,
  "selection": "individual",
  "device_ids": ["wwn:REPLACE_WITH_APPROVED_DATA_DRIVE"],
  "intensity_percent": 50,
  "system_intensity_percent": 25,
  "duration_seconds": 60,
  "monitoring": "required",
  "temperature_limit_c": null
}
```

```sh
python3 lvs_storage_thermal_assist.py --config /approved/shared.json --check
python3 lvs_storage_thermal_assist.py --config /approved/shared.json \
  --fio /qualified/fio-3.42 --guard /accepted/storage_thermal_guard --plan
python3 lvs_storage_thermal_assist.py --config /approved/shared.json \
  --fio /qualified/fio-3.42 --guard /accepted/storage_thermal_guard \
  --output-root /approved/non-target/results
```

Routine standalone operation needs no JSON file: Advanced options → 6 selects
access contract and aggregate budgets transactionally, then the numbered drive
picker selects a stable identity. The optional CLI flags `--access-mode`,
`--aggregate-iops-limit` and `--aggregate-bps-limit` also configure passive inventory
or interactive startup.

`--check` is passive inventory; `--plan` can access/wake temperature sensors.
Execution remains interactive with preview and explicit confirmation. Shared
reads are not an unattended flag or authorization to test arbitrary drives.
Results/build/recovery locations must remain outside executing targets. Existing
permissions and an explicit non-root worker identity are required; no automatic
sudo, chmod, disk-group assignment or package installation is introduced.

CLI/TUI Configure Workloads and O / Stage Overrides use the
[guided Thermal Assist screen](storage_thermal_on_demand.md#access-modes-and-final-preparation-review).
Choose Enabled → On for explicit experimental shared data setup, then a drive
group or model/capacity picker and percentage. Automatic aggregate caps resolve
from authoritative qualified physical-device rates before the final readiness
review. Advanced retains validated manual caps and custom rates with human units;
raw JSON or stable-ID entry is unnecessary. Existing profile access modes are
preserved until edited, including the seven standard profiles' exclusive defaults.
Storage OFF comparisons, original/effective evidence and manually authored labels
remain unchanged. Run-only edits do not save the profile; normal Save remains explicit.
No per-filesystem provider or duplicated workload implementation is introduced.

At 64 KiB and ordinary 50%, provisional rates resolve to HDD 15 IOPS, SATA/SAS
SSD 64 IOPS and NVMe 128 IOPS. Their existing class ceilings remain 30/128/256
IOPS and 2/8/16 MiB/s. Exceeding an explicitly supplied aggregate plan budget
blocks execution; no hidden redistribution or unsafe partial budget admission
occurs. Lower achieved throughput is an observation, not automatically a failed
drive. These rates do not establish actual media utilization or heating.

## Software evidence and next usable gate

Synthetic regressions cover explicit configuration/CLI-TUI constraints,
ext4/XFS/single-device-Btrfs data mounts, SATA/SAS SSDs, HDDs, positive PCIe NVMe
mapping and namespace/fabrics rejection. Root, holders, missing temperature,
aggregate/memory limits, descriptor identity/flags and post-open replacement
remain blockers. Regular-file independent-process tests verify shared lock and
duplicated-FD lifetime. Mocked supervision distinguishes permitted background
writes in shared mode from unchanged exclusive stops. Disposable owned children
prove public PID substitution cannot redirect the new standalone shared signaling
path. Synthetic stage-worker execution exercises the same guard/admission adapter,
recovery and terminal result with a shared configuration. These are **software
fixtures, not physical media, mounted-drive or thermal acceptance**.

The simplest next test host has a normal boot drive that remains blocked, one
separately identified internal SATA data HDD/SSD or single-namespace PCIe NVMe,
a resolvable direct data mount, reliable hwmon temperature and trusted fio/guard.
Results and recovery stay on the boot filesystem. No topology changes or unmount
are required to manufacture eligibility. Start with one approved target, short
reads and cancellation, retaining all background activity and cleanup evidence.

Before ordinary automatic enablement: independent review of this revised
contract and software changes, physical shared-read/temperature/cancellation and
interference screening, initialization/writeback accounting, and promotion of
appropriate default policy are required. Qualify materially different kernels,
controllers, namespace layouts and storage stacks; do not repeat a separate
architecture campaign merely for every conventional filesystem/media label.
There is no demonstrated corruption/native-readonly bypass in the earlier
research, but that absence is not universal safety proof. Kernel waits and
firmware/controller behavior remain real operational limitations. No file is
created as an alternate workload and no automatic fallback method exists.


## Production-path integration fixture

[The bounded VM integration harness](../scripts/storage_thermal_shared_probe.py)
uses the existing image builder with independent NVMe system, AHCI control,
SATA HDD data, SATA SSD data and single-namespace PCIe NVMe data devices. Images
are private writable regular files; no host block paths or passthrough options
are accepted. System and data partitions are independently mounted. Production
inventory/eligibility, descriptor acquisition, guard, fio and recovery are used;
only temperature is explicitly synthetic because a VM cannot qualify a physical
sensor. The source/tool hashes, raw strace, worker output and manifests are retained.

The first real-provider attempt exposed missing access-mode/node identity fields
in discovery output: mounted revalidation fell back to exclusive rules and
blocked before a worker started. Discovery now carries those authoritative fields;
the regression checks the actual discovered record, not a hand-built substitute.
This fail-closed defect was not an admission bypass or evidence of target mutation.

The fixture covers unmounted and mounted data, ordinary filesystem writes,
SSD/NVMe execution, real root rejection, cancellation/CLEAN and real process/kernel
I/O beside an independently timed primary telemetry proxy. It is not a new causal
writeback/cache experiment or physical primary-performance acceptance. The normal
stage's primary timing/verdict guarantees remain covered by the full regressions.

### Retained focused review evidence

The corrected full VM campaign is retained at `/tmp/lvs-wave2a-t_zn96hp`, and a
single targeted active-read overlap check at `/tmp/lvs-wave2a-ukco8k3v`. The failed
pre-correction attempt remains at `/tmp/lvs-wave2a-e_h52576`; it is not accepted
mounted-data evidence. Both accepted bundles record the same complete 387-file
execution fingerprint as the reviewed implementation at both source endpoints.

| Real provider case | Successful 64 KiB reads | Result |
| --- | --- | --- |
| Unmounted SATA HDD | 45 | WARN, completed and cleaned |
| Mounted SATA HDD with ordinary filesystem writes | 75 | WARN, completed and cleaned |
| Mounted SATA SSD | 192 | WARN, completed and cleaned |
| Mounted local PCIe NVMe | 384 | WARN, completed and cleaned |
| NVMe operator cancellation | 161 | INCOMPLETE/cancelled, confirmed cleanup |
| Independently supervised NVMe | 1024 | WARN, completed and cleaned |

The ordinary writer performed 108 controlled file-write/fsync operations; the
mounted HDD's last device observation recorded 69 background write I/Os while
fio write/trim/flush counters stayed zero. These counts are not interchangeable
or proof of attribution for every kernel operation. Root backing was rejected
before Thermal Assist opened it. All completed/cancelled owned groups and target
descriptors were cleaned, and fresh recovery inspection confirmed CLEAN.

The first two-second telemetry proxy completed in 2.000235 seconds during slow
auxiliary initialization; the worker began later, so that is not active-I/O
overlap proof. The targeted follow-up collected two real proc snapshots in
2.000285 seconds inside the actual NVMe worker's 29.159–37.783-second execution
window, after device reads were observed. It completed 1024 reads. No primary
hardware performance or physical thermal claim is made by these proxy tests.

Raw strace reconciles successful reads with fio counts, checks alignment/ranges,
read-only direct non-exclusive acquisition, and observes no raw-path reopen or
target mutation by guard/fio threads. Kernel/background activity is outside that
userspace assertion. The observer also captured the genuinely mounted shared
NVMe through production inventory, without reading a physical temperature sensor.
Temperature values in the workload fixture are explicitly synthetic; real sensor
and temperature-stop behavior still require physical screening.
