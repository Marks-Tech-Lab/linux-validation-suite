# fio 3.42 upstream source

This directory preserves the original [fio 3.42 release source and signature](https://brick.kernel.dk/snaps/).
The archive SHA-256 is `9128d0c81bd7bffab0dd06cbfb755a05ef92f3b8a0b0c61f1b3538df6750f1e0`.
GnuPG verified the detached signature against fingerprint
`C0FC392DCADE26D975FA5E4AF7D358FB2971E0A6` for Jens Axboe. The unpacked source
also matched the [upstream tag](https://kernel.googlesource.com/pub/scm/linux/kernel/git/axboe/fio/+/refs/tags/fio-3.42)
at commit `ab77643023f5d7e3c1b71a7576a564f368bf577a`.
LVS pins the full verified archive digest in its committed source. End users
need no keyring, signature prompt, network connection, or download.

The unmodified archive includes upstream license terms and notices in
`fio-3.42/COPYING` and the individual source files. fio is distributed under
upstream's GPL v2 terms. The LVS MIT license covers LVS's own code. This
directory distributes corresponding upstream source and contains no binaries.
LVS builds a local fio only when it needs one, using the host toolchain and
the recipe in `Modules/lvs_storage_thermal_fio.py`. Host compiler, libraries
and detected build capabilities can affect the output. LVS records hashes of
the exact built and protected bytes rather than assuming cross-host reproducibility.
