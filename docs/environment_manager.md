# LVS Environment Manager

Run from a normal user account:

```bash
./setup.sh
# Direct Python access remains available:
python3 lvs_environment_manager.py
python3 lvs_environment_manager.py --check
python3 lvs_environment_manager.py --python /usr/bin/python3.14
python3 lvs_environment_manager.py --wheelhouse /path/to/local/packages
```

## Application and containment contract

LVS is one portable, versioned application. Use the lightweight `./setup.sh`
entrypoint to set up, repair, update and maintain its dependencies. Keep
technician input, manual work, host changes, persistent files and administrative
intervention to a minimum. Keep dependencies and build artifacts inside the LVS
checkout wherever practical. Prepare runtime tools on demand through the existing
privilege authorization. Normal setup adds no permanent or boot-enabled service,
dedicated account, separate updater or unnecessary system installation. Keep
protected privileged execution and durable recovery state where safety requires
them, including Thermal Assist admission, temporary identity, system-drive
confidentiality and cleanup.

Use short numbered menus, sensible defaults, readable reviews and one meaningful
approval for the complete requested operation. Keep command output and interpreter,
package and recovery details available from the results screen.

## Two-stage bootstrap and missing prerequisites

Root `setup.sh` is a minimal POSIX `/bin/sh` entrypoint. It can display help and
missing-Python guidance without Bash, Python, pip, compilers or third-party tools.
It uses a shared shell prerequisite helper to find a minimum-compatible interpreter,
prefer the tested version, honor `PYTHON=/path/to/python` and `--python PATH`, and
then exec the Python manager. Versioned PATH discovery is bounded; an explicit
invalid override fails rather than silently choosing something else. An activated
venv is resolved to its base interpreter for bootstrap. Without an explicit
override, the shell does not force a different Python minor on the manager's
existing compatible `.venv` default.

The only Python policy declarations live in `scripts/lvs_python_policy.sh`, shared
by the POSIX entrypoint, legacy shell setup and Python metadata. The shell does
not implement menus, requirement resolution, installation or repair. Diagnostic
messages go to stderr so delegated `--check` JSON remains usable on stdout.

Without a compatible Python, the shell reports the minimum and gives
prerequisite guidance. Once a compatible interpreter can open the manager,
setup checks whether the selected Python has usable `venv` and `ensurepip` only
as prerequisites for the proposed work. An existing isolated environment with
working pip can remain usable even when the bootstrap Python lacks that support.
No globally installed pip is required.

Ask the appropriate system or image administrator for a minimum-compatible Python
with matching `venv` and `ensurepip` components. On Debian/Ubuntu,
`python3-venv` follows the distribution default Python. Check with the actual
provider for another Python version or if the default is older than LVS supports.
Use the system's supported provisioning path for mutable hosts, immutable or
managed images, and containers. A container can supply Python tooling while
device access and host readiness still have to be assessed in the actual test
environment.

## Python maintenance interface

The Python bootstrap process uses only Python's standard library and the lightweight
`Modules/lvs_python_environment.py` metadata and `Modules/lvs_environment_ui.py`
screen modules. Starting the menu needs no
Textual, Google libraries, pip, compiler, activation or existing `.venv`. Older
Python 3 interpreters can display diagnostics and select a newer installed base
Python; LVS itself still requires Python 3.10 or newer. The bootstrap syntax is
checked against Python 3.6 syntax; it is not a claim of LVS runtime support on 3.6.
There is no automatic Python download, system-package install, sudo or global pip.
Interactive setup can separately review and authorize a supported native system
package transaction before starting the contained Python setup.

`--check` emits `python_environment_inspection` JSON with bootstrap-only scope.
Exit zero means inspection completed, not that Python or hardware is ready:
inspect `python_baseline_ready`, environment issues and per-group import/pin results.
Missing policy/configuration or failed inspection is reported with exit one.
The full LVS checker remains authoritative for runtime/hardware readiness.

## Numbered menu

| Choice | Operation |
|---|---|
| 1 | **Set up or repair LVS**. Review applicable supported system packages, then reuse a verified environment or review the creation, repair, synchronization, recovery or rebuild that LVS recommends. |
| 2 | **Update LVS dependencies**. Synchronize the required pins and retained optional groups. LVS handles prerequisite maintenance in the same operation. |
| 3 | **Google Drive support**. Install or update the optional packages, including prerequisite maintenance, or check Drive readiness separately. |
| 4 | **Check system readiness**. Inspect Python, system dependencies and cached package providers, including on-demand Thermal Assist prerequisites. |
| 5 | **Advanced maintenance**. Choose an interpreter or local package source, update packaging tools, force a rebuild, build/query native helpers or run the full dependency checker and save its report. |
| 6 | **Exit**. |

**Set up or repair LVS** reviews what will change, the package source, and whether
LVS will save a backup or update in place. LVS keeps project files, settings,
credentials, results and known optional group selections. Press **1** to approve
or **2 / Enter** to cancel. A healthy setup ends without requesting approval or
rewriting the environment. After approval LVS takes the maintenance lock and
rechecks the plan before acting. If recovery is needed, LVS restores verified
paths, checks the resulting environment and continues the requested setup under
the same approval. Uncertain identity or process cleanup stops automatic recovery.

On the results screen, **1 / Enter** returns to the menu and **2** shows technical
details. Details include interpreter/ABI evidence, package diagnostics, recovery
metadata and command output. In-place failures can leave a partial package
update. Build or recovery failures show the outcome and retained paths. Use
`--check` redirection for a structured inspection export. Setup creates no new
persistent diagnostic log.

Screens redraw when both streams are TTYs, the terminal is supported and
`NO_COLOR` is absent. Redirected output, `TERM=dumb` and unsupported terminals
keep a plain, linear transcript. Results remain visible until acknowledged.
Ctrl-C during approved work uses the existing subprocess cancellation and
recovery path. Close LVS and external installers before applying changes. The
manager lock coordinates manager operations. System updates, external pip and
the legacy shell installer use their own workflows.

## Python selection and discovery

Python policy is read from `scripts/lvs_python_policy.sh`: currently minimum **3.10**,
tested **3.14**. Versions are not duplicated in the manager. Interpreter discovery
is bounded to 32 distinct executable paths, preferring the existing compatible
venv base when reusing an environment, otherwise the tested version and active
base/system Python. It never chooses the numerically newest interpreter merely
because it exists. Select a discovered number or enter another installed base
interpreter path. Other minimum-compatible versions remain untested until evaluated;
the manager reports the tested-version distinction. Installer resolution and actual
imports must succeed; a new Python version alone is not dependency compatibility.

Diagnostics inspect `pyvenv.cfg`, actual isolated interpreter prefixes/version,
base interpreter availability, creation path, pip shebangs and the manager marker.
Broken symlinks, stale base paths, relocated environments, minor-version changes,
system-site-package exposure and marker mismatches are reported. A healthy legacy
environment can be reused after explicit confirmation; unmarked historical
machine/OS origin remains unknown. A transfer at an identical path cannot always
be detected in an unmarked legacy venv: explicitly rebuild after transferring a
project. Copy source and requirements, not compiled environments between machines.

Successful synchronization writes `.venv/.lvs-environment.json` with project path,
architecture, OS-release identity, hashed machine identity, base/version and selected
optional groups. Wave 1 also records the actual interpreter ABI (implementation,
SOABI, cache tag, pointer width and free-threaded mode) and base executable SHA-256.
Recorded version/base/ABI are compared with the live venv and base interpreter.
Root, architecture, machine, distro or incompatible interpreter changes require
rebuilding. Python patch changes, unchanged-ABI executable replacements and path
aliases do not alone require rebuilding: actual pins/imports and pip consistency
must still verify. OS release metadata changes within the same distro/variant are
warnings requiring verification, rather than automatic rebuilds. A changed minor
version or ABI requires fresh site-packages, never a venv upgrade in place.
Legacy markers without ABI history remain usable with an explicit limitation;
inspection does not invent history or rewrite metadata. Marker data is local
ignored state, not published provenance or physical acceptance.

## Pins, repair and offline packages

- Baseline packages come exclusively from `requirements.txt`.
- Google packages come exclusively from `requirements-google.txt`.
- `Modules/lvs_python_environment.py` shares requirement-file locations and import
  names with the uploader; it contains no pinned package versions.
- Missing pip is repaired using the selected venv's `python -m ensurepip --upgrade`.
  This uses Python's bundled bootstrap, not a global pip or an online get-pip script.
  Missing distro venv/ensurepip support is reported with system-provider guidance.
- Synchronization uses the venv's isolated Python, `pip --require-virtualenv`,
  `--no-user` and requirement files, followed by `pip check`, installed-version
  inspection and actual imports. pip/Python target-redirection environment variables
  are removed and pip configuration files and persistent pip caching are disabled for managed commands.
- Normal synchronization does not upgrade pip/setuptools/wheel or substitute
  newest versions for project pins. Packaging-tool upgrade is a separately
  confirmed online operation. No pruning/uninstallation is performed; unrelated
  installed packages are not removed automatically. Existing complete Google
  installations and manager-selected optional groups are retained during sync/rebuild.
  For an incompatible legacy venv, complete direct-package metadata in local
  site-packages can establish group intent without importing its modules.
- A local package directory selects `--no-index --find-links`; provide all pinned
  packages and transitive dependencies for the target Python/architecture/platform.
  A wheel built for x86-64 does not establish AArch64 compatibility. pip remains
  responsible for compatibility/resolution and may build an available source
  distribution; missing build tools/wheels are explicit failures, not readiness.

The current files use exact direct `name==version` pins. Independent version
inspection rejects unsupported requirement syntax rather than silently guessing;
future syntax needs a deliberate extension. Private-index/custom pip configuration
management is deferred; local packages are supported. Network/wheel availability
is established by the requested pip operation, not by a speculative DNS success.
No offline guarantee is made when required local dependencies are absent.

If pip is interrupted or a repository/wheel is unavailable, installation can be
partial. The operation reports failure; inspect/check and repeat synchronization
after resolving the cause. Normal in-place synchronization is not a package-level
transaction and does not claim rollback. It never reports success solely because
an interpreter exists or because unrelated hardware readiness is satisfied.
Known optional-group intent is also retained in maintenance records before an
installation begins, so a failed Google installation or broken interpreter does
not silently discard that selection during a subsequent rebuild. Credentials,
Shared Drive configuration, DNS and uploader readiness remain separate checks.

## Recoverable rebuild

Rebuild renames a recognized old `.venv` to `.venv.backup-<timestamp>`, then invokes
the selected base Python's `venv` module directly at the final `.venv` path.
Installed scripts consequently refer to that final path. A working environment is
never deleted automatically. Symlinked `.venv` roots, unrelated directories/files,
and unrecognized configuration paths are refused.

Managed subprocesses run in their own process group. Timeout/Ctrl-C terminates
the installer group before rebuild path recovery, so surviving build children do
not keep writing into a restored environment. If process termination cannot be
confirmed, automatic rollback is withheld: the replacement stays in place and
the old backup is retained for recovery after the processes are stopped. A hard
kill/power failure cannot execute recovery code; inspect the retained paths manually.

If creation, package installation or verification fails (including Ctrl-C), a
partial replacement is retained as `.venv.failed-<timestamp>` and the old backup
is restored to `.venv` when possible. Its actual validity is reported: restoring
a previously broken environment does not make it usable. Filesystem recovery
failure remains visible, with retained backup paths. On success the old backup
remains available; no backups are automatically deleted.

Backups/failed environments are ignored by Git and must not be executed as portable
venvs: their scripts may still refer to `.venv`. If manual rollback is necessary,
stop LVS/manager, move the current `.venv` aside without deleting it, then restore
the desired backup to the original `.venv` path. Check its current usability before
running LVS. Free disk is reported; no model-specific or arbitrary allocation
threshold is imposed on Python installation.

## Maintenance locking and interrupted-operation recovery

`.lvs-environment-maintenance.lock` is a persistent, ignored regular file. The
kernel lease, not its recorded PID or existence, determines whether another
manager is active. The file is never unlinked on normal exit; symlinked, unrelated
and multiply linked lock paths are refused. Inspection does not create a lock or
change the environment. Installer children inherit the open lock descriptor, so
an active child can retain the lease after manager termination. This covers
ordinary manager-owned subprocesses, not external installers or deliberately
detached third-party processes.

Atomic, fsynced `.lvs-environment-operation.json` records distinguish running,
completed, failed, restored and cleanup-unconfirmed operations. They retain the
selected groups, backup paths and directory device/inode identities. After an
interrupted rebuild, inspection recommends recovery in the current workflow.
Confirmed recovery retains an identified partial replacement under `.venv.failed-*`
before restoring an identified backup, or clears an owned partial first creation
by retaining it. It never deletes an environment. Missing/changed identities,
unrecognized records or unconfirmed installer cleanup require manual resolution;
the manager does not guess which directory belongs to the failed operation.
An interrupted sync can leave installed packages partial: stop installers and
repeat confirmed pin synchronization; there is no package-level rollback.

If cleanup is unconfirmed, retain the operation record and all environments,
stop and inspect the installer processes first, then review and move the local
record aside before retrying. Never remove an active lock file to bypass its
lease. A filesystem/disk failure can also prevent writing the final recovery
status; the visible error and retained paths are authoritative, not a success
assumption. A power failure is not a transactional filesystem guarantee.

## Real-host deployment check

Use a disposable checkout without a copied `.venv`, results or credentials.

1. On Debian/Ubuntu, Fedora/Bazzite or AArch64, choose **4** to inspect Python
   and Thermal Assist platform prerequisites. Review technical details where needed.
2. Choose **1**, review and approve the baseline setup, then repeat **1** to confirm
   healthy reuse. Exercise **2** for a deliberate pin synchronization.
3. In a fresh checkout choose **3 → 1** to install Google Drive support and
   confirm it brings a new or broken environment up to date in one operation.
   Use **3 → 2** to inspect credentials, configuration and DNS separately.
4. For offline installation use `./setup.sh --wheelhouse PATH` or choose
   **5 → 2**. After a real interpreter patch update, verify reuse. To test a
   separately installed minor/ABI, use **5 → 1** and then **1**. Review the fresh
   rebuild and confirm it retains a backup.
5. In the disposable checkout, interrupt creation/install and check the recovery
   result. A surviving installer must block concurrent maintenance. A failed
   restore or unconfirmed cleanup requires retaining the paths for review.

Broader real-host deployment on fresh Debian/Ubuntu and Fedora/Bazzite images,
AArch64, and actual OS-managed interpreter transitions is pending. Environment
maintenance and prerequisite inspection do not extend physical ISA or storage
acceptance.

## Google Drive and the full checker

Google Drive setup adds the optional group to the complete maintenance plan.
Creation, pip repair, rebuild or interrupted-setup recovery can all lead directly
to Google package installation and verification. LVS keeps the existing settings
and credential files.

The Google results distinguish pinned packages, actual imports, credentials file
presence, Shared Drive configuration, a bounded DNS check and upload-attempt
readiness. The existing `GoogleDriveUploader.readiness()` check uses no
credentials contents and performs no login, API/TLS, permission or upload test.

**Advanced maintenance → Run full dependency check and save a report** invokes
the existing `DependencyReportManager.run_dependency_check()` in the validated
venv. It can discover hardware, build/query helpers, check DNS and write a report.
The approval identifies those effects. This operation disables privileged
helpers and sudo. The bootstrap menu stays available if the full checker fails.

## Native helpers

**Advanced maintenance → Build and check native helpers** uses `NativeHelperRuntimeService`, existing architecture-specific filenames,
compiler discovery (`gcc`/`cc`), optional ISA compilation and scalar/help readiness
queries. It builds fresh candidates from current sources under `build/`, validates
ELF architecture and executable SHA-256 using the existing provenance machinery,
and verifies unchanged source identity before publication. Existing final binaries
are retained as backups. Stale/copied binaries are not used as proof of readiness;
non-ELF/unrelated final paths are refused. No stress workload is executed.

Missing compiler support is an optional native dependency failure, not a failed
Python installation. Native maintenance supports existing x86-64/AArch64 targets;
other architectures receive truthful unsupported guidance. Optional compilation
failure continues to use LVS's established salvage/fail-closed machinery. Successful
build/query evidence does not establish CPU ISA physical acceptance.

## System dependency management

LVS identifies applicable dependencies and looks for providers with minimal
technician input. Keep Python dependencies and LVS-managed builds inside the
checkout wherever practical. Reserve host packages for genuine system
prerequisites. The six-option Environment Manager remains the setup entrypoint.

### Phase A inspection

**Check system readiness** combines the existing Python and Thermal Assist checks
with a passive inventory of the native compiler and standard headers, linker,
build tools, stress utilities, GPU loaders and diagnostics, fio/libaio, storage
health and telemetry utilities. It reuses the existing backend command inventory,
compiler selection, DRM GPU discovery, Vulkan summary parsing, Storage Benchmark
probe and storage health tool definitions. Device visibility, permission and
runtime evidence are separate from an executable or loader being present. GPU
and storage coverage remains limited to the devices visible in this environment.
A partial observation, successful loader probe or detected prerequisite does not
establish a hardware capability or affect workload eligibility.

Phase A distinguishes required, recommended, optional and hardware-dependent
items. It excludes satisfied and inapplicable items from its proposed package
plan. It reports missing or unusable software, access or runtime problems and
unverified capabilities separately. There is no blanket package list to install.

Package-manager availability, functionality and authority over the current root
are separate observations. The inspector uses trusted system tool paths, native
query operations and installed package ownership of the frontend and the OS
release file. The distro name is supporting context. Container markers and
namespace evidence, native init and mount information, and booted image status
help establish the management scope. A container manager applies to its own
root. Image-managed and ambiguous roots are held for review. Multiple eligible
frontends remain visible when selection is ambiguous. The legacy version-1
`--check` continues to report PATH matches and Python bootstrap diagnostics.
If Python is absent or too old, the POSIX shell prints prerequisite guidance.
Functional provider inspection begins after a compatible Python can run LVS.

### Provider query coverage

Queries use existing local metadata and literal capability or package arguments.
Exact package-name hints are checked against the selected manager's actual
records. Where supported, file and virtual capability queries supplement the
hints. The results distinguish one cached candidate, multiple candidates, an
installed but unusable provider, missing or expired metadata, an unsuccessful
search in cached metadata, and unresolved or incomplete queries. No package
transaction or network freshness is implied by a cached candidate.

| Manager | Discovery and local query boundary |
|---|---|
| APT | `apt-get indextargets` and `apt-cache policy` exercise the frontend and cache. `dpkg-query` checks installed ownership. `apt-cache policy` and `madison` verify that a candidate is present in repository metadata. `apt-file search` uses existing Contents indexes when available. A declared expired APT Release is reported separately. [APT frontend](https://manpages.debian.org/trixie/apt/apt-get.8.en.html), [cache commands](https://manpages.debian.org/bookworm/apt/apt-cache.8.en.html), [Contents queries](https://manpages.debian.org/trixie/apt-file/apt-file.1.en.html) |
| DNF 4 and 5 | Local RPM metadata checks frontend and root ownership. Cache-only `repoquery` checks the installed database and queries package and file providers for the applicable native architecture. Plugins are disabled. Repository queries use a bounded temporary copy of standard system metadata and private log/cache paths. [DNF 4 commands](https://dnf.readthedocs.io/en/latest/command_ref.html), [DNF 5 options](https://dnf5.readthedocs.io/en/stable/dnf5.8.html), [DNF 5 repoquery](https://dnf5.readthedocs.io/en/stable/commands/repoquery.8.html) |
| pacman | `-Q` checks the installed database. `-Si` checks exact names in cached sync databases. `-F --machinereadable` looks up paths when file databases for the configured repositories are present. [pacman query modes](https://man.archlinux.org/man/pacman.8) |
| Zypper | RPM checks installed ownership. XML repo listing identifies enabled repositories. Exact package and provider searches use existing solver caches in temporary storage with auto-refresh disabled. [Zypper commands](https://manpages.opensuse.org/Tumbleweed/zypper/zypper.8.en.html), [libzypp environment controls](https://opensuse.github.io/libzypp/zypp-envars.html) |
| APK | `info` checks installed ownership and `policy` checks cached repository availability. APK 2 searches virtual providers with exact search. APK 3 uses a structured `query` over repository metadata. Queries run with networking disabled. [Alpine package guide](https://docs.alpinelinux.org/user-handbook/0.1a/Working/apk.html), [APK 2 search source](https://raw.githubusercontent.com/alpinelinux/apk-tools/v2.14.10/src/app_search.c), [APK 3 query](https://man.archlinux.org/man/apk-query.8.en) |
| OSTree, rpm-ostree and bootc | Local status JSON checks for an actual booted deployment. LVS queries rpm-ostree only when its daemon is already active. Some bootc versions require privilege for status. Phase A reports the image provisioning boundary and leaves image package resolution to a separately approved design. [OSTree status](https://ostreedev.github.io/ostree/man/ostree-admin-status.html), [rpm-ostree administration](https://coreos.github.io/rpm-ostree/administrator-handbook/), [bootc status](https://bootc.dev/bootc/man/bootc-status.8.html) |

The inspection uses a shared time budget, per-command output bounds, and bounded
temporary scratch files. Phase A makes no package changes, repository refreshes,
system upgrades, or image changes, and uses no privilege escalation. Large,
unreadable, partial or nonstandard caches may yield incomplete results. Freshness
apart from recognized expiry evidence is unverified. Custom package roots,
external package managers and image layering are outside the current resolver.
File lookup coverage depends on what the local repository cache indexes.

### Phase A completion and proposed Phase B

Phase A completion covers the read-only setup integration, context-aware
manager discovery, offline provider outcomes and deterministic regression
coverage for missing, broken, ambiguous, expired and protected environments.
`inspect_system_dependencies()` supplies the version-1 `proposed_plan` used by
Technical details. It carries the target scope, verified frontend when selected,
metadata status, capability priorities, and provider outcomes. The plan is
read-only and contains no commands to execute.

Subject to maintainer approval, Phase B should reuse this inventory and plan in
**Set up or repair LVS**. Verify the environment, enabled repositories,
applicability and selected providers again before approval. Show the proposed
packages and the native solver's effects in plain language. Default to relevant
missing requirements, keep optional items opt-in, and require a meaningful
approval before requesting the minimum privilege for the reviewed operation.
When providers are ambiguous, broken, based on expired metadata, or managed by
an image or another host, give targeted guidance and leave installation pending.
A separately approved metadata refresh, if needed, needs to be visible in the
review. Recheck capabilities after the operation and report partial outcomes
explicitly. If Python cannot start, the initial bootstrap remains advisory
until an authorized pre-Python workflow is separately designed. See the
[authoritative roadmap](../ROADMAP.md).

Phase B supports reviewed installation through APT, DNF4, DNF5, Zypper,
pacman and APK on a verified mutable native host or current container root. Unique providers of
missing required, recommended and applicable hardware-dependent capabilities
are proposed by default; optional packages require explicit selection. The
native simulation must account for all versioned package changes, without
removals. The selected packages are pinned to the simulated versions and the
solver is checked again. After explicit approval, LVS rechecks the root,
frontend, enabled repository policy, providers and exact solver changes before
starting the interactive native installer. A changed review leaves installation
pending. The native command retains its own confirmation and package database
locks, and capabilities are inspected after the transaction regardless of exit
status. Noninteractive checks remain read-only; automatic repository refresh
and image-managed installs remain unavailable. DNF4 uses the installed native
Python solver without privileged preview access. DNF4 and APK require cached
package archives for their network-disabled installation commands; absent
archives or expired repository metadata leave installation pending with
administrator guidance. DNF5 downloads the reviewed archives using cached
metadata. Pacman requires a current synchronized package state and will not
begin a partial system upgrade. Zypper requires matching raw and solver cache
metadata and holds dynamically managed repository services for separate review.
Native package manager transaction protections, including configured plugins and
hooks, remain active through installation. Confirm the native transaction only
if the final summary matches the reviewed changes.

Network-disabled disposable Ubuntu, Fedora, openSUSE and Arch containers
verified native solver previews and exact package version resolution. The
Ubuntu preview rejected an unrelated pending package configuration; the Fedora
preview held expired metadata. Disposable Rocky Linux and Alpine containers
verified the DNF4 and APK cache-only preview paths with prepared archives. The
older Zypper frontend required matching raw and solver cache copies and did not
support an alternate services-directory option; the compatibility path was
verified with no repository services configured. DNF4 and APK also completed
reviewed cache-only installations of a benign utility inside disposable
containers with native confirmation and successful post-install checks. Other
frontends have native solver and deterministic workflow evidence. No host
system installation or physical workload was performed.

### Phase A verification

The targeted pass covered 31 checks across Phase A, the Environment Manager,
the POSIX bootstrap, and passive Thermal Assist inspection. The package frontend
fixtures exercise APT, DNF 4 and 5, pacman, Zypper, and APK 2 and 3. They cover
ambiguous authority, missing and broken frontends, missing and expired metadata,
installed but unusable providers, multiple providers, command budgets and
low-resource and heterogeneous device visibility.

In the available x86-64 Fedora Silverblue host session, OSTree reported a booted
deployment. The rpm-ostree daemon was inactive and bootc status required
privilege. The before/after comparison matched 2,875 observed paths, including
LVS helper output, managed environment markers, repository configuration and the
installed RPM database. No inspection scratch remained. Package provider results
for the mutable distributions and containers are fixture evidence. A wider host
qualification campaign remains outside this verification.

```text
Required Python packages: Verified
Thermal Assist prerequisites: Detected
System package context: Image-managed host
System package provider: Image provisioning (ostree)
Additional dependency findings are available in Technical details.
Inspection finished. No helpers were built, packages changed, or workloads started.
```

## Existing noninteractive shell setup

`scripts/setup_venv.sh` remains a noninteractive Bash entrypoint. It shares
interpreter policy and prerequisite guidance, accepts the existing `PYTHON`
override, reuses a compatible local venv and retains its pip upgrade and baseline
installation workflow. Its pip runs inside the project venv with target/config
overrides and persistent caching disabled. Explicit package-source environment
settings are available for existing automation. Use the manager for guided
recovery and optional groups.

Setup keeps the stable maintenance lock and one current recovery record in the
checkout. The venv marker travels with its environment and records identity and
optional group choices. Rebuild backups and failed environments remain local
until reviewed by the operator. Temporary installer files use the installer's
normal temporary-file lifecycle. The manager does not copy wheels into LVS or
cache downloads persistently. Historical Thermal Assist handoff files and
safety-critical privileged runtime/recovery state retain their own lifecycles.

## Initial milestone validation and provenance (historical)

The pre-shell implementation passed **10/10 focused checks**, **368/368 smoke
checks**, **81/81 profiles** (25 active, 56 archived; five unchanged advisories),
**383 Python compilation checks** and **12 integration imports**. Markdown/local
links and `git diff --check` pass. Standard-library-only startup is checked with
isolated Python and site packages disabled. Installation/failure fixtures use
fake executables; real venv creation is confined to a temporary directory with
`--without-pip`, never the development environment. A real idle descendant-process
fixture verifies timeout cancellation before rollback. No online package install
or target-system deployment was performed during development validation.

The native bridge also compiled, queried, verified and backed up both helpers twice
in an isolated x86-64 project copy, without stress execution. ARM64 control paths
use architecture fixtures and unchanged existing AArch64 native compilation/
capability regressions; actual ARM64 manager deployment is not thereby established.
Environment results do not reopen or expand existing ISA/hardware acceptance.

The pre-shell development fingerprint was
`a5fcec9254c285cc53e4da68e21f71d815a995b26dacaac2366b0fb7e18eb81a`.
The POSIX entrypoint and shared policy/helper change the current source identity;
final combined validation and identity are recorded below. This development follows
commit `90b547d15e3bedc5087730c9959b6219a0d47c4d`. Markdown, tests and ignored
environment markers/backups are outside execution-source scope. Native arithmetic,
workload policies, profiles and runtime version remain unchanged. The new full
snapshot is not a previously physically executed source snapshot.

Final two-stage validation passed **14/14 focused checks**, **372/372 complete
smoke checks**, **81/81 profiles** (five unchanged advisories), **384 Python
compilation checks** and **13 integration imports**. POSIX shell/Bash syntax,
Markdown/local links and `git diff --check` passed. Fixtures cover no Python,
old Python, versioned discovery, interpreter overrides, missing venv/ensurepip,
Debian/Fedora/image guidance, diagnostic delegation and legacy noninteractive
setup. A fresh-Debian deployment and online package installation were not
performed; these bootstrap cases use isolated fixtures.

The final complete **375-file** `lvs_execution_source_v1` SHA-256 is
`a8b1a058a0824d3285898d572bec8536d4489fda6ef6e9562d1658f6656c4e52`.
Shared policy/helper shell files and `setup.sh` account for three additional
scoped files versus the pre-shell implementation. Documentation does not enter
this scope. Validation preserved the actual development `.venv`, settings,
profiles, runtime lock and historical results.

Commit-readiness review corrected a false relocation diagnosis: CPython can write
the absolute destination in `pyvenv.cfg` without shell quoting. Inspection now
recognizes the literal current destination before considering quoted records,
without executing the recorded command. Real temporary environments with spaces
and apostrophes, quoted records and stale destinations are covered by regression
checks. This correction changes the execution-source digest from the earlier
`0ea18e9ce51496430c6d6e06df96173b11a612c90efca5a96ba648b6bac85e89`;
the file count stays unchanged.

Dash 0.5.12 was built only in a temporary directory for compatibility review. All
four shell-bootstrap check groups passed under Dash (23 invocations), in addition
to the host `/bin/sh` and legacy Bash checks. No system package was installed.

## Wave 1 implementation validation before the usability refinement

Wave 1 follows committed baseline
`1b5c9780d05fe2ad5cf76f5d72c8af27034fa9c1`. It passed **20/20 focused checks**,
**378/378 complete smoke checks**, **81/81 profile validation** (five unchanged
advisories), **385 Python compilation checks**, and **14 integration imports**.
POSIX/Bash syntax, four Dash bootstrap groups (23 invocations), Markdown/local
links and `git diff --check` passed. Genuine temporary venv creation/inspection
used installed CPython **3.14.3** and **3.14.8**, without pip/network installation.
Minor/ABI upgrades, interruptions, disk failures and restore failures use isolated
failure/capability fixtures. Separate processes exercise lock contention and
inherited lock lifetime. This is not evidence of an actual OS upgrade or ARM64
manager deployment.

The pre-refinement complete **375-file** `lvs_execution_source_v1` SHA-256 is
`641b5f493a750e9b1b6da52b82089e4bdc617fe39b63690a311df7a5566cb538`.
The manager implementation changed; the file count did not. Regression tests and
Markdown remain outside that scope. Native workload implementation, ISA selection,
profiles, runtime settings and existing provenance/physical evidence remain
unchanged. No new physical workload acceptance is claimed. Online package/wheel
availability, fresh Debian/Ubuntu/Fedora/Bazzite deployment, actual OS interpreter
transitions and ARM64 deployment remain real-host evaluation boundaries using the
procedure above. System-package resolution and installation were deferred at that checkpoint.

## Earlier usability refinement validation and source identity (historical)

The final combined tree passed **26/26 focused checks**, **384/384 complete smoke
checks**, **81/81 profiles** (five unchanged advisories), **387 Python compilation
checks**, and **16 integration imports**. Four Dash bootstrap groups passed across
23 invocations, alongside POSIX/Bash syntax, Markdown/local links and
`git diff --check`. Actual standard-library-only PTY sessions covered health-check
navigation, cancelling setup, technical details, and returning to a redrawn menu.
PTY/redirected tests cover `TERM=dumb`, `NO_COLOR`, empty safe choices, EOF/Ctrl-C,
one approval per operation, and results remaining visible until acknowledged.
Isolated redirected `--check` output remained parseable version-1 JSON with no ANSI.

The complete **376-file** `lvs_execution_source_v1` SHA-256 is
`afa4d791735645457a167c8005dd38f4d7fd6e363bcf02b9b1396e3044e66886`.
The added required source file is the standard-library-only presentation module
`Modules/lvs_environment_ui.py`. The refinement changes presentation and action
navigation; accepted compatibility checks, maintenance locking, installer cleanup,
backup restoration, requirements, backend eligibility and workload behavior remain
in their existing implementations. Earlier Wave 1 source identities above are
historical, not claims that this final snapshot was physically deployed.

Technical output is available during the current results screen, not automatically
saved as a new log. Use `--check` redirection for structured inspection exports.
Unknown terminals and noninteractive streams deliberately retain a linear plain
transcript. External-installer coordination and the real-host deployment boundaries
listed above remain unchanged. No new runtime dependency or system-package work
was introduced, and no physical hardware campaign was repeated.

## Thermal Assist platform requirements

**Check system readiness** runs the existing on-demand Thermal Assist platform
probe, using the selected base Python even before a managed venv exists. It checks
native systemd/cgroup and trusted tool inputs, reports the qualified system fio
or bundled source path, and includes optional `smartmontools`/SMART temperature
fallback. Missing inputs and an incomplete probe remain visible. Detection is
preliminary. The native compiler, C and Linux headers, assembler, linker and GNU
make when needed come from the OS or managed image. Build qualification, protected
preparation, runtime startup and admission occur through **Review and run** in LVS.
Readiness uses local inspection only and leaves helper builds, device access,
privilege and report generation to their existing entrypoints.

`./setup.sh --thermal-check` retains its managed-venv compatibility interface.
`--thermal-prepare`, its approved source/fio options and the trusted promotion and
migration tools remain available for the
[historical administrator workflow](storage_thermal_installation.md). Legacy
retirement retains independent approval and durable recovery. Ordinary LVS setup
has no installation or service-maintenance workflow for current Thermal Assist.

## Corrective milestone verification

The corrective milestone follows the published v0.5.5-alpha storage closure and
precedes resumed ARM64 ISA work. See the [authoritative queue](../ROADMAP.md).

The disposable x86-64 checkout used real CPython and pip with a local wheelhouse.
The baseline and direct Google pins came from cached wheel archives. Remaining
Google dependencies used local installed files verified against their wheel
records and repacked for the test wheelhouse. Fresh offline setup, healthy
reuse, a Python 3.14 → 3.15 rebuild, Google installation after removing pip,
rollback after a failed install, cancellation and redirected version-1 JSON all
ran through `setup.sh`. No live index or authenticated Drive upload was tested.
Compatible patch replacement, missing prerequisites, interrupted operations,
optional group retention and lock contention also have deterministic coverage.
Real PTY sessions verified readiness and cancellation with both xterm and
`TERM=dumb`.

- **24/24 focused Environment Manager checks** passed on the final changes.
- **558/558 consolidated smoke checks** passed across the disposable checkout
  run, its continuation with Git history available, and an isolated retry of
  the installed-runtime authority fixture with its checkout-local launch library.
- **81/81 profiles** validated (25 active, 56 archived, five existing advisories).
  All 465 tracked Python sources compiled, 12 integration imports passed, and
  shell syntax, local documentation links and whitespace checks passed.

### Representative interaction excerpts

Fresh offline setup and subsequent healthy reuse:

```text
1. Set up or repair LVS
2. Update LVS dependencies
3. Google Drive support
4. Check system readiness
5. Advanced maintenance
6. Exit

Recommended action: Set up Python environment
This copy of LVS has no Python environment yet.
Create a local Python environment and install the required packages.
1. Start maintenance
2. Cancel and return
Choose [2]: 1
Creating the local Python environment…
Installing and checking Python packages…
LVS Python packages and imports verified.

[Later, after choosing 1 again]
LVS Python packages are ready. No changes were needed.
```

Google Drive installation after a missing-pip repair:

```text
Recommended action: Repair Python environment
The package installer is missing. LVS can restore it locally.
This operation includes Google Drive packages.
1. Start Google Drive setup
2. Cancel and return
Choose [2]: 1
Restoring the local package installer…
Installing and checking Python packages…
Google Python packages: Required versions installed
Google Python imports: Working
Credentials file: Missing
Shared Drive configuration: Missing
Google DNS lookup: Lookup failed
Uploader readiness: Not ready
```

System readiness in a fresh checkout and a failed rebuild with an empty wheelhouse:

```text
Required Python packages: Need attention
Thermal Assist prerequisites: Unavailable
Supported native systemd and trusted OS tools are required.
Inspection finished. No helpers were built, packages changed, or workloads started.

Operation did not complete.
ERROR: No matching distribution found for textual==8.2.7
Unfinished environment saved for recovery: …/.venv.failed-…
Previous environment restored. Check system readiness before continuing.
```
