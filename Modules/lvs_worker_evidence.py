#!/usr/bin/env python3
"""Worker evidence file helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional
from copy import deepcopy
from Modules.lvs_native_binary_provenance import executable_snapshot

from Modules.lvs_stability_events import create_stability_event
from Modules.lvs_cpu_targeting import parse_linux_cpu_list
from Modules.lvs_gpu_vram_evidence import is_vram_worker, vram_readback_status
from Modules.lvs_worker_integrity import (
    LEGACY_NATIVE_CPU_KERNELS,
    LEGACY_NATIVE_CPU_VERIFICATION,
    legacy_native_cpu_worker,
    worker_cleanup_satisfied,
    worker_verification_required,
    worker_verification_satisfied,
)


def read_log_tail(path: Optional[str], max_chars: int = 4000) -> str:
    if not path:
        return ""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return ""
    text = text.strip()
    if len(text) <= max_chars:
        return text
    return text[-max_chars:]


def apply_worker_entry_context(
    payload: Dict[str, Any],
    entry: Any,
    *,
    return_code: Optional[int] = None,
    stdout_tail: str = "",
    stderr_tail: str = "",
) -> Dict[str, Any]:
    native = getattr(entry, "native_executable_provenance", None)
    if isinstance(native, dict):
        process = getattr(entry, "process", None)
        poll = getattr(process, "poll", None)
        if native.get("post_execution", {}).get("status") == "not_observed" and callable(poll) and poll() is not None:
            native["post_execution"] = executable_snapshot(getattr(entry, "native_executable_path", ""))
        # Orchestrator observations cannot be overridden by a worker's JSON claim.
        payload["native_executable_provenance"] = deepcopy(native)
    if getattr(entry, "result_path", None) and "result_path" not in payload:
        payload["result_path"] = str(entry.result_path)
    if "kind" not in payload:
        payload["kind"] = getattr(entry, "kind", "")
    gpu_spec = getattr(entry, "gpu_spec", None)
    if gpu_spec is not None:
        payload.setdefault("backend", getattr(gpu_spec, "backend", ""))
        payload.setdefault("backend_api_family", getattr(gpu_spec, "backend_api_family", ""))
        payload.setdefault("suite_scaling_mode", getattr(gpu_spec, "suite_scaling_mode", ""))
        payload.setdefault("suite_verification", getattr(gpu_spec, "suite_verification", ""))
        payload.setdefault("profile_mode", getattr(gpu_spec, "profile_mode", ""))
        payload.setdefault("profile_intensity", getattr(gpu_spec, "profile_intensity", ""))
        payload.setdefault("workload", getattr(gpu_spec, "workload", ""))
        payload.setdefault("gpu_index", getattr(gpu_spec, "gpu_index", 0))
        payload.setdefault("target_gpu_index", getattr(gpu_spec, "gpu_index", 0))
        telemetry_index = getattr(gpu_spec, "telemetry_gpu_index", None)
        payload.setdefault(
            "telemetry_gpu_index",
            getattr(gpu_spec, "gpu_index", 0) if telemetry_index is None else telemetry_index,
        )
        payload.setdefault("physical_gpu_id", getattr(gpu_spec, "physical_gpu_id", ""))
        payload.setdefault("identity_source", getattr(gpu_spec, "identity_source", ""))
        payload.setdefault("identity_confidence", getattr(gpu_spec, "identity_confidence", ""))
        payload.setdefault("vulkan_device_index", getattr(gpu_spec, "vulkan_device_index", None))
        payload.setdefault("opencl_device_index", getattr(gpu_spec, "opencl_device_index", None))
        payload.setdefault("nvidia_index", getattr(gpu_spec, "nvidia_index", ""))
        payload.setdefault("card", getattr(gpu_spec, "card", ""))
        payload.setdefault("slot", getattr(gpu_spec, "slot", ""))
        payload.setdefault("target_id", getattr(gpu_spec, "target_id", ""))
        payload.setdefault("target_vram_bytes", getattr(gpu_spec, "target_vram_bytes", 0))
        payload.setdefault("tuning_step", getattr(gpu_spec, "tuning_step", 0))
        payload.setdefault("process_count", getattr(gpu_spec, "process_count", 0))
        payload.setdefault("resolved_device_name", getattr(gpu_spec, "resolved_device_name", ""))
        payload.setdefault("selection_ambiguous", getattr(gpu_spec, "selection_ambiguous", False))
        payload.setdefault("device_class", getattr(gpu_spec, "device_class", ""))
        payload.setdefault("gpu_memory_kind", getattr(gpu_spec, "gpu_memory_kind", "unknown"))
        payload.setdefault("allocation_safety", deepcopy(getattr(gpu_spec, "allocation_safety", {})))
        payload.setdefault("memory_classification_source", getattr(gpu_spec, "memory_classification_source", ""))
        payload.setdefault("memory_classification_confidence", getattr(gpu_spec, "memory_classification_confidence", "low"))
        payload.setdefault("dedicated_vram_capacity_bytes", getattr(gpu_spec, "dedicated_vram_capacity_bytes", 0))
        payload.setdefault("shared_addressable_capacity_bytes", getattr(gpu_spec, "shared_addressable_capacity_bytes", 0))
        payload.setdefault("api_addressable_capacity_bytes", getattr(gpu_spec, "api_addressable_capacity_bytes", 0))
        payload.setdefault("api_addressable_capacity_source", getattr(gpu_spec, "api_addressable_capacity_source", ""))
        payload.setdefault("reported_vram_total_semantics", getattr(gpu_spec, "reported_vram_total_semantics", "unknown"))
        payload.setdefault("requested_target_bytes", getattr(gpu_spec, "requested_gpu_memory_target_bytes", 0) or getattr(gpu_spec, "target_vram_bytes", 0))
        payload.setdefault("assigned_target_bytes", getattr(gpu_spec, "planned_gpu_memory_target_bytes", 0) or getattr(gpu_spec, "target_vram_bytes", 0))
        payload.setdefault("materialized_target_bytes", getattr(gpu_spec, "target_vram_bytes", 0))
        payload.setdefault("planned_allocation_feasibility", deepcopy(getattr(gpu_spec, "allocation_feasibility", {})))
    if getattr(entry, "stdout_path", None):
        payload.setdefault("stdout_path", entry.stdout_path)
    if getattr(entry, "stderr_path", None):
        payload.setdefault("stderr_path", entry.stderr_path)
    command = list(getattr(entry, "command", []) or [])
    if "--kernel-flavor" in command:
        index = command.index("--kernel-flavor")
        if command[index + 1:index + 2] and command[index + 1] in LEGACY_NATIVE_CPU_KERNELS:
            payload["requested_kernel_flavor"] = command[index + 1]
        if command[index + 1:index + 2] in (["neon_fp32_fma"], ["sve_fp32_fma"]):
            kernel = command[index + 1]
            # Command intent remains authoritative even if the worker crashes
            # before writing results (or emits an incomplete payload).
            if kernel == "sve_fp32_fma":
                # Retain contradictory native reports; intent must require
                # verification, never rewrite another executed kernel as SVE.
                payload["requested_kernel_flavor"] = kernel
                payload.setdefault("kernel_flavor", kernel)
                payload.setdefault("verification_contract", f"{kernel}_v1")
            else:
                payload["kernel_flavor"] = kernel
                payload["verification_contract"] = f"{kernel}_v1"
            payload["verification_required"] = True
            # Supplementary sidecar survives even when the final JSON is absent.
            progress = payload.setdefault("verified_progress", {
                "contract": f"{kernel}_progress_v1",
            })
            if isinstance(progress, dict) and getattr(entry, "result_path", None):
                progress["path"] = str(entry.result_path) + ".progress.jsonl"
                if "--cpu-ids" in command:
                    target_index = command.index("--cpu-ids")
                    if command[target_index + 1:target_index + 2]:
                        # Requested identities, never proof of thread startup.
                        progress["target_cpu_ids"] = parse_linux_cpu_list(command[target_index + 1])
    is_stress_ng_cpu = (
        str(getattr(entry, "kind", "") or "") == "cpu"
        and bool(command)
        and Path(str(command[0])).name == "stress-ng"
    )
    process = getattr(entry, "process", None)
    process_pid = getattr(process, "pid", None)
    if process_pid is not None:
        payload.setdefault("process_pid", int(process_pid))
    payload.setdefault("process_started_iso", str(getattr(entry, "started_iso", "") or ""))
    payload.setdefault("process_ended_iso", str(getattr(entry, "ended_iso", "") or ""))
    started_monotonic = getattr(entry, "started_monotonic", None)
    ended_monotonic = getattr(entry, "ended_monotonic", None)
    if started_monotonic is not None and ended_monotonic is not None:
        payload.setdefault("process_elapsed_seconds", max(0.0, float(ended_monotonic) - float(started_monotonic)))
    payload.setdefault("expected_termination", bool(getattr(entry, "expected_termination", False)))
    payload.setdefault("termination_requested_iso", str(getattr(entry, "termination_requested_iso", "") or ""))
    payload.setdefault("shutdown_timeout_seconds", getattr(entry, "shutdown_timeout_seconds", None))
    payload.setdefault("shutdown_timed_out", bool(getattr(entry, "shutdown_timed_out", False)))
    payload.setdefault("forced_kill", bool(getattr(entry, "forced_kill", False)))
    shutdown_error = str(getattr(entry, "shutdown_error", "") or "")
    if shutdown_error:
        payload.setdefault("shutdown_error", shutdown_error)
    is_native_memory = (
        str(getattr(entry, "kind", "") or "") == "memory"
        and bool(command)
        and Path(str(command[0])).name.startswith("memory_stress_helper")
    )
    if is_native_memory:
        payload.setdefault("verification_required", True)
    if is_stress_ng_cpu:
        payload.setdefault("backend", "stress_ng")
        payload.setdefault("executed_command", command)
        payload.setdefault("executable_requested", str(getattr(entry, "executable_requested", "") or command[0]))
        payload.setdefault("executable_resolved_path", str(getattr(entry, "executable_resolved_path", "") or ""))
        payload.setdefault("executable_version", str(getattr(entry, "executable_version", "") or ""))
        if "--taskset" in command:
            taskset_index = command.index("--taskset")
            target_text = command[taskset_index + 1] if taskset_index + 1 < len(command) else ""
            payload.setdefault("target_cpu_ids", parse_linux_cpu_list(target_text))
            payload.setdefault("affinity_requested", True)
            payload.setdefault("affinity_status", "requested_via_stress_ng_taskset_not_independently_verified")
            payload.setdefault("capability_scope", "generic_external_workload_no_isa_enforcement")
    if return_code is not None:
        payload["observed_exit_code"] = int(return_code)
        if return_code < 0:
            payload["observed_exit_signal"] = int(-return_code)
        if return_code != 0:
            reported_status = str(payload.get("status") or "").strip()
            if reported_status.lower() not in {"error", "crashed", "aborted"}:
                payload["reported_status"] = reported_status or "ok"
                payload["status"] = "crashed"
            payload["error_count"] = max(1, int(payload.get("error_count") or 0))
            if not str(payload.get("last_error") or "").strip():
                kind = str(getattr(entry, "kind", payload.get("kind", "worker")) or "worker")
                if payload.get("forced_kill") and payload.get("shutdown_timed_out"):
                    grace = payload.get("shutdown_timeout_seconds")
                    grace_text = f" after {float(grace):.2f}s" if isinstance(grace, (int, float)) else ""
                    payload["last_error"] = (
                        f"{kind} worker did not complete bounded shutdown{grace_text} and was force-killed"
                    )
                else:
                    payload["last_error"] = f"{kind} worker exited early with code {return_code}"
            if stdout_tail:
                payload["stdout_tail"] = stdout_tail
            if stderr_tail:
                payload["stderr_tail"] = stderr_tail
    if stdout_tail:
        payload.setdefault("stdout_tail", stdout_tail)
    if stderr_tail:
        payload.setdefault("stderr_tail", stderr_tail)
    if legacy_native_cpu_worker(payload):
        payload.setdefault("verification_contract", LEGACY_NATIVE_CPU_VERIFICATION)
    payload["verification_required"] = worker_verification_required(payload)
    if is_vram_worker(payload):
        payload["readback_verification_status"] = vram_readback_status(payload)
        payload["verification_satisfied"] = payload["readback_verification_status"] == "verified"
    else:
        payload["verification_satisfied"] = worker_verification_satisfied(payload)
    shutdown = getattr(entry, "shutdown_evidence", None)
    if isinstance(shutdown, dict):
        if shutdown.get("shutdown_timed_out") or shutdown.get("outcome") == "exit_unconfirmed":
            if str(payload.get("status") or "").lower() not in {"error", "crashed", "aborted", "failed", "fail"}:
                payload["reported_status"] = payload.get("status")
                payload["status"] = "error"
            payload["error_count"] = max(1, int(payload.get("error_count") or 0))
            if not payload.get("last_error"):
                payload["last_error"] = "Vulkan compute did not complete bounded shutdown; exit or cleanup must not be inferred"
        # Parent observations are authoritative; raw worker JSON cannot replace
        # the observed exit/deadline outcome with an earlier successful status.
        payload["shutdown_evidence"] = deepcopy(shutdown)
        payload["shutdown_evidence"]["final_worker_result"] = {
            key: payload.get(key) for key in ("status", "error_count", "observed_exit_code",
                "verification_satisfied", "cleanup_complete", "allocation_claim_cleanup_error",
                "outstanding_system_memory_claim_bytes")}
    return payload


def fallback_worker_payload(
    entry: Any,
    return_code: int,
    *,
    stdout_tail: str = "",
    stderr_tail: str = "",
) -> Dict[str, Any]:
    kind = str(getattr(entry, "kind", "") or "")
    payload: Dict[str, Any] = {
        "kind": kind,
        "status": "crashed" if return_code != 0 else "ok",
        "error_count": 1 if return_code != 0 else 0,
        "observed_exit_code": int(return_code),
        "last_error": "",
    }
    return apply_worker_entry_context(
        payload,
        entry,
        return_code=return_code,
        stdout_tail=stdout_tail,
        stderr_tail=stderr_tail,
    )


def worker_result_events_from_payload(
    payload: Dict[str, Any],
    display_name: str,
    *,
    entry_kind: str = "",
    backend_name: str = "",
    backend_load_class: str = "",
) -> list[Dict[str, Any]]:
    events: list[Dict[str, Any]] = []
    compatibility_backend = (
        str(payload.get("kind") or "").lower() == "gpu"
        and str(backend_load_class or "") == "compatibility"
    )
    telemetry_only_backend = str(payload.get("suite_verification") or "").strip().lower() == "telemetry_only"
    kind = payload.get("kind", entry_kind)
    observed_exit_code = payload.get("observed_exit_code")
    if observed_exit_code not in (None, 0):
        if payload.get("expected_termination") and payload.get("shutdown_timed_out") and payload.get("forced_kill"):
            message = f"{kind} worker exceeded its shutdown deadline and was force-killed (exit code {observed_exit_code})"
        elif compatibility_backend:
            message = f"compatibility backend worker exited early with code {observed_exit_code}"
        else:
            message = f"{kind} worker exited early with code {observed_exit_code}"
        events.append(
            create_stability_event(
                "worker_exit",
                "warning" if compatibility_backend else "error",
                display_name,
                kind,
                message,
                payload,
            )
        )
        return events
    if not worker_cleanup_satisfied(payload):
        events.append(
            create_stability_event(
                "worker_cleanup_incomplete",
                "error",
                display_name,
                kind,
                f"{kind} worker exited without authoritative cleanup-complete evidence",
                payload,
            )
        )
        return events
    assigned_allocation = int(
        payload.get("assigned_target_bytes")
        or payload.get("target_vram_bytes")
        or payload.get("target_buffer_bytes")
        or 0
    )
    achieved_allocation = int(
        payload.get("successfully_allocated_bytes")
        or payload.get("allocated_vram_bytes")
        or payload.get("buffer_bytes")
        or payload.get("buffer_allocation_bytes")
        or 0
    )
    allocation_insufficient = assigned_allocation > 0 and payload.get("allocation_valid") is False
    if allocation_insufficient:
        events.append(
            create_stability_event(
                "allocation_insufficient",
                "error",
                display_name,
                kind,
                f"{payload.get('backend', kind)} achieved {achieved_allocation} of {assigned_allocation} bytes, below the minimum meaningful allocation",
                payload,
            )
        )
        if not is_vram_worker(payload):
            return events
    error_count = int(payload.get("error_count") or 0)
    status = str(payload.get("status") or "").lower()
    if is_vram_worker(payload):
        # Explicit mismatches cannot be concealed by contradictory zero totals.
        mismatch_count = sum(value for key, value in payload.items()
                             if key.endswith("_mismatch_count") and type(value) is int and value > 0)
        error_count = max(error_count, mismatch_count)
    if status == "error" or error_count > 0:
        if telemetry_only_backend:
            child_failures = int(payload.get("child_failure_count") or error_count or 0)
            events.append(
                create_stability_event(
                    "backend_runtime_failure",
                    "warning" if compatibility_backend else "error",
                    display_name,
                    kind,
                    (
                        f"compatibility backend '{backend_name or kind}' reported {child_failures} child process failures"
                        if compatibility_backend
                        else f"external backend '{backend_name or kind}' reported {child_failures} child process failures"
                    ),
                    payload,
                )
            )
            return events
        events.append(
            create_stability_event(
                "verification_error",
                "error",
                display_name,
                kind,
                f"{kind} worker reported {error_count} verification errors",
                payload,
            )
        )
        return events
    if ((worker_verification_required(payload) and not worker_verification_satisfied(payload))
            or (is_vram_worker(payload) and (
                vram_readback_status(payload) == "failed_or_incomplete"
                or (worker_verification_required(payload) and vram_readback_status(payload) != "verified")))):
        events.append(
            create_stability_event(
                "worker_verification_missing",
                "error",
                display_name,
                kind,
                (f"{payload.get('backend', kind)} completed without sufficient successful readback verification evidence"
                 if is_vram_worker(payload)
                 else f"{payload.get('backend', kind)} completed without a required readback verification pass"),
                payload,
            )
        )
        return events
    if allocation_insufficient:
        return events
    if payload.get("runtime_memory_guard_triggered"):
        events.append(
            create_stability_event(
                "runtime_memory_guard_cap",
                "warning",
                display_name,
                kind,
                f"{payload.get('backend', kind)} stopped allocation growth to preserve system-memory headroom",
                payload,
            )
        )
    shortfall_bytes = int(payload.get("allocation_shortfall_bytes") or 0)
    target_vram_bytes = int(
        payload.get("assigned_target_bytes")
        or (payload.get("active_target_vram_bytes") if not is_vram_worker(payload) else 0)
        or payload.get("target_vram_bytes")
        or 0
    )
    allocated_vram_bytes = int(
        payload.get("successfully_allocated_bytes")
        or payload.get("allocated_vram_bytes")
        or payload.get("buffer_bytes")
        or payload.get("buffer_allocation_bytes")
        or 0
    )
    if target_vram_bytes > 0:
        shortfall_bytes = max(0, target_vram_bytes - allocated_vram_bytes)
    if shortfall_bytes > 0 and target_vram_bytes > 0 and shortfall_bytes >= int(target_vram_bytes * 0.05):
        events.append(
            create_stability_event(
                "allocation_shortfall",
                "warning",
                display_name,
                kind,
                (
                    f"{payload.get('backend', kind)} allocated less system RAM than assigned"
                    if str(kind or "").lower() == "memory"
                    else f"{payload.get('backend', kind)} allocated less VRAM than requested"
                ),
                payload,
            )
        )
    if payload.get("selection_ambiguous"):
        events.append(
            create_stability_event(
                "device_selection",
                "warning",
                display_name,
                kind,
                f"{payload.get('backend', kind)} device selection was ambiguous",
                payload,
            )
        )
    return events
