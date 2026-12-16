#!/usr/bin/env python3
"""Frontend-neutral stage analysis callbacks for validation runs."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from Modules.lvs_faults import faults_for_stage_window
from Modules.lvs_gpu_progress import (
    gpu_api_capacity_progress_parts,
    gpu_vram_total_bytes_from_payloads,
    live_system_progress_parts,
    other_gpu_progress_summary,
    stage_gpu_progress_summary,
    target_gpu_metric_progress_parts,
    target_gpu_progress_summary,
    target_gpu_state_progress_parts,
)
from Modules.lvs_gpu_stage_events import (
    gpu_backend_effectiveness_events,
    vram_target_attainment_events,
)
from Modules.lvs_gpu_evaluation_policy import evaluate_gpu_stage_policy
from Modules.lvs_stability_events import create_stability_event
from Modules.lvs_gpu_stage_targets import (
    stage_target_gpu_details_from_processes,
    stage_target_gpu_details_from_worker_dicts,
    telemetry_gpu_index,
)
from Modules.lvs_gpu_worker_state import planned_internal_gpu_worker_state
from Modules.lvs_sensor_events import stage_sensor_events as build_stage_sensor_events
from Modules.lvs_segment_metric_helpers import SegmentMetricHelper
from Modules.lvs_stage_process_control import StageProcess
from Modules.lvs_stage_worker_evidence import poll_stage_process_failures, worker_result_events
from Modules.lvs_telemetry_collector import (
    GPU_HOTSPOT_FAIL_C,
    GPU_HOTSPOT_WARN_C,
    GPU_MEMORY_TEMP_FAIL_C,
    GPU_MEMORY_TEMP_WARN_C,
    GPU_THERMAL_THROTTLE_HINT_C,
    TelemetryCollector,
)


_SEGMENT_METRIC_HELPER = SegmentMetricHelper()


def samples_for_stage_window(samples: List[Any], window: Any) -> List[Any]:
    return _SEGMENT_METRIC_HELPER.samples_for_window(samples, window)


def stage_target_gpu_progress_summary(
    orchestrator: Any,
    telemetry: TelemetryCollector,
    stage_processes: List[StageProcess],
    stage_elapsed_seconds: float = 0.0,
) -> str:
    targets = stage_target_gpu_details_from_processes(stage_processes)

    summaries: List[str] = []
    for gpu_index in sorted(targets):
        target = targets[gpu_index]
        live_payloads = [
            payload
            for entry in stage_processes
            if entry.gpu_spec is not None and telemetry_gpu_index(entry.gpu_spec) == gpu_index
            for payload in [orchestrator._read_worker_result(entry, allow_partial=True)]
            if payload
        ]
        planned_states = [
            planned_internal_gpu_worker_state(orchestrator.settings, entry.gpu_spec, stage_elapsed_seconds)
            for entry in stage_processes
            if entry.gpu_spec is not None and telemetry_gpu_index(entry.gpu_spec) == gpu_index
        ]
        metrics = target_gpu_metric_progress_parts(
            telemetry,
            gpu_index,
            vram_total_bytes=gpu_vram_total_bytes_from_payloads(live_payloads),
        )
        target_vram_total = max(
            [
                int(entry.gpu_spec.target_vram_bytes)
                for entry in stage_processes
                if entry.gpu_spec is not None
                and telemetry_gpu_index(entry.gpu_spec) == gpu_index
                and int(entry.gpu_spec.target_vram_bytes or 0) > 0
            ]
            or [0]
        )
        state_details = target_gpu_state_progress_parts(
            live_payloads,
            planned_states,
            target_vram_total=target_vram_total,
        )
        state_details.extend(gpu_api_capacity_progress_parts(live_payloads))
        summaries.append(target_gpu_progress_summary(gpu_index, target, metrics, state_details))
    other_summary = other_gpu_progress_summary(telemetry, targets)
    return stage_gpu_progress_summary(
        summaries,
        other_summary,
        live_system_progress_parts(telemetry),
    )


def stage_target_gpu_utilization_events(
    orchestrator: Any,
    window: Any,
    telemetry: TelemetryCollector,
) -> List[Dict[str, Any]]:
    target_gpus = stage_target_gpu_details_from_worker_dicts(window.gpu_workers_final or window.gpu_workers_initial)
    samples = samples_for_stage_window(telemetry.samples, window)
    source_fields: Dict[str, Dict[str, Any]] = {}
    try:
        source_fields = dict(telemetry.source_map().get("fields") or {})
    except Exception:
        source_fields = {}
    evidence = evaluate_gpu_stage_policy(
        window=window,
        target_gpus=target_gpus,
        samples=samples,
        telemetry_interval_seconds=telemetry.interval_seconds,
        settings=orchestrator.settings,
        source_fields=source_fields,
    )
    window.gpu_evaluation_requirements = dict(evidence.get("requirements") or {})
    window.gpu_evaluation_evidence = evidence
    events: List[Dict[str, Any]] = []
    for evaluation in evidence.get("evaluations", []):
        if not evaluation.get("required"):
            continue
        status = str(evaluation.get("status") or "")
        if status not in {"missed", "insufficient_evidence", "invalid"}:
            continue
        category = (
            "gpu_performance_requirement_missed"
            if status == "missed"
            else "gpu_performance_evidence_insufficient"
        )
        threshold = evaluation.get("minimum_percent")
        required_seconds = evaluation.get("minimum_sustain_seconds")
        events.append(
            create_stability_event(
                category,
                "error",
                window.display_name,
                str(evaluation.get("metric_key") or "gpu_performance"),
                (
                    f"target GPU {evaluation.get('physical_gpu_id')} did not sustain "
                    f"{evaluation.get('metric')} >= {threshold}% for {required_seconds}s"
                    if status == "missed"
                    else f"target GPU {evaluation.get('physical_gpu_id')} performance requirement could not be verified: {evaluation.get('reason')}"
                ),
                dict(evaluation),
            )
        )
    return events


def stage_gpu_backend_effectiveness_events(
    orchestrator: Any,
    window: Any,
    telemetry: TelemetryCollector,
) -> List[Dict[str, Any]]:
    target_gpus = stage_target_gpu_details_from_worker_dicts(window.gpu_workers_final or window.gpu_workers_initial)
    samples = samples_for_stage_window(telemetry.samples, window)
    return gpu_backend_effectiveness_events(
        target_gpus=target_gpus,
        samples=samples,
        stage_name=window.display_name,
        backend_profile_lookup=orchestrator.workload_runner._gpu_3d_backend_catalog_entry,
        gpu_3d_backend_preference=window.gpu_3d_backend_preference,
        gpu_3d_backend_resolved=window.gpu_3d_backend_resolved,
    )


def stage_vram_target_attainment_events(
    orchestrator: Any,
    window: Any,
    telemetry: TelemetryCollector,
) -> List[Dict[str, Any]]:
    samples = samples_for_stage_window(telemetry.samples, window)
    return vram_target_attainment_events(
        worker_results=window.worker_results,
        samples=samples,
        stage_name=window.display_name,
        stage_duration_seconds=window.duration_seconds,
    )


def stage_process_failure_events(
    orchestrator: Any,
    stage_processes: List[StageProcess],
    display_name: str,
) -> List[Dict[str, Any]]:
    return poll_stage_process_failures(
        stage_processes,
        display_name,
        orchestrator.workload_runner._gpu_3d_backend_catalog_entry,
    )


def stage_worker_result_events(
    orchestrator: Any,
    stage_processes: List[StageProcess],
    display_name: str,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    return worker_result_events(
        stage_processes,
        display_name,
        orchestrator.workload_runner._gpu_3d_backend_catalog_entry,
    )


def stage_sensor_events(
    orchestrator: Any,
    window: Any,
    telemetry: TelemetryCollector,
) -> List[Dict[str, Any]]:
    samples = samples_for_stage_window(telemetry.samples, window)
    return build_stage_sensor_events(
        samples=samples,
        analysis_bounds=(window.analysis_start, window.analysis_end),
        stage_name=window.display_name,
        metric_thresholds=telemetry.metric_thresholds,
        abort_on_fail_threshold=orchestrator.settings.abort_on_fail_threshold,
        gpu_thermal_throttle_hint_c=GPU_THERMAL_THROTTLE_HINT_C,
        gpu_hotspot_warn_c=GPU_HOTSPOT_WARN_C,
        gpu_hotspot_fail_c=GPU_HOTSPOT_FAIL_C,
        gpu_memory_temp_warn_c=GPU_MEMORY_TEMP_WARN_C,
        gpu_memory_temp_fail_c=GPU_MEMORY_TEMP_FAIL_C,
    )


def faults_for_stage(faults: List[Dict[str, Any]], window: Any) -> List[Dict[str, Any]]:
    return faults_for_stage_window(faults, window)
