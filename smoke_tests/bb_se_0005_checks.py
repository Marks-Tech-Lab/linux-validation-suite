"""Focused regressions from the BB-SE-0005 production audit."""
import ast
import socket
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

from Modules.lvs_faults import LinuxFaultCollector
from Modules.lvs_report_helpers import overall_report_outcome_summary
from Modules.lvs_report_data import _reported_software_verification
from Modules.lvs_compat_export_helpers import preserve_legacy_worker_evidence_contract
from Modules.lvs_worker_evidence import apply_worker_entry_context
from Modules.lvs_stage_stability import StageStabilityInterpreter
from Modules.lvs_storage_thermal_service import hold_until_disconnect
from Modules.lvs_storage_thermal_results import normalize, not_run, error_result
from Modules.lvs_storage_thermal_reporting import activity_projection
from Modules.lvs_telemetry_storage_sources import read_storage_temperature_path, valid_storage_firmware_limit
from Modules.lvs_worker_integrity import worker_verification_required, worker_verification_satisfied
from Modules.lvs_opencl_vram_worker import build_opencl_vram_workload_script


def run_bb_se_0005_corrections_checks():
    timestamp = "2026-12-18T19:32:55-05:00 host kernel: "
    lines = [timestamp + "{4}[Hardware Error]: " + line for line in (
        "Hardware error from APEI Generic Hardware Error Source: 516",
        "event severity: corrected", "section_type: PCIe error", "aer_cor_status: 0x1")]
    lines += [timestamp + "pcieport 0000:72:00.0: AER: Uncorrected (Fatal) error received: 0000:73:00.0",
              timestamp + "nvme 0000:73:00.0: PCIe Bus Error: severity=Uncorrected (Fatal)",
              timestamp + "nvme 0000:73:00.0: device [8086:abcd] error status/mask=1/0"]
    lines.append(timestamp + "pcieport 0000:72:00.0: AER: enabled with IRQ 42")
    faults = LinuxFaultCollector()._collect_from_lines(lines, source="kernel", boot_scope="current")
    assert len(faults) == 2
    assert [f["hardware_severity"] for f in faults] == ["corrected", "uncorrected_fatal"]
    assert all(f["severity"] == "error" and f["hardware_error_type"] == "pcie" for f in faults)
    assert [len(f["raw_lines"]) for f in faults] == [4, 3]
    interpreter = StageStabilityInterpreter(window_has_operator_stop=lambda _: False,
        worker_integrity_error_count=lambda _: 0, gpu_load_quality_counts=lambda _: {})
    window = SimpleNamespace(verdict="fail", error_events=[], system_faults=faults)
    outcome = interpreter._stage_outcome_summary(window, {}, {"hardware_error": 1, "pcie_aer": 1}, 0)
    assert outcome["OutcomeClass"] == "hardware_fault_failure"
    assert overall_report_outcome_summary("unstable", {}, {"hardware_error": 1}, [outcome])["OutcomeClass"] == "hardware_fault_failure"
    assert interpreter._stage_outcome_summary(window, {}, {"hardware_error": 1}, 1)["OutcomeClass"] == "workload_or_integrity_failure"

    # Passage beyond the old 24-hour cutoff does not close the live hold.
    connection = Mock()
    with patch("Modules.lvs_storage_thermal_service.time.monotonic", side_effect=[0, 86401, 86402]):
        connection.recv.side_effect = [socket.timeout(), socket.timeout(), b""]
        hold_until_disconnect(connection)
    assert connection.recv.call_count == 3
    connection.recv.side_effect = None
    connection.recv.return_value = b"x"
    try:
        hold_until_disconnect(connection)
    except ValueError:
        pass
    else:
        raise AssertionError("unexpected hold data accepted")

    for kernel in ("sse2", "avx2_fma", "avx512_int", "scalar", "neon"):
        cpu = dict(kind="cpu", kernel_flavor=kernel, status="ok", threads=2,
                   requested_thread_count=2, actual_worker_count=2, verify_passes=7,
                   canary_passes=7, error_count=0, threads_detail=[
                       dict(thread_index=i, verify_passes=3+i, canary_passes=3+i, error_count=0)
                       for i in range(2)])
        assert worker_verification_required(cpu) and worker_verification_satisfied(cpu)
        live = apply_worker_entry_context(deepcopy(cpu), SimpleNamespace(
            kind="cpu", command=["cpu_stress_helper", "--kernel-flavor", kernel]), return_code=0)
        assert live["verification_contract"] == "legacy_native_cpu_v1"
        exported = preserve_legacy_worker_evidence_contract(live)
        assert worker_verification_satisfied(exported)
        assert _reported_software_verification(exported, kernel)["software_verification_satisfied"]
        for key, bad in (("threads_detail", []), ("verify_passes", 8), ("canary_passes", 0),
                         ("actual_worker_count", 1), ("requested_kernel_flavor", "avx")):
            assert not worker_verification_satisfied(dict(cpu, **{key: bad}))
        invalid = deepcopy(cpu)
        invalid["threads_detail"][0]["verify_passes"] = 0
        assert not worker_verification_satisfied(invalid)
        invalid = deepcopy(cpu)
        invalid["threads_detail"][1]["thread_index"] = 0
        assert not worker_verification_satisfied(invalid)

    plan = dict(devices=[dict(device_id="wwn:internal", selected=True, state="ready"),
                         dict(device_id="wwn:external", selected=False, state="discovered")])
    blocked = normalize(not_run("blocked", readiness=plan), readiness=plan)
    assert not blocked["coverage"]["unconfirmed"]
    assert all(row["outcome"] == "NOT_RUN" for row in activity_projection(blocked)["drives"])
    lost = error_result("terminal missing", readiness=plan, cleanup_confirmed=False)
    lost.update(io_admission_state="unconfirmed", live_snapshot_received=True)
    lost = normalize(lost, readiness=plan)
    assert lost["coverage"]["unconfirmed"] == ["wwn:internal"]
    assert not lost["coverage"]["exercised"] and not lost["cleanup_confirmed"]
    drive, excluded = activity_projection(lost)["drives"]
    assert drive["outcome"] == "ERROR" and drive["execution_disposition"] == "unconfirmed"
    assert drive["assigned_iops"] is None and drive["read_operations"] is None
    assert excluded["outcome"] == "NOT_RUN"

    assert valid_storage_firmware_limit(65261.85) is None
    assert valid_storage_firmware_limit(90) == 90
    assert read_storage_temperature_path(None, lambda _: "65261850") == 65261.85
    script = build_opencl_vram_workload_script(8193, "", "", "", "", "", "", 0, 16384)
    update = next(node for node in ast.walk(ast.parse(script))
                  if isinstance(node, ast.FunctionDef) and node.name == "update_allocation_outcome")
    env = {"state": dict(allocated_vram_bytes=8192, target_vram_bytes=8193,
                         allocation_granularity_bytes=4096)}
    exec(compile(ast.Module(body=[update], type_ignores=[]), "<allocation test>", "exec"), env)
    env["update_allocation_outcome"]()
    assert env["state"]["allocation_outcome"] == "full_target_achieved"
    env["state"]["allocated_vram_bytes"] = 4096
    env["update_allocation_outcome"]()
    assert env["state"]["allocation_outcome"] == "insufficient_partial_allocation"
