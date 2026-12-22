"""Presentation-only findings shared by native and compatibility reports."""

from __future__ import annotations

import json
import re
from collections import defaultdict

from .lvs_faults import LinuxFaultCollector
from .lvs_hardware_diagnostics import HARDWARE_CATEGORIES as _HARDWARE_CATEGORIES, record_digest

CONTRACT_ID = "linux_validation_suite.report_findings"
CATEGORIES = {
    "hardware_errors": "Hardware errors",
    "computational_errors": "Computational errors",
    "workload_execution_errors": "Workload execution errors",
    "warnings": "Warnings",
    "incomplete_evidence": "Incomplete evidence",
}
_BDF = r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]"
# Linux UAPI pci_regs.h, PCI_ERR_COR_* and PCI_ERR_UNC_* status bits.
_CORRECTED = {
    0x1: "Receiver Error", 0x40: "Bad TLP", 0x80: "Bad DLLP",
    0x100: "Replay Number Rollover", 0x1000: "Replay Timer Timeout",
    0x2000: "Advisory Non-Fatal", 0x4000: "Corrected Internal",
    0x8000: "Header Log Overflow",
}
_UNCORRECTED = {
    0x1: "Undefined Error", 0x10: "Data Link Protocol Error", 0x20: "Surprise Down",
    0x1000: "Poisoned TLP", 0x2000: "Flow Control Protocol Error",
    0x4000: "Completion Timeout", 0x8000: "Completer Abort",
    0x10000: "Unexpected Completion", 0x20000: "Receiver Overflow",
    0x40000: "Malformed TLP", 0x80000: "ECRC Error",
    0x100000: "Unsupported Request", 0x200000: "ACS Violation",
    0x400000: "Internal Error",
}


def _text(value):
    return str(value or "").strip().replace("—", "-")


def _inventory(system_info):
    hardware = (system_info or {}).get("Hardware") or {}
    inventory = defaultdict(list)
    for kind in ("Storage", "Gpu"):
        for row in hardware.get(kind) or []:
            if not isinstance(row, dict):
                continue
            link = row.get("PcieLink") or {}
            slot = _text(link.get("PciSlot") or row.get("PcieSlot")).lower()
            if not re.fullmatch(_BDF, slot):
                continue
            name = _text(row.get("Model") or row.get("Name"))
            path = re.findall(_BDF, _text(link.get("SysfsPath")).lower())
            inventory[slot].append((name, tuple(path) if path and path[-1] == slot else ()))
    return inventory


def _device(slot, inventory, fallback=None):
    if not slot:
        return None
    names = {name for name, _ in inventory.get(slot, ()) if name}
    return {"pci_address": slot, "name": next(iter(names)) if len(names) == 1 else fallback}


def _hardware_finding(event, inventory):
    raw = "\n".join(event.get("raw_lines") or [_text(event.get("message"))])
    native_category = event.get("category")
    ghes = native_category in {"apei", "ghes"} or bool(re.search(r"APEI|GHES|\{\d+\}\[Hardware Error\]", raw, re.I))
    pcie = (event.get("hardware_error_type") == "pcie"
            or native_category in {"pcie_aer", "aer"}
            or bool(re.search(r"PCIe|PCI Express|aer_cor_status", raw, re.I)))
    source = ("APEI/GHES" if ghes else "AER" if pcie else
              "MCE" if native_category == "mce" or re.search(r"\bmce:|machine check", raw, re.I) else
              "EDAC" if native_category == "edac" or re.search(r"\bEDAC\b", raw, re.I) else
              "WHEA" if event.get("category") == "whea" else "Kernel hardware report")
    severity = event.get("hardware_severity") or "unknown"
    if severity == "unknown":
        # Historical MCE/EDAC messages may state the severity directly.
        if re.search(r"\buncorrected\b|\buncorrectable\b|\bUE\b", raw, re.I):
            severity = ("uncorrected_nonfatal" if re.search(r"non[- ]fatal", raw, re.I)
                        else "uncorrected_fatal" if re.search(r"\bfatal\b", raw, re.I)
                        else "uncorrected")
        elif re.search(r"\bcorrected\b|\bcorrectable\b|\bCE\b", raw, re.I):
            severity = "corrected"
    reporting = associated = None
    error_class = source + " hardware error"
    discriminator = _text(event.get("message")).splitlines()[0] if event.get("message") else source
    discriminator = re.sub(r"^.*?kernel:\s*", "", discriminator)
    if pcie:
        report_match = re.search(r"device_id:\s*(" + _BDF + r")", raw, re.I)
        if not report_match and not ghes:
            report_match = re.search(r"(" + _BDF + r")", raw, re.I)
        slot = report_match.group(1).lower() if report_match else None
        port = re.search(r"port_type:\s*\d+,\s*([^\n]+)", raw, re.I)
        port_name = _text(port.group(1)) if port else None
        reporting = _device(slot, inventory, port_name)
        endpoint = re.search(r"(?:error(?: message)? received(?: from)?\s*:?\s*)(" + _BDF + r")", raw, re.I)
        if endpoint and endpoint.group(1).lower() != slot:
            associated = _device(endpoint.group(1).lower(), inventory)
        elif slot and port_name and "downstream" in port_name.lower():
            # Only a unique, explicitly recorded immediate downstream endpoint
            # establishes this association. A matching bus number alone does not.
            candidates = {bdf for bdf, rows in inventory.items()
                          if any(len(path) >= 2 and path[-2] == slot for _, path in rows)}
            if len(candidates) == 1:
                associated = _device(next(iter(candidates)), inventory)
        corrected = severity == "corrected"
        register = "aer_" + ("cor" if corrected else "uncor")
        status = re.search(register + r"_status:\s*(0x[0-9a-f]+)", raw, re.I)
        mask = re.search(register + r"_mask:\s*(0x[0-9a-f]+)", raw, re.I)
        if not status and not ghes:
            status = re.search(r"error status/mask=([0-9a-f]+)", raw, re.I)
            mask = re.search(r"error status/mask=[0-9a-f]+/([0-9a-f]+)", raw, re.I)
        bits = int(status.group(1), 16) if status else None
        if bits is not None and mask:
            bits &= ~int(mask.group(1), 16)
        if bits and (corrected or severity.startswith("uncorrected")):
            mapping = _CORRECTED if corrected else _UNCORRECTED
            names = [name for bit, name in mapping.items() if bits & bit]
            unknown = bits & ~sum(mapping)
            if unknown:
                names.append(f"status bits 0x{unknown:x}")
            error_class = "PCIe " + ", ".join(names)
            discriminator = f"{bits:x}"
        elif re.search(r"\bRxErr\b", raw):
            error_class = "PCIe Receiver Error"
            discriminator = "1"
        else:
            error_class = "PCIe error"
            if bits:
                error_class += f" (status 0x{bits:x})"
    else:
        # Preserve explicit reporting identities without attributing a defect.
        cpu = re.search(r"\bCPU\s*(\d+)\b", raw, re.I) if source == "MCE" else None
        controller = re.search(r"\bMC(\d+)\b", raw, re.I) if source == "EDAC" else None
        if cpu or controller:
            reporting = {"pci_address": None, "name": f"CPU {cpu.group(1)}" if cpu
                         else f"Memory controller {controller.group(1)}"}
        error_class = discriminator or error_class
    return {
        "category": "hardware_errors", "error_class": _text(error_class),
        "severity": severity, "source": source,
        "reporting_device": reporting, "associated_device": associated,
        "discriminator": discriminator,
    }


def _ghes_sections(event, inventory):
    """Classify every numbered section while preserving one report occurrence."""
    lines = event.get("raw_lines") or []
    starts = []
    for index, line in enumerate(lines):
        match = re.search(r"\[Hardware Error\]:\s*Error (\d+), type:\s*([^\n]+)", line, re.I)
        if match:
            starts.append((index, int(match.group(1)), match.group(2).strip().lower()))
    conditions = {}
    for position, (start, number, severity) in enumerate(starts):
        stop = starts[position + 1][0] if position + 1 < len(starts) else len(lines)
        section_lines = lines[start:stop]
        reported = {"corrected": "corrected", "recoverable": "uncorrected_nonfatal",
                    "fatal": "uncorrected_fatal", "uncorrected": "uncorrected",
                    "uncorrected (fatal)": "uncorrected_fatal",
                    "uncorrected (non-fatal)": "uncorrected_nonfatal"}.get(severity, "unknown")
        section = _hardware_finding({**event, "raw_lines": section_lines, "hardware_error_type": None,
                                     "message": section_lines[0], "hardware_severity": reported}, inventory)
        section_type = next((line.split("section_type:", 1)[1].strip() for line in section_lines
                             if "section_type:" in line), None)
        if section_type and not section["error_class"].startswith("PCIe"):
            section["error_class"] = section_type
        section.pop("category")
        section.pop("discriminator")
        registers = {}
        for line in section_lines:
            for key, value in re.findall(r"(aer_(?:cor|uncor)_(?:status|mask|severity)):\s*(0x[0-9a-f]+)", line, re.I):
                registers[key] = value
        fields = {**section, "registers": registers}
        key = json.dumps(fields, sort_keys=True)
        conditions.setdefault(key, {**fields, "section_numbers": []})["section_numbers"].append(number)
    return list(conditions.values())


def _device_label(device):
    if not device:
        return "Unavailable"
    name, address = device.get("name"), device.get("pci_address")
    return f"{name} ({address})" if name and address else name or address or "Unavailable"


def _hardware_report(event, inventory):
    finding = _hardware_finding(event, inventory)
    sections = _ghes_sections(event, inventory)
    if sections:
        # Group reports by their set of conditions, never by the number of
        # repeated numbered sections or by a first-section approximation.
        conditions = [{k: v for k, v in section.items() if k != "section_numbers"} for section in sections]
        unique = {}
        for section in conditions:
            key = json.dumps({k: v for k, v in section.items() if k != "registers"}, sort_keys=True)
            unique[key] = section
        conditions = [unique[key] for key in sorted(unique)]
        finding["discriminator"] = json.dumps(sorted(unique))
        if len(conditions) == 1:
            section = conditions[0]
            finding.update({k: section[k] for k in ("error_class", "reporting_device", "associated_device")})
        else:
            descriptions = []
            for section in conditions:
                desc = f"{section['error_class']} - {_device_label(section['reporting_device'])}"
                if section["associated_device"]:
                    desc += f" (associated: {_device_label(section['associated_device'])})"
                desc += f" [{section['severity'].replace('_', ' ')}]"
                descriptions.append(desc)
            finding["error_class"] = "; ".join(descriptions)
            devices = {json.dumps(section["reporting_device"], sort_keys=True) for section in conditions}
            associated = {json.dumps(section["associated_device"], sort_keys=True) for section in conditions}
            finding["reporting_device"] = (conditions[0]["reporting_device"] if len(devices) == 1
                                           else {"name": "Multiple reporting devices", "pci_address": None})
            finding["associated_device"] = conditions[0]["associated_device"] if len(associated) == 1 else None
    return finding, sections


def _ordinary_finding(event, inventory):
    category = str(event.get("category") or "unspecified")
    severity = str(event.get("severity") or "unknown").lower()
    details = event.get("details") if isinstance(event.get("details"), dict) else {}
    message = _text(event.get("message")).splitlines()[0] if event.get("message") else category.replace("_", " ")
    if event.get("source") in {"kernel", "kernel_previous_boot"}:
        message = re.sub(r"^.*?kernel:\s*", "", message)
    incomplete = (category in {"worker_verification_missing", "worker_cleanup_incomplete",
                              "analysis_evidence_insufficient", "gpu_performance_evidence_insufficient",
                              "execution_completion", "telemetry_summary_source", "thermal_evidence_unconfirmed",
                              "missing_diagnostic_evidence", "skipped_stage"}
                  or "insufficient_evidence" in category or "missing_evidence" in category)
    mismatch_keys = [key for key, value in details.items()
                     if type(value) is int and value > 0 and "mismatch" in key]
    mismatch = bool(mismatch_keys)
    first_error = details.get("first_error") or {}
    error_kind = first_error.get("kind") if isinstance(first_error, dict) else None
    error_kind = str(error_kind or details.get("first_error_kind") or "")
    mismatch = mismatch or any(word in error_kind.lower() for word in ("mismatch", "canary", "checksum"))
    if incomplete:
        group = "incomplete_evidence"
    elif severity == "warning":
        group = "warnings"
    elif category == "verification_error" and mismatch:
        group = "computational_errors"
    else:
        group = "workload_execution_errors"
    slot = _text(details.get("target_pci_slot") or details.get("pci_slot") or details.get("target_slot")
                 or details.get("target_id") or details.get("physical_gpu_id")).lower()
    slot = slot.removeprefix("pci:")
    device = _device(slot, inventory) if re.fullmatch(_BDF, slot) else None
    # Metric identity and worker target keep otherwise identical faults on
    # different hardware separate even when a PCI address was not captured.
    target = details.get("target_id") or details.get("physical_gpu_id") or details.get("metric")
    if target is None and details.get("gpu_index") is not None:
        target = f"GPU index {details['gpu_index']}"
    if device is None and target is not None:
        device = {"pci_address": None, "name": _text(target)}
    if category == "verification_error" and mismatch:
        message = (error_kind.replace("_", " ").capitalize() if error_kind else
                   ", ".join(key.removesuffix("_count").replace("_", " ").capitalize()
                             for key in sorted(mismatch_keys)))
    return {"category": group, "error_class": message, "severity": severity,
            "source": _text(event.get("source")) or None, "reporting_device": device,
            "associated_device": None, "discriminator": category}


def finding_segments(segments, windows):
    """Use recorded stage events with parsed analysis diagnostics."""
    result = []
    for index, window in enumerate(windows):
        raw = window if isinstance(window, dict) else vars(window)
        segment = dict(segments[index]) if index < len(segments) else {}
        for output_key, input_key in (
            ("ErrorEvents", "error_events"), ("SystemFaults", "system_faults"),
            ("FailureReasons", "failure_reasons"), ("Verdict", "verdict"),
            ("AnalysisEvidence", "analysis_evidence"), ("GpuEvaluationEvidence", "gpu_evaluation_evidence"),
            ("StorageThermal", "storage_thermal_summary"),
        ):
            if input_key in raw:
                segment[output_key] = raw[input_key]
        result.append(segment)
    return result or segments


def build_findings(segments, system_info, *, run_events=(), skipped_stages=(), completion=None, report_summary=None):
    """Group recorded observations; do not derive or alter a grading verdict."""
    inventory = _inventory(system_info)
    observations = []
    stage_events = set()
    def signature(event):
        # Identical stage and run mirrors represent one observation. Retain
        # differing target/evaluation details even at the same timestamp.
        return record_digest(event)
    for index, segment in enumerate(segments, 1):
        if not isinstance(segment, dict):
            continue
        events = [event for event in [*(segment.get("ErrorEvents") or []), *(segment.get("SystemFaults") or [])]
                  if isinstance(event, dict)]
        observed_messages = {str(event.get("message") or "") for event in events}
        stage_events.update(signature(event) for event in events)
        for event in events:
            observed_messages.update(event.get("raw_lines") or [])
        for reason in segment.get("FailureReasons") or []:
            if (str(segment.get("Verdict") or "").lower() in {"fail", "failed", "unstable", "aborted"}
                    and reason and reason not in observed_messages):
                events.append({"category": "stage_failure", "severity": "error", "message": reason,
                               "source": "stage"})
                observed_messages.add(reason)
        if str(segment.get("Verdict") or "").lower() in {"fail", "failed", "unstable"} and not events:
            events.append({"category": "missing_diagnostic_evidence", "severity": "error",
                           "message": "Stage failure details unavailable", "source": "stage"})
        analysis = segment.get("AnalysisEvidence") or {}
        if analysis.get("quality") in {"insufficient", "invalid"}:
            events.append({"category": "analysis_evidence_insufficient", "severity": "warning",
                           "message": "Telemetry analysis evidence insufficient", "source": "analysis",
                           "details": analysis})
        for evaluation in (segment.get("GpuEvaluationEvidence") or {}).get("evaluations") or []:
            if evaluation.get("status") in {"insufficient_evidence", "invalid"}:
                events.append({"category": "gpu_performance_evidence_insufficient", "severity": "warning",
                               "message": "GPU performance evidence insufficient", "source": "GPU evaluation",
                               "details": evaluation})
        recommendations = (segment.get("StabilityInterpretation") or {}).get("ThresholdRecommendations") or {}
        if recommendations.get("StrictModeApplied"):
            for check in recommendations.get("Checks") or []:
                if check.get("Result") == "would_warn":
                    events.append({"category": "strict_threshold_recommendation", "severity": "warning",
                                   "message": "Strict recommendation missed: " + _text(check.get("Name") or check.get("Metric") or "threshold check"),
                                   "source": "analysis", "details": check})
        thermal = segment.get("StorageThermal") or {}
        if thermal.get("io_admission_state") == "unconfirmed" or thermal.get("cleanup_confirmed") is False:
            events.append({"category": "thermal_evidence_unconfirmed", "severity": "error",
                           "message": "Thermal Assist terminal or cleanup evidence unconfirmed",
                           "source": "Thermal Assist", "scope": "auxiliary",
                           "details": {"io_admission_state": thermal.get("io_admission_state"),
                                       "cleanup_confirmed": thermal.get("cleanup_confirmed"),
                                       "failure": thermal.get("failure")}})
        observations.append((index, events))
    unmatched = [event for event in run_events if isinstance(event, dict)
                 and signature(event) not in stage_events]
    for stage in skipped_stages:
        unmatched.append({"category": "skipped_stage", "severity": "warning",
                          "message": "Requested stage skipped: " + _text(stage.get("label") or stage.get("stage_id")),
                          "source": "run", "details": stage})
    if not stage_events and not unmatched and report_summary:
        if any(report_summary.get(key) for key in ("ErrorCount", "WarningCount", "ErrorCategoryCounts", "WarningCategoryCounts")):
            unmatched.append({"category": "missing_diagnostic_evidence", "severity": "warning",
                              "message": "Recorded error or warning details unavailable", "source": "ReportSummary",
                              "details": {key: report_summary.get(key) for key in
                                          ("ErrorCount", "WarningCount", "ErrorCategoryCounts", "WarningCategoryCounts")}})
    if completion and not completion.get("complete"):
        unmatched.append({"category": "execution_completion", "severity": "warning",
                          "message": _text(completion.get("reason")) or "Run completion evidence unavailable",
                          "source": "run"})
    observations.append((None, unmatched))

    grouped = {key: {} for key in CATEGORIES}
    raw_evidence = []
    seen_kernel_records = set()
    for stage_number, events in observations:
        # Older GHES exports stored each line as a separate hardware event.
        # Reuse the established record collector without changing their verdicts.
        legacy = defaultdict(list)
        kept = []
        seen = set()
        for event in events:
            key = signature(event)
            if key in seen:
                continue
            seen.add(key)
            if (event.get("category") in _HARDWARE_CATEGORIES and not event.get("raw_lines")
                    and not event.get("hardware_severity") and isinstance(event.get("message"), str)
                    and (event.get("category") == "pcie_aer"
                         or re.search(r"\{\d+\}\[Hardware Error\]", str(event.get("message") or "")))):
                legacy[(event.get("source") or "kernel", event.get("boot_scope") or "current")].append(event)
            else:
                kept.append(event)
        for (source, boot_scope), records in legacy.items():
            lines = [event["message"] for event in records]
            collected = LinuxFaultCollector()._collect_from_lines(lines, source=source, boot_scope=boot_scope)
            retained_lines = {line for event in collected for line in event.get("raw_lines", [event["message"]])}
            kept.extend(collected)
            kept.extend(event for event in records if event["message"] not in retained_lines)
        for event in kept:
            sections = []
            if event.get("category") in _HARDWARE_CATEGORIES:
                finding, sections = _hardware_report(event, inventory)
            elif str(event.get("severity") or "").lower() in ("error", "warning"):
                finding = _ordinary_finding(event, inventory)
            else:
                continue
            category = finding.pop("category")
            discriminator = finding.pop("discriminator")
            scope = event.get("scope", "primary")
            key = (finding["error_class"], finding["severity"], finding["source"],
                   str(finding["reporting_device"]), str(finding["associated_device"]), discriminator, scope)
            item = grouped[category].setdefault(key, {**finding, "scope": scope, "count": 0,
                                                    "stage_numbers": [], "evidence_indices": []})
            event_stage = stage_number
            if event_stage is None and type(event.get("stage_index")) is int:
                event_stage = event["stage_index"] + 1
            if event_stage is not None and event_stage not in item["stage_numbers"]:
                item["stage_numbers"].append(event_stage)
            if category == "hardware_errors" and event.get("timestamp"):
                record_key = signature(event)
                if record_key in seen_kernel_records:
                    continue
                seen_kernel_records.add(record_key)
            item["count"] += 1
            item["evidence_indices"].append(len(raw_evidence))
            record = {"stage_number": event_stage, "event": event}
            if sections:
                record["hardware_sections"] = sections
                count = sum(len(section["section_numbers"]) for section in sections)
                record["section_count"] = count
                item["section_count"] = item.get("section_count", 0) + count
            raw_evidence.append(record)
    groups = [{"category": kind, "label": label, "count": sum(item["count"] for item in grouped[kind].values()),
               "items": list(grouped[kind].values())}
              for kind, label in CATEGORIES.items() if grouped[kind]]
    for group in groups:
        if any("section_count" in item for item in group["items"]):
            group["section_count"] = sum(item.get("section_count", 0) for item in group["items"])
    return {"contract_id": CONTRACT_ID, "contract_version": 1, "kind": "report_findings",
            "groups": groups, "raw_evidence": raw_evidence}


def findings_by_stage(*contracts):
    """Project run-wide groups onto their recorded stage occurrences for display.

    Evidence references retain the original occurrence and stage location.
    A kernel record mirrored at a stage boundary has one recorded occurrence.
    The unassociated bucket contains only evidence without a stage number.
    """
    by_stage = defaultdict(dict)
    for contract in contracts:
        evidence = contract.get("raw_evidence") or []
        for group in contract.get("groups") or []:
            category = group["category"]
            for item in group["items"]:
                records = defaultdict(list)
                for index in item["evidence_indices"]:
                    record = evidence[index]
                    records[record.get("stage_number")].append((index, record))
                for stage_number, stage_records in records.items():
                    stage_group = by_stage[stage_number].setdefault(
                        category, {"category": category, "label": group["label"], "count": 0, "items": []})
                    stage_group["count"] += len(stage_records)
                    projected = {
                        **item, "count": len(stage_records), "stage_numbers": [stage_number] if stage_number else [],
                        "evidence_indices": [index for index, _ in stage_records],
                        "raw_evidence": [record for _, record in stage_records],
                    }
                    if "section_count" in item:
                        projected["section_count"] = sum(record.get("section_count", 0) for _, record in stage_records)
                        stage_group["section_count"] = stage_group.get("section_count", 0) + projected["section_count"]
                    stage_group["items"].append(projected)
    return {stage: [groups[category] for category in CATEGORIES if category in groups]
            for stage, groups in by_stage.items()}


def finding_lines(item, category):
    """Only concise factual labels; both report renderers use these fields."""
    label = "Warning" if category == "warnings" else "Finding" if category == "incomplete_evidence" else "Error"
    yield label + ": " + item["error_class"]
    severity = {"uncorrected_nonfatal": "Uncorrected (non-fatal)",
                "uncorrected_fatal": "Uncorrected (fatal)",
                "unknown": "Unavailable"}.get(item["severity"], item["severity"].capitalize())
    yield "Severity: " + severity
    yield "Source: " + (item.get("source") or "Unavailable")
    for name, label in (("reporting_device", "Reporting device"), ("associated_device", "Associated device")):
        device = item.get(name)
        if device:
            parts = [device.get("name"), device.get("pci_address")]
            yield label + ": " + (f"{parts[0]} ({parts[1]})" if all(parts) else next((p for p in parts if p), "Unavailable"))
        elif category == "hardware_errors" and name == "reporting_device":
            yield label + ": Unavailable"
    if item.get("scope") == "auxiliary":
        yield "Scope: Auxiliary"
    elif item.get("scope") == "report_metric":
        yield "Scope: Report metric observation"
    if item.get("section_count", 0) > item.get("count", 0):
        yield f"Numbered hardware error sections: {item['section_count']}"
    if item.get("count", 0) > 1:
        yield f"Occurrences: {item['count']}"
