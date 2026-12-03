# Stage 2B-5 bounded integrated functional acceptance

Accepted on December 3, 2026 for one mounted Samsung SSD 9100 PRO
(`wwn:eui.002538a35140ace7`) in experimental shared read-only mode. The operator
used ordinary startup authorization, accepted one authoritative readiness target
with zero exclusions, and explicitly approved the effective workload. The
independent execution checkout, build and results were on non-target storage.
The protected runtime authenticated and the post-run recovery inspection
confirmed CLEAN with cleanup confirmed. Earlier scoped physical acceptances
retain their original scope.

| Evidence | Recorded result |
| --- | --- |
| Production checkpoint | `0b63d868d72f7330acb525b1ae890af2654697a6`, clean physical checkout, 403-file scoped source SHA-256 `bdd786b06305f1b17b6af6351e51e5006fd7e6c0a66a8e34e54b768cbbc7ecec`, matching frontend and protected runtime |
| Protected tools | fio 3.42 SHA-256 `ac21f4dbf4312e2d1935f525317f7713b0237bf6a6f00839ab06d469811ec028`; native guard `802c7ea8858346197ea5b11bec1e4312d00783c86d57442a92ba9a`; post-exec library `588de738c2f0633b783a7bde855867dbba81a93befd6af0b31ad47c61840b3dd` |
| Effective configuration | One 90-second CPU + GPU stage. No heatsoak or Storage Benchmark. Read-only direct 64 KiB random reads, synchronous queue depth 1. Per-drive and aggregate caps of 8 IOPS and 524,288 B/s. Required associated temperature sensors, 55°C warning and 60°C stop. |
| Timeline | Primary stage 09:38:41.598–09:40:13.186 EST (91.589 s with teardown). Guard admission 09:38:44.273, worker start 09:38:44.278, exit observed 09:40:11.690, cleanup 09:40:11.783. The 87.412 s worker-observation interval was wholly inside the primary stage. |
| Authenticated storage activity | 696 reads, 45,613,056 bytes in 87.002 s of fio activity, approximately 8.000 IOPS and 524,276 B/s. Zero worker writes, discards, flushes, I/O errors and outstanding descriptors. |
| Temperature and primary evidence | Hottest of the three qualified Samsung sensors was 46.85°C at start, 50.85°C peak and 49.85°C at end. Required monitoring completed without a recorded lapse or temperature warning. An independent composite-sensor observer peaked at 42.85°C with a maximum 1.003 s sample gap across the primary bracket. The unprivileged copies do not contain the raw timestamp series for every qualified sensor. |
| Whole-device observer | Final idle baseline 12.641 s with no activity. The 92.000 s stage bracket contained the same 696 read completions and 45,613,056 read bytes, with zero writes, discards, flushes or sampled outstanding I/O. The worker guard, rather than diskstats sampling, establishes worker queue depth and read-only constraints. |
| Ownership and recovery | One native worker with committed admission, confirmed revocation, clean exit and reap, and no remaining descriptor or recovery obligation. Public post-release checks found no transient unit or runtime endpoints. The approved read-only post-run inspection found CLEAN, cleanup confirmed, valid version-1 anchor with unchanged identity, no matching kernel locks before or after and the legacy unit masked and inactive. |

The primary verdict was PASS. The auxiliary outcome was
`COMPLETED_WITH_WARNINGS` because the current shared access contract is
experimental. The recorded shorter fio window reserved setup and teardown
time and was expected for bounded integration. The end-window stop request
arrived after the clean worker exit had been observed. Neither is a worker,
monitoring or cleanup failure. No requested target was excluded, and the
synthetic guard qualification caveat does not replace physical admission
evidence. The retained terminal payload reconciles against its authoritative
readiness plan and execution context.

The original results, effective preflight and observer evidence are retained in
the independent execution checkout. The run directory basename is
`2026-12-03_09-38-04_Stage 2B-5 Samsung bounded acceptance`; the observer
capture is `stage2b5-20261203-093713`.

This trial closes the short integrated functional milestone at the recorded
bounds. Heating effectiveness, storage integrity, completed-work interference,
sustained qualification, other media, multi-drive scaling and transient
system-drive assessment remain separate. The approximate Python CPU and GPU
backends used for this trial do not supply native completed-work rates. The
next trial sequence is the [matched native completed-work campaign](primary_completed_work.md#stage-2b-5-matched-offon-campaign).
