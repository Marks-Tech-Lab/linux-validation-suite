#!/usr/bin/env python3
"""Shared final run artifact/export writer."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List

from Modules.lvs_core import JsonStore
from Modules.lvs_run_completion_evidence import execution_completion, with_completion
from Modules.lvs_profile_loader import ProfileLoader
from Modules.lvs_source_provenance import collect_source_provenance
from Modules.lvs_compat_export_helpers import preserve_legacy_worker_evidence_contract
from Modules.lvs_output_contract_identity import (
    RUN_MANIFEST_CONTRACT_ID,
    RUN_MANIFEST_KIND,
    TELEMETRY_SOURCE_MAP_CONTRACT_ID,
    TELEMETRY_SOURCE_MAP_KIND,
    stamp_contract_identity,
)
from Modules.lvs_run_finalization import finalize_run_stage_windows
from Modules.lvs_telemetry_samples import (
    extended_telemetry_metric_field_names,
    telemetry_metric_summaries,
)
from Modules.lvs_analysis_quality import evaluate_analysis_evidence
from Modules.lvs_cpu_verified_progress import attach_verified_progress
from Modules.lvs_primary_work_progress import attach_primary_work
from Modules.lvs_gpu_evaluation_policy import evaluate_gpu_stage_policy
from Modules.lvs_gpu_stage_targets import stage_target_gpu_details_from_worker_dicts


@dataclass(frozen=True)
class FinalRunArtifactsResult:
    overall_verdict: str
    all_events: List[Dict[str, Any]]
    warning_events: List[Dict[str, Any]]
    error_events: List[Dict[str, Any]]
    parser_output: Dict[str, Any]
    compatibility_export: Dict[str, Any]


def write_final_run_artifacts(
    *,
    run_dir: Path,
    manifest_payload: Dict[str, Any],
    app_name: str,
    app_version: str,
    profile: Any,
    metadata: Any,
    started_iso: str,
    ended_iso: str,
    total_elapsed: float,
    system_info: Dict[str, Any],
    telemetry: Any,
    stage_windows: List[Any],
    executed_plan: List[Dict[str, Any]],
    recovery_report: Dict[str, Any],
    skipped_stages: List[Dict[str, Any]],
    run_aborted: bool,
    keep_raw_telemetry: bool,
    export_compatibility_json: bool,
    export_extended_json: bool,
    segment_parser: Any,
    exporter: Any,
    summary_exporter: Any,
    stage_sensor_events: Callable[[Any], List[Dict[str, Any]]],
    stage_faults: Callable[[Any], List[Dict[str, Any]]],
    capture_run_end: Callable[..., None],
) -> FinalRunArtifactsResult:
    run_finalization = finalize_run_stage_windows(
        stage_windows,
        executed_plan,
        run_aborted=run_aborted,
        stage_sensor_events=stage_sensor_events,
        stage_faults=stage_faults,
    )
    overall_verdict = run_finalization.overall_verdict
    run_all_events = run_finalization.all_events
    run_warning_events = run_finalization.warning_events
    run_error_events = run_finalization.error_events

    capture_run_end(ended_iso=ended_iso, since_iso=started_iso, verdict=overall_verdict)

    for window in stage_windows:
        for worker in window.worker_results or []:
            native = worker.get("native_executable_provenance")
            if isinstance(native, dict):
                family = native.get("helper_family")
                readiness = manifest_payload.get("backend_details", {}).get(
                    "cpu_native_helper" if family == "cpu" else "memory_native_helper", {})
                native["readiness"] = {"available": readiness.get("available"), "built": readiness.get("built"),
                    "compiler_name": Path(str(readiness.get("compiler") or "")).name,
                    "sve_build_status": (readiness.get("sve_build") or {}).get("status"),
                    "fp16_build_status": (readiness.get("fp16_build") or {}).get("status"),
                    "sve_i8mm_build_status": (readiness.get("sve_i8mm_build") or {}).get("status"),
                    "bf16_build_status": (readiness.get("bf16_build") or {}).get("status"),
                    "fhm_build_status": (readiness.get("fhm_build") or {}).get("status"),
                    "i8mm_build_status": (readiness.get("i8mm_build") or {}).get("status"),
                    "dotprod_build_status": (readiness.get("dotprod_build") or {}).get("status"),
                    "sve2_build_status": (readiness.get("sve2_build") or {}).get("status"),
                    "basis": "recorded_readiness_not_binary_source_attestation"}
        window.analysis_evidence = evaluate_analysis_evidence(
            window,
            telemetry.samples,
            getattr(
                telemetry,
                "interval_seconds",
                getattr(getattr(profile, "defaults", None), "telemetry_interval_seconds", 0.0),
            ),
        )
        attach_verified_progress(window)
        attach_primary_work(window)
        target_gpus = stage_target_gpu_details_from_worker_dicts(
            window.gpu_workers_final or window.gpu_workers_initial
        )
        if target_gpus:
            try:
                source_fields = dict(telemetry.source_map().get("fields") or {})
            except Exception:
                source_fields = {}
            window.gpu_evaluation_evidence = evaluate_gpu_stage_policy(
                window=window,
                target_gpus=target_gpus,
                samples=telemetry.samples,
                telemetry_interval_seconds=getattr(
                    telemetry,
                    "interval_seconds",
                    getattr(getattr(profile, "defaults", None), "telemetry_interval_seconds", 0.0),
                ),
                source_fields=source_fields,
            )

    if isinstance(manifest_payload.get("source_provenance"), dict):
        end_provenance = collect_source_provenance()
        manifest_payload["source_provenance_end"] = end_provenance
        initial_source = manifest_payload["source_provenance"].get("source", {})
        end_source = end_provenance.get("source", {})
        manifest_payload["source_changed_during_run"] = (
            initial_source.get("digest") != end_source.get("digest")
            if initial_source.get("status") == end_source.get("status") == "complete" else None
        )
    from .lvs_storage_thermal_results import summarize_run, publish_run_summary, reporting_error
    # Validate only auxiliary-owned fields before primary dataclass/JSON export.
    # Never catch primary finalization, parsing or exporter failures here.
    auxiliary_fault = None
    for window in stage_windows:
        try: window.storage_thermal_summary = json.loads(json.dumps(window.storage_thermal_summary, allow_nan=False))
        except Exception as exc:
            window.storage_thermal_summary = reporting_error('stage auxiliary serialization', exc)
            auxiliary_fault = window.storage_thermal_summary
    for item in executed_plan:
        for key in ('storage_thermal', 'storage_thermal_result'):
            if key not in item: continue
            try: item[key] = json.loads(json.dumps(item[key], allow_nan=False))
            except Exception as exc:
                item[key] = reporting_error('plan auxiliary serialization', exc)
                auxiliary_fault = item[key]
    try:
        thermal_summary = auxiliary_fault or summarize_run(stage_windows,run_dir=run_dir)
        thermal_summary = json.loads(json.dumps(thermal_summary, allow_nan=False))
        thermal_summary = publish_run_summary(run_dir, thermal_summary)
        thermal_summary = json.loads(json.dumps(thermal_summary, allow_nan=False))
    except Exception as exc:
        thermal_summary = reporting_error('auxiliary aggregation/publication', exc)
    manifest_payload["storage_thermal_summary"] = thermal_summary
    primary_validation = None
    if stage_windows and all(getattr(w, "primary_workloads", None) == [] for w in stage_windows):
        primary_validation = {"status": "not_applicable", "workloads": [], "throughput": None,
                              "reason": "No primary validation workloads configured; auxiliary evidence is independent."}
        manifest_payload["primary_validation"] = primary_validation
    manifest_payload["ended"] = ended_iso
    manifest_payload["elapsed_seconds"] = round(total_elapsed, 2)
    manifest_payload["executed_plan"] = executed_plan
    manifest_payload["stage_windows"] = [asdict(w) for w in stage_windows]
    manifest_payload["verdict"] = overall_verdict
    manifest_payload["execution_state"] = "completed"
    manifest_payload["events"] = run_all_events
    manifest_payload["warning_events"] = run_warning_events
    manifest_payload["error_events"] = run_error_events
    completion = execution_completion(manifest_payload)
    manifest_payload["execution_completion"] = completion
    if completion["status"] != "completed":
        overall_verdict = completion["status"]
        manifest_payload["verdict"] = overall_verdict
        manifest_payload["execution_state"] = overall_verdict
    stamp_contract_identity(
        manifest_payload,
        contract_id=RUN_MANIFEST_CONTRACT_ID,
        kind=RUN_MANIFEST_KIND,
    )
    from .lvs_profile_report_artifacts import atomic_preflight_json
    from .lvs_hardware_diagnostics import compact_manifest, compact_extended
    serialized_manifest = compact_manifest(manifest_payload)
    atomic_preflight_json(run_dir / "run_manifest.json", serialized_manifest)

    if keep_raw_telemetry:
        telemetry.write_csv(run_dir / "raw_telemetry.csv")
        source_map = telemetry.source_map()
        stamp_contract_identity(
            source_map,
            contract_id=TELEMETRY_SOURCE_MAP_CONTRACT_ID,
            kind=TELEMETRY_SOURCE_MAP_KIND,
        )
        JsonStore.write(run_dir / "telemetry_source_map.json", source_map)

    parser_output = segment_parser.summarize(
        stage_windows,
        telemetry,
        system_info["Hardware"].get("Gpu", []),
        system_info["Hardware"].get("Cpu", {}),
    )
    compatibility_payload = exporter.build(
        metadata,
        started_iso,
        ended_iso,
        total_elapsed,
        system_info,
        parser_output,
        telemetry,
        stage_windows,
        recovery_report,
        skipped_stages,
    )
    compat = with_completion(preserve_legacy_worker_evidence_contract(compatibility_payload), completion)
    compat["StorageThermalSummary"] = thermal_summary
    if primary_validation is not None:
        compat["PrimaryValidation"] = primary_validation
    if "source_provenance" in manifest_payload:
        # Preserve actual endpoints in compatibility output so every later
        # summary writer can render them without consulting today's checkout.
        compat["source_provenance_end"] = manifest_payload.get("source_provenance_end")
        compat["source_changed_during_run"] = manifest_payload.get("source_changed_during_run")

    if "profile_configurations" in manifest_payload:
        compat["ProfileConfigurations"] = manifest_payload["profile_configurations"]

    normalized_hardware_evidence: Dict[str, Any] = {}
    if export_extended_json:
        normalized_hardware_evidence_method = getattr(telemetry, "normalized_hardware_evidence", None)
        if callable(normalized_hardware_evidence_method):
            normalized_hardware_evidence = normalized_hardware_evidence_method()

    # Render before exporting compatibility JSON: auxiliary rendering may replace
    # its own summary with an ERROR fallback. Primary rendering errors propagate.
    summary_text = summary_exporter.build(compat)
    if compat.get("StorageThermalSummary") is not thermal_summary:
        thermal_summary = compat["StorageThermalSummary"]
        manifest_payload["storage_thermal_summary"] = thermal_summary
        serialized_manifest = {**serialized_manifest, "storage_thermal_summary": thermal_summary}
        atomic_preflight_json(run_dir / "run_manifest.json", serialized_manifest)
    if export_compatibility_json:
        atomic_preflight_json(run_dir / "parsed_results_custom.json", compat, ordinary_permissions=True)
    # Atomic replacement preserves the previous complete primary summary on
    # publication failure; genuine primary I/O failures remain visible.
    name = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=run_dir, delete=False) as stream:
            name = stream.name
            stream.write(summary_text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, run_dir / "run_summary.txt")
        name = None
    finally:
        if name is not None: Path(name).unlink(missing_ok=True)
    if export_extended_json:
        atomic_preflight_json(
            run_dir / "parsed_results_extended.json",
            compact_extended({
                "app_name": app_name,
                "app_version": app_version,
                **({"source_provenance": manifest_payload["source_provenance"],
                    "source_provenance_end": manifest_payload.get("source_provenance_end"),
                    "source_changed_during_run": manifest_payload.get("source_changed_during_run")}
                   if "source_provenance" in manifest_payload else {}),
                "profile": ProfileLoader.profile_payload(profile),
                "storage_thermal_summary": thermal_summary,
                "storage_activity_by_stage": [
                    {"stage_id": window.stage_id, **segment["StorageActivity"]}
                    for window, segment in zip(stage_windows, parser_output.get("Segments", []))
                    if segment.get("StorageActivity")
                ],
                **({"profile_configurations": manifest_payload["profile_configurations"]}
                   if "profile_configurations" in manifest_payload else {}),
                "run_metadata": asdict(metadata),
                "stage_windows": [asdict(w) for w in stage_windows],
                "memory_allocation_plans": [
                    {
                        "stage_id": stage.get("stage_id"),
                        "label": stage.get("label"),
                        "dry_run": stage.get("system_memory_plan"),
                        "launch": stage.get("system_memory_plan_launch"),
                    }
                    for stage in executed_plan
                    if stage.get("system_memory_plan") or stage.get("system_memory_plan_launch")
                ],
                "system_info": system_info,
                "gpu_recovery": recovery_report,
                "telemetry_metrics": telemetry_metric_summaries(
                    telemetry.samples,
                    extended_telemetry_metric_field_names(telemetry.samples),
                ),
                "normalized_hardware_evidence": normalized_hardware_evidence,
                "compatibility_export": compat,
            }),
            ordinary_permissions=True,
        )

    return FinalRunArtifactsResult(
        overall_verdict=overall_verdict,
        all_events=run_all_events,
        warning_events=run_warning_events,
        error_events=run_error_events,
        parser_output=parser_output,
        compatibility_export=compat,
    )
