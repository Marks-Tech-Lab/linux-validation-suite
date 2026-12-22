#!/usr/bin/env python3
"""Plain-text run summary rendering for Linux Validation Suite results."""

from __future__ import annotations

from typing import Any, Dict, List
from .lvs_source_review import provenance_from_payload, source_identity, source_identity_text, load_result_source_identity
from .lvs_run_completion_evidence import completion_from_directory, with_completion, execution_completion
from .lvs_native_binary_provenance import native_binary_reviews, native_binary_text


def summary_with_recorded_source(result: Dict[str, Any], result_dir: Any) -> Dict[str, Any]:
    """Ephemeral rendering context; never collect the reviewing machine's source."""
    from pathlib import Path
    return {**with_completion(result, completion_from_directory(Path(result_dir), result)),
            "_recorded_source_review": load_result_source_identity(result_dir, parsed=result, correlate=False)}


class SummaryTextBuilder:
    def __init__(self, app_name: str = "Linux Validation Suite") -> None:
        self.app_name = app_name

    def build(self, result: Dict[str, Any]) -> str:
        if "ExecutionCompletion" not in result:
            result = with_completion(result, execution_completion({}, result))
        report = result.get("ReportSummary") if isinstance(result.get("ReportSummary"), dict) else {}
        metadata = result.get("Metadata") if isinstance(result.get("Metadata"), dict) else {}
        lines: List[str] = []
        title = str(metadata.get("TestName") or result.get("SourceEngine") or self.app_name)
        lines.append("Linux Validation Suite Run Summary")
        lines.append("=" * 34)
        lines.append("")
        lines.append(f"Test: {title}")
        lines.append(f"Result: {report.get('Result') or result.get('Result') or result.get('result') or '-'}")
        lines.append(f"Started: {result.get('Started') or result.get('started') or '-'}")
        lines.append(f"Ended: {result.get('Ended') or result.get('ended') or '-'}")
        lines.append(f"Elapsed: {report.get('Elapsed') or result.get('Elapsed') or result.get('elapsed') or '-'}")
        provenance = provenance_from_payload(result)
        if provenance or (result.get("_recorded_source_review") or {}).get("status", "not_recorded") != "not_recorded":
            identity = result.get("_recorded_source_review") or source_identity(
                provenance, end=result.get("source_provenance_end"), changed=result.get("source_changed_during_run"))
            lines.append(source_identity_text(identity))
        binaries = native_binary_reviews(result)
        if binaries:
            lines.append(native_binary_text(binaries))
        lines.append("")

        from .lvs_report_findings import build_findings, findings_by_stage
        findings = result.get("Findings")
        from .lvs_hardware_diagnostics import DiagnosticResolver, resolve_finding_segments
        resolver = DiagnosticResolver(result)
        resolver.verify(result)
        if not isinstance(findings, dict):
            findings = build_findings(resolve_finding_segments(result.get("Segments") or [], resolver), result.get("SystemInfo") or {},
                                      completion=result.get("ExecutionCompletion"), report_summary=report)
        by_stage = findings_by_stage(findings)
        if None in by_stage:
            lines.append("Run findings")
            lines.append("------------")
            self._append_findings(lines, by_stage[None])
            lines.append("")
        gpu_details = result.get("GpuDetails") or {}
        for detail in gpu_details.get("validation_details", []) if isinstance(gpu_details, dict) else []:
            if not isinstance(detail, dict) or "ReadbackVerificationStatus" not in detail:
                continue
            feasibility = detail.get("AllocationFeasibility") or detail.get("PlannedAllocationFeasibility")
            if isinstance(feasibility, dict) and feasibility:
                lines.append(f"VRAM feasibility {detail.get('TargetId') or '-'}: {feasibility.get('status') or 'unknown'}; "
                             f"nominal plan {feasibility.get('planned_nominal_bytes')} bytes; "
                             f"shortfall {feasibility.get('shortfall_bytes')} bytes (not residency evidence).")
            lines.append(
                f"VRAM {detail.get('Stage', '-')}, {detail.get('TargetId') or '-'}: "
                f"readback {detail['ReadbackVerificationStatus']}; "
                f"requested/assigned/active bytes {detail.get('RequestedTargetBytes')}/"
                f"{detail.get('AssignedTargetBytes')}/{detail.get('ActiveTargetBytes')}; "
                f"nominal bytes {detail.get('NominalAllocatedBytes')}; "
                f"coverage {detail.get('VerificationCoverage')}; "
                f"physical committed bytes {detail.get('PhysicalCommittedBytes')} (None = unavailable)."
            )
        from .lvs_compat_export_helpers import build_storage_temperature_tests
        for drive in build_storage_temperature_tests(result.get("Segments", [])):
            if not any(stage.get("thermal_assessment") for stage in drive["stages"]):
                continue
            overall = drive.get("run_temperatures", {})
            lines.append(f"Drive temperature {drive['device']} ({drive['physical_drive_id']}) | "
                         f"run {drive['run_assessment']}, peak {overall.get('max')} °C, "
                         f"{overall.get('sample_count', 0)} observations")
            for stage in drive["stages"]:
                stats = stage["temperatures"]
                coverage = stage.get("coverage") or {}
                lines.append(f"  {stage['label']} {stage['thermal_assessment']} | "
                             f"min/avg/max {stats.get('Min')}/{stats.get('Avg')}/{stats.get('Max')} °C | "
                             f"start/end {stats.get('Start')}/{stats.get('End')} °C | "
                             f"{stats.get('SampleCount', 0)} observations, "
                             f"{coverage.get('ObservedRows', 0)}/{coverage.get('TotalRows', 0)} rows | "
                             f"Thermal Assist {'exercised' if stage.get('thermal_assist_exercised') else 'execution unconfirmed' if stage.get('thermal_assist_exercised') is None else 'unexercised'}")
        # Only the auxiliary renderer is contained. Primary summary errors still
        # propagate to the caller rather than fabricating a valid primary report.
        auxiliary_lines = []
        try:
            from .lvs_storage_thermal_reporting import activity_projection, activity_status
            for segment in result.get("Segments", []):
                thermal = segment.get("StorageThermal") if isinstance(segment, dict) else None
                if thermal:
                    status = activity_status(activity_projection(thermal))
                    coverage = thermal.get("coverage") or {}
                    exercised = len(coverage.get("exercised", thermal.get("executed_devices", [])))
                    auxiliary_lines.append(
                        f"Storage Thermal Assist {segment.get('Label', '-')}: {status}. "
                        f"Exercised drives: {exercised}."
                    )
                    if coverage.get("unconfirmed"):
                        auxiliary_lines[-1] += f" Execution unconfirmed for {len(coverage['unconfirmed'])} drive(s)."
            auxiliary = result.get("StorageThermalSummary")
            if isinstance(auxiliary, dict):
                from .lvs_storage_thermal_results import summary_text as thermal_summary_text
                auxiliary_lines.append(thermal_summary_text(auxiliary, include_drive_details=not report.get("StageOutcomes")))
        except Exception as exc:
            from .lvs_storage_thermal_results import reporting_error, reporting_error_text
            auxiliary = reporting_error('combined auxiliary summary rendering', exc)
            result['StorageThermalSummary'] = auxiliary
            auxiliary_lines = [reporting_error_text(auxiliary)]
        lines.extend(auxiliary_lines)
        self._append_stage_summaries(lines, report, result.get("Segments") or [], by_stage)
        self._append_export_contract(lines, result)
        return "\n".join(lines).rstrip() + "\n"

    def _synthesize_department_use_summary(self, report: Dict[str, Any]) -> Dict[str, Any]:
        warnings = report.get("WarningCategoryCounts") if isinstance(report.get("WarningCategoryCounts"), dict) else {}
        errors = report.get("ErrorCategoryCounts") if isinstance(report.get("ErrorCategoryCounts"), dict) else {}
        worker = report.get("GpuWorkerSummary") if isinstance(report.get("GpuWorkerSummary"), dict) else {}
        worker_count = int(worker.get("WorkerResultCount") or 0)
        worker_success = int(worker.get("SuccessfulWorkerResultCount") or 0)
        worker_failures = int(worker.get("WorkerFailureCount") or 0)
        skipped = int(report.get("SkippedStageCount") or 0)
        result = str(report.get("Result") or "").strip().lower()
        blocking = bool(errors or worker_failures or skipped or result in {"aborted", "manually_aborted", "manual_abort", "error", "failed", "fail"})
        if blocking:
            status = "not_ready"
            decision = "Do not use as a passing department validation until the blocking item is resolved."
        elif warnings:
            status = "ready_with_warnings"
            decision = "Usable for department validation with documented non-blocking warnings."
        else:
            status = "ready"
            decision = "Usable for department validation."
        caveats = [f"{self._format_issue_category(key)} ({value})" for key, value in sorted(warnings.items())]
        if skipped:
            caveats.append(f"{skipped} requested stage(s) were skipped")
        notes = []
        if "gpu_vram_telemetry_discrepancy" in warnings:
            notes.append(
                "Compare assigned coverage, worker errors and sampled readback with device telemetry; nominal allocation does not establish physical residency."
            )
        if "gpu_thermal_throttle_zone" in warnings or "gpu_temperature" in warnings:
            notes.append("Review cooling, airflow, and ambient conditions for thermal warnings.")
        if not notes and status == "ready":
            notes.append("No warning or error categories were reported.")
        return {
            "Status": status,
            "Decision": decision,
            "Blocking": blocking,
            "Confidence": "worker_verified" if worker_count and worker_count == worker_success and not worker_failures else "telemetry_only_or_cpu_memory",
            "WorkerResultCount": worker_count,
            "SuccessfulWorkerResultCount": worker_success,
            "WorkerFailureCount": worker_failures,
            "VerificationPasses": int(worker.get("VerificationPasses") or 0),
            "PrimaryCaveats": caveats,
            "OperatorNotes": notes,
        }

    def _append_findings(self, lines: List[str], groups, indent="") -> None:
        from .lvs_report_findings import finding_lines
        for group in groups:
            lines.append(f"{indent}{group['label']} ({group['count']})")
            for item in group["items"]:
                lines.extend(indent + "  " + line for line in finding_lines(item, group["category"]))

    def _append_stage_summaries(self, lines: List[str], report: Dict[str, Any], segments=(), by_stage=None) -> None:
        stage_outcomes = report.get("StageOutcomes") if isinstance(report.get("StageOutcomes"), list) else []
        by_stage = by_stage or {}
        stage_numbers = sorted(set(range(1, len(stage_outcomes) + 1))
                               | {number for number in by_stage if number is not None})
        if not stage_numbers:
            return
        lines.append("Stages")
        lines.append("------")
        for index in stage_numbers:
            segment = segments[index - 1] if index <= len(segments) else {}
            if not isinstance(segment, dict):
                segment = {}
            stage = stage_outcomes[index - 1] if index <= len(stage_outcomes) else segment
            if not isinstance(stage, dict):
                stage = {}
            label = stage.get("Label") or segment.get("Label") or segment.get("DisplayName") or segment.get("TestType") or f"Stage {index}"
            lines.append(f"{index}. {label}")
            lines.append(f"   Verdict: {stage.get('Verdict') or '-'}")
            self._append_findings(lines, by_stage.get(index, []), "   ")
            if index > len(stage_outcomes):
                continue
            if index <= len(segments) and isinstance(segments[index - 1], dict):
                from .lvs_storage_thermal_reporting import activity_projection, activity_text
                thermal = segments[index - 1].get("StorageThermal")
                if thermal and thermal.get("requested") is not False:
                    lines.extend("   " + line for line in activity_text(activity_projection(thermal)))
            purpose = self._format_stage_purpose(stage.get("PrimaryPurpose"))
            backend_confidence = self._format_stage_purpose(stage.get("BackendConfidence"))
            if purpose != "-":
                lines.append(f"   Purpose: {purpose}")
            if backend_confidence != "-":
                lines.append(f"   Backend selection confidence: {backend_confidence}")
            analysis = stage.get("AnalysisEvidence") if isinstance(stage.get("AnalysisEvidence"), dict) else {}
            analysis_intent = str(analysis.get("intent") or "")
            if analysis_intent:
                analysis_quality = str(analysis.get("quality") or "not_assessed")
                usable_seconds = analysis.get("usable_duration_seconds")
                usable_samples = analysis.get("usable_sample_count")
                usable_text = f"; usable: {usable_seconds:.2f}s" if isinstance(usable_seconds, (int, float)) else ""
                sample_text = f"; samples: {usable_samples}" if isinstance(usable_samples, int) else ""
                lines.append(
                    f"   Analysis: {analysis_intent} / {analysis_quality}{usable_text}{sample_text}"
                )
            lines.append(f"   Targeted GPUs: {stage.get('TargetedGpuCount', 0)}")
            caveats = int(stage.get("ReportOnlyThresholdWouldWarnCount") or 0)
            if caveats:
                lines.append(f"   Report-only threshold caveats: {caveats}")
            insufficient = int(stage.get("ReportOnlyThresholdInsufficientEvidenceCount") or 0)
            if insufficient:
                lines.append(f"   Suppressed threshold recommendations: {insufficient}")
            coverage_notes = stage.get("CoverageNotes") if isinstance(stage.get("CoverageNotes"), list) else []
            if not coverage_notes:
                coverage_notes = self._synthesize_stage_coverage_notes(stage)
            for note in coverage_notes:
                note_text = str(note or "").strip()
                if note_text:
                    lines.append(f"   Coverage note: {note_text}")
            sidecar_line = self._format_intel_gpu_top_sidecar(stage.get("IntelGpuTopSidecar"))
            if sidecar_line:
                lines.append(f"   Intel sidecar: {sidecar_line}")
            highlights = stage.get("GpuHighlights") if isinstance(stage.get("GpuHighlights"), list) else []
            for highlight in highlights:
                if isinstance(highlight, dict):
                    lines.append(f"   - {self._format_gpu_highlight(highlight)}")
        lines.append("")

    def _synthesize_stage_coverage_notes(self, stage: Dict[str, Any]) -> List[str]:
        purpose = str(stage.get("PrimaryPurpose") or "").strip().lower()
        label = str(stage.get("Label") or "").strip().lower()
        if purpose != "gpu_plus_vram_saturation" and not ("gpu" in label and "vram" in label):
            return []
        highlights = stage.get("GpuHighlights") if isinstance(stage.get("GpuHighlights"), list) else []
        vram_omitted = []
        for highlight in highlights:
            if not isinstance(highlight, dict):
                continue
            workloads = list(highlight.get("Workloads", []) or [])
            if "gpu_3d" not in workloads or "vram" in workloads:
                continue
            vram_omitted.append(str(highlight.get("Name") or f"GPU {highlight.get('GpuIndex', '?')}"))
        if not vram_omitted:
            return []
        return [
            "Separate concurrent VRAM worker omitted for "
            + ", ".join(vram_omitted)
            + "; standalone VRAM stage remains the VRAM integrity source for those target(s)."
        ]

    def _format_gpu_highlight(self, highlight: Dict[str, Any]) -> str:
        name = highlight.get("Name") or f"GPU {highlight.get('GpuIndex', '?')}"
        parts = [
            f"busy {self._format_range(highlight.get('UsageAvg'), highlight.get('UsageMax'), '%')}"
        ]
        power = self._format_range(highlight.get("PowerAvgW"), highlight.get("PowerMaxW"), "W")
        if power != "-":
            parts.append(f"power {power}")
        memory_busy = self._format_range(highlight.get("MemoryBusyAvg"), highlight.get("MemoryBusyMax"), "%")
        if memory_busy != "-":
            parts.append(f"mem busy {memory_busy}")
        vram = self._format_value(highlight.get("VramUsedMaxGB"), "GiB")
        if vram != "-":
            parts.append(f"vram max {vram}")
        allocation = self._format_value(highlight.get("AllocationPercent"), "%")
        if allocation != "-":
            parts.append(f"assigned-target allocation {allocation}")
        verification = highlight.get("VerificationPasses")
        if verification:
            parts.append(f"generic checks {verification}")
        for label, field in (("texture readback checks", "TextureVerificationPasses"), ("render checks", "RenderVerificationPasses")):
            if highlight.get(field) is not None:
                parts.append(f"{label} {highlight[field]}")
        backends = highlight.get("Backends") if isinstance(highlight.get("Backends"), list) else []
        if backends:
            parts.append("backend " + ",".join(str(item) for item in backends if str(item)))
        target_ids = highlight.get("TargetIds") if isinstance(highlight.get("TargetIds"), list) else []
        if target_ids:
            parts.append("target " + ",".join(str(item) for item in target_ids if str(item)))
        return f"{name}: " + "; ".join(parts)

    def _format_stage_purpose(self, value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return "-"
        labels = {
            "gpu_saturation": "GPU compute-stress candidate",
            "gpu_plus_vram_saturation": "GPU compute + VRAM stress candidate",
            "vram_integrity_and_allocation": "VRAM allocation/integrity",
            "vulkan_memory_path_validation": "Vulkan memory-path validation",
            "vulkan_compute_correctness_baseline": "Vulkan compute correctness baseline",
            "gpu_backend_validation": "GPU backend validation",
            "diagnostic_or_smoke": "diagnostic/smoke only",
            "general_validation": "general validation",
            "preferred": "preferred",
            "validated": "validated",
            "validated_explicit": "validated explicit",
            "limited": "limited",
            "diagnostic": "diagnostic",
            "worker_verified": "worker verified",
            "worker_results_present_with_caveats": "worker results present with caveats",
            "telemetry_only_or_cpu_memory": "telemetry only or CPU/memory",
            "not_applicable": "not applicable",
            "none": "none",
            "failed": "failed",
            "high": "high",
            "medium": "medium",
            "experimental": "experimental",
            "unknown": "unknown",
        }
        return labels.get(text, text.replace("_", " "))

    def _format_department_status(self, value: Any) -> str:
        text = str(value or "").strip()
        labels = {
            "ready": "Ready",
            "ready_with_warnings": "Ready with documented warnings",
            "not_ready": "Not ready",
        }
        return labels.get(text, text.replace("_", " ") if text else "-")

    def _format_issue_category(self, value: Any) -> str:
        text = str(value or "").strip()
        labels = {
            "gpu_thermal_throttle_zone": "GPU thermal warning zone",
            "gpu_temperature": "GPU temperature threshold",
            "storage_temperature": "Physical drive thermal validation",
            "gpu_vram_telemetry_discrepancy": "OS VRAM telemetry under-report",
            "gpu_vram_target_attainment": "VRAM allocation target miss",
            "gpu_backend_effectiveness": "GPU backend effectiveness",
            "nvidia_xid": "NVIDIA Xid driver/GPU fault",
            "report_only_threshold_recommendation": "report-only performance recommendation",
            "workload_or_system_error": "workload/system error",
            "skipped_stage": "skipped stage",
        }
        return labels.get(text, text.replace("_", " ") if text else "uncategorized")

    def _format_intel_gpu_top_sidecar(self, sidecar: Any) -> str:
        if not isinstance(sidecar, dict) or not sidecar:
            return ""
        if sidecar.get("Available") is False:
            reason = str(sidecar.get("Reason") or "not available")
            return f"unavailable ({reason})"
        aggregate = sidecar.get("AggregateEngineBusy") if isinstance(sidecar.get("AggregateEngineBusy"), dict) else {}
        if not aggregate:
            return ""
        parts = [
            f"samples {aggregate.get('sample_count', 0)}",
            f"busy {self._format_min_avg_max(aggregate.get('min'), aggregate.get('avg'), aggregate.get('max'), '%')}",
        ]
        below_75 = aggregate.get("samples_below_75_percent")
        below_50 = aggregate.get("samples_below_50_percent")
        idle = aggregate.get("samples_at_or_below_1_percent")
        transitions = aggregate.get("zero_crossing_transitions")
        parts.append(f"lows <75%/{below_75 or 0}, <50%/{below_50 or 0}, <=1%/{idle or 0}")
        if transitions not in (None, ""):
            parts.append(f"zero-cross {transitions}")
        active_engines = sidecar.get("ActiveEngines") if isinstance(sidecar.get("ActiveEngines"), dict) else {}
        if active_engines:
            parts.append("active engines " + ",".join(str(name) for name in sorted(active_engines)))
        return "; ".join(parts)

    def _append_export_contract(self, lines: List[str], result: Dict[str, Any]) -> None:
        contract = result.get("ExportContract") if isinstance(result.get("ExportContract"), dict) else {}
        if not contract:
            return
        lines.append("Export Contract")
        lines.append("---------------")
        lines.append(f"Schema: {contract.get('Schema') or '-'}")
        lines.append(f"Compatibility mode: {contract.get('CompatibilityMode') or '-'}")
        lines.append(f"Requires legacy importer update: {contract.get('RequiresLegacyImporterUpdate')}")
        lines.append("")

    def _format_value(self, value: Any, suffix: str) -> str:
        if value is None:
            return "-"
        try:
            return f"{float(value):.2f}{suffix}"
        except Exception:
            return f"{value}{suffix}"

    def _format_range(self, avg: Any, max_value: Any, suffix: str) -> str:
        if avg is None and max_value is None:
            return "-"
        avg_text = self._format_value(avg, suffix) if avg is not None else "-"
        max_text = self._format_value(max_value, suffix) if max_value is not None else "-"
        return f"avg {avg_text} / max {max_text}"

    def _format_min_avg_max(self, min_value: Any, avg: Any, max_value: Any, suffix: str) -> str:
        min_text = self._format_value(min_value, suffix) if min_value is not None else "-"
        avg_text = self._format_value(avg, suffix) if avg is not None else "-"
        max_text = self._format_value(max_value, suffix) if max_value is not None else "-"
        return f"min {min_text} / avg {avg_text} / max {max_text}"
