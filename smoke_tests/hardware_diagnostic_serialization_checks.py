"""Lossless report references and multi-section GHES evidence."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from Modules.lvs_faults import LinuxFaultCollector
from Modules.lvs_hardware_diagnostics import (
    compact_compatibility, compact_extended, compact_manifest, DiagnosticResolver,
    REFERENCE, original_event,
)
from Modules.lvs_report_findings import build_findings, findings_by_stage
from Modules.lvs_profile_report_artifacts import atomic_preflight_json


def run_hardware_diagnostic_serialization_checks():
    prefix = "2026-12-21T15:29:58-05:00 host kernel: {95}[Hardware Error]: "
    lines = [prefix + line for line in (
        "Hardware error from APEI Generic Hardware Error Source: 516",
        "event severity: corrected",
        "Error 0, type: corrected", "section_type: PCIe error",
        "port_type: 6, downstream switch port", "device_id: 0000:72:00.0",
        "aer_cor_status: 0x00001000, aer_cor_mask: 0x00002000",
        "Error 1, type: corrected", "section_type: PCIe error",
        "device_id: 0000:73:00.0", "aer_cor_status: 0x00000001, aer_cor_mask: 0x00000000",
        "Error 2, type: corrected", "section_type: PCIe error",
        "device_id: 0000:73:00.0", "aer_cor_status: 0x00000001, aer_cor_mask: 0x00000000",
    )]
    event = LinuxFaultCollector()._collect_from_lines(lines, source="kernel", boot_scope="current")[0]
    event2 = LinuxFaultCollector()._collect_from_lines(
        [line.replace("{95}", "{96}").replace("15:29:58", "15:30:01") for line in lines],
        source="kernel", boot_scope="current")[0]
    inventory = {"Hardware": {"Storage": [{"Model": "Example NVMe",
        "PcieLink": {"PciSlot": "0000:73:00.0", "SysfsPath": "/sys/0000:72:00.0/0000:73:00.0"}}]}}
    segments = [{"Label": "First", "Verdict": "fail", "SystemFaults": [event],
                 "FailureReasons": [event["message"]], "StabilityInterpretation": {"Reasons": [event["message"], "other"]},
                 "WorkerResults": [{"threads": 256, "verify_passes": 123}]},
                {"Label": "Second", "Verdict": "fail", "SystemFaults": [event2],
                 "FailureReasons": [event2["message"]]}]
    findings = build_findings(segments, inventory)
    group = findings["groups"][0]
    assert (group["count"], group["section_count"], len(group["items"])) == (2, 6, 1)
    item = group["items"][0]
    assert "Replay Timer Timeout" in item["error_class"] and "Receiver Error" in item["error_class"]
    assert "0000:72:00.0" in item["error_class"] and "0000:73:00.0" in item["error_class"]
    assert findings["raw_evidence"][0]["hardware_sections"][1]["section_numbers"] == [1, 2]
    assert findings_by_stage(findings)[1][0]["section_count"] == 3

    windows = [{"system_faults": segment["SystemFaults"], "failure_reasons": segment["FailureReasons"],
                "verdict": "fail", "worker_results": segment.get("WorkerResults", [])} for segment in segments]
    original = {"Findings": findings, "Segments": segments, "SegmentDetails": {"stage_1": windows[0]},
                "Metadata": {"Stability": {"FailureEvents": [event, event2]}},
                "Stability": {"FailureEvents": [event, event2]}, "Result": "Failed"}
    original_copy = deepcopy(original)
    compact = compact_compatibility(original)
    assert original == original_copy
    assert compact["Segments"][0]["WorkerResults"] == segments[0]["WorkerResults"]
    assert compact["Result"] == "Failed" and "raw_lines" not in compact["Segments"][0]["SystemFaults"][0]
    assert REFERENCE in compact["Segments"][0]["SystemFaults"][0]
    assert compact["Segments"][0]["FailureReasons"][0] == compact["Segments"][0]["SystemFaults"][0]["message"]
    assert compact["Segments"][0]["StabilityInterpretation"]["Reasons"][1] == "other"
    canonical = compact["Findings"]["raw_evidence"][0]
    assert canonical["event"]["raw_lines"] == lines and original_event(canonical["event"]) == event
    assert compact["Findings"]["groups"] == findings["groups"]
    manifest = compact_manifest({"stage_windows": windows, "executed_plan": windows,
                                 "events": [event, event2], "error_events": [event, event2], "verdict": "fail"})
    extended = compact_extended({"stage_windows": windows, "compatibility_export": compact})
    for payload in (compact, manifest, extended):
        # Serialize and reopen independently, including moved folders.
        reopened = json.loads(json.dumps(payload))
        DiagnosticResolver(reopened).verify(reopened)
    assert compact_manifest(manifest) == manifest
    assert compact_compatibility(compact) == compact
    assert compact_extended(extended) == extended
    assert DiagnosticResolver(manifest).resolve(manifest["error_events"][0]) == event
    assert DiagnosticResolver(extended).resolve(extended["stage_windows"][1]["system_faults"][0]) == event2
    assert DiagnosticResolver(compact).resolve(compact["Segments"][0]["SystemFaults"][0]) == event
    assert DiagnosticResolver(compact).resolve_reason(compact["Segments"][0]["FailureReasons"][0]) == event["message"]
    for mutate in (
        lambda doc: doc["Findings"]["raw_evidence"].pop(),
        lambda doc: doc["Findings"]["raw_evidence"][0]["event"]["raw_lines"].pop(),
        lambda doc: doc["Segments"][0]["SystemFaults"][0][REFERENCE].update(index=999),
        lambda doc: doc["Findings"]["groups"][0]["items"][0]["evidence_indices"].append(0),
        lambda doc: doc["Segments"][0]["FailureReasons"].__setitem__(0, "wrong [hardware diagnostic " + "0" * 64 + "]"),
    ):
        corrupt = deepcopy(compact); mutate(corrupt)
        try:
            DiagnosticResolver(corrupt).verify(corrupt)
        except ValueError:
            from Modules.lvs_export_contract import validate_export_contract_compatibility
            check = validate_export_contract_compatibility(corrupt)
            assert any(issue["category"] == "hardware_diagnostic_evidence" for issue in check["issues"])
        else:
            raise AssertionError("Missing or corrupted diagnostic evidence was accepted")
    with TemporaryDirectory() as root:
        path = Path(root) / "result.json"
        atomic_preflight_json(path, compact, ordinary_permissions=True)
        path.chmod(0o640)
        atomic_preflight_json(path, compact, ordinary_permissions=True)
        assert path.stat().st_mode & 0o777 == 0o640
        before = path.read_bytes()
        def fail_after_partial(value, stream, **kwargs):
            stream.write('{"partial":')
            raise OSError("simulated interrupted write")
        with patch("Modules.lvs_profile_report_artifacts.json.dump", side_effect=fail_after_partial):
            try:
                atomic_preflight_json(path, manifest, ordinary_permissions=True)
            except OSError:
                pass
            else:
                raise AssertionError("interrupted write unexpectedly succeeded")
        assert path.read_bytes() == before and list(path.parent.iterdir()) == [path]
