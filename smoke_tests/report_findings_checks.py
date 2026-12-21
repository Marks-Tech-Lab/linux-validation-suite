"""Focused grouped error presentation and compatibility checks."""
import json
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory

from Modules.lvs_faults import LinuxFaultCollector
from Modules.lvs_compat_export_helpers import preserve_legacy_worker_evidence_contract
from Modules.lvs_report_findings import build_findings
from Modules.lvs_report_data import compile_report_data
from Modules.lvs_report_html import render_report_html
from Modules.lvs_summary_text import SummaryTextBuilder


def run_report_findings_checks():
    inventory = {"Hardware": {"Storage": [{
        "Model": "Samsung SSD 990 PRO 4TB",
        "PcieLink": {"PciSlot": "0000:73:00.0",
                     "SysfsPath": "/sys/devices/pci0000:70/0000:71:00.0/0000:72:00.0/0000:73:00.0"},
    }, {"Model": "Unrelated NVMe", "PcieLink": {"PciSlot": "0000:74:00.0",
                                               "SysfsPath": "/sys/devices/0000:72:01.0/0000:74:00.0"}}]}}
    # The saved BB-SE-0005 receiver-error signature, with two equivalent
    # independent records and a different uncorrected event.
    lines = []
    for record, second, severity, bits in ((4, 10, "corrected", "aer_cor_status: 0x1"),
                                           (5, 11, "corrected", "aer_cor_status: 0x1"),
                                           (6, 12, "fatal", "aer_uncor_status: 0x20")):
        prefix = f"2026-12-18T19:32:{second}-05:00 host kernel: {{{record}}}[Hardware Error]: "
        lines.extend(prefix + body for body in (
            "Hardware error from APEI Generic Hardware Error Source: 516",
            "event severity: " + severity, "section_type: PCIe error",
            "port_type: 6, downstream switch port", "device_id: 0000:72:00.0", bits))
    raw = [dict(category="hardware_error", severity="error", source="kernel", message=line) for line in lines]
    current = LinuxFaultCollector()._collect_from_lines(lines, source="kernel", boot_scope="current")
    def worker(category, message, **details):
        return dict(category=category, message=message, severity="error", source="gpu_3d", details=details)
    mismatch = worker("verification_error", "GPU worker reported verification errors",
                      target_id="0000:73:00.0", compute_mismatch_count=1)
    second = dict(mismatch, details={**mismatch["details"], "target_id": "0000:74:00.0"})
    event_list = [mismatch, second, worker("worker_exit", "GPU worker shutdown timeout"),
                  worker("worker_verification_missing", "Required readback evidence missing"),
                  dict(category="oom", severity="warning", source="kernel", message="Out of memory")]
    segment = {"Verdict": "fail", "SystemFaults": raw, "ErrorEvents": event_list,
               "FailureReasons": [event["message"] for event in raw + event_list]}
    findings = build_findings([segment], inventory, run_events=raw + event_list)
    groups = {g["category"]: g for g in findings["groups"]}
    assert list(groups) == ["hardware_errors", "computational_errors", "workload_execution_errors",
                            "warnings", "incomplete_evidence"]
    hardware = groups["hardware_errors"]
    assert hardware["count"] == 3 and len(hardware["items"]) == 2
    receiver, fatal = hardware["items"]
    assert receiver["count"] == 2 and receiver["error_class"] == "PCIe Receiver Error"
    assert receiver["severity"] == "corrected" and fatal["severity"] == "uncorrected_fatal"
    assert receiver["reporting_device"]["pci_address"] == "0000:72:00.0"
    assert receiver["associated_device"]["name"] == "Samsung SSD 990 PRO 4TB"
    assert len(groups["computational_errors"]["items"]) == 2
    assert groups["workload_execution_errors"]["count"] == 1
    assert sum(len(e["event"].get("raw_lines", [])) for e in findings["raw_evidence"]) == len(lines)
    modern = build_findings([dict(segment, SystemFaults=current, FailureReasons=[e["message"] for e in current + event_list])], inventory)
    assert modern["groups"] == findings["groups"]
    ambiguous = deepcopy(inventory)
    ambiguous["Hardware"]["Storage"][1]["PcieLink"]["SysfsPath"] = "/sys/devices/0000:72:00.0/0000:74:00.0"
    assert build_findings([segment], ambiguous)["groups"][0]["items"][0]["associated_device"] is None
    assert build_findings([segment], {})["groups"][0]["items"][0]["associated_device"] is None
    no_details = build_findings([], {}, report_summary={"ErrorCount": 2})
    assert no_details["groups"][0]["category"] == "incomplete_evidence"
    assert not build_findings([], {})["groups"]
    assert preserve_legacy_worker_evidence_contract(findings) == findings
    other_faults = [
        dict(category="edac", severity="error", source="kernel", message="EDAC MC0: CE memory read error"),
        dict(category="mce", severity="error", source="kernel", message="mce: CPU 8: uncorrected fatal machine check"),
    ]
    other = build_findings([{"ErrorEvents": other_faults}], {})["groups"][0]
    assert other["category"] == "hardware_errors" and other["count"] == 2
    assert [item["source"] for item in other["items"]] == ["EDAC", "MCE"]
    assert [item["severity"] for item in other["items"]] == ["corrected", "uncorrected_fatal"]

    compat = {"Segments": [segment], "SystemInfo": inventory, "Findings": findings,
              "ReportSummary": {"Result": "Failed"}}
    with TemporaryDirectory() as temp:
        root = Path(temp)
        (root / "parsed_results_custom.json").write_text(json.dumps(compat))
        native = compile_report_data(root)
        assert native["review"]["findings"] == findings
        html = render_report_html(native)
        text = SummaryTextBuilder().build(compat)
        for heading in ("Hardware errors (3)", "Computational errors (2)", "Workload execution errors (1)",
                        "Warnings (1)", "Incomplete evidence (1)", "PCIe Receiver Error",
                        "Samsung SSD 990 PRO 4TB"):
            assert heading in html and heading in text, heading
        assert "Raw diagnostic evidence" in html and "TLP" not in text
        assert "Stage evidence</h2>" not in html and "Action Items" not in text
        assert "Warnings (0)" not in html and "Warnings (0)" not in text
