"""Project existing final fio evidence for ordinary stage reports."""
import math

from .lvs_storage_thermal import fio_observed_rates


def _number(value):
    return value if type(value) in (int, float) and math.isfinite(value) and value >= 0 else None


def _count(value):
    return value if type(value) is int and value >= 0 else None


def activity_projection(payload):
    """Keep assigned rates and final auxiliary measurements separate from device I/O."""
    payload = payload if isinstance(payload, dict) else {}
    executed = set(payload.get("executed_devices") or ())
    outcome = payload.get("auxiliary_outcome")
    disposition = payload.get("verdict")
    blocked = (disposition == "BLOCKED" or outcome == "NOT_RUN"
               or payload.get("io_admission_state") == "not_admitted")
    rows = payload.get("drive_outcomes")
    if not isinstance(rows, list):
        rows = [
            {"device_id": drive.get("device_id"), "execution": drive}
            for drive in payload.get("devices") or () if isinstance(drive, dict)
        ]
    drives = []
    for row in rows:
        if not isinstance(row, dict) or not row.get("device_id"):
            continue
        device_id = row["device_id"]
        record = row.get("execution") or {}
        activity = record.get("fio_activity") or {}
        unconfirmed = (row.get("execution_disposition") == "unconfirmed"
                       or (payload.get("io_admission_state") == "unconfirmed"
                           and device_id in (payload.get("coverage") or {}).get("eligible", ())
                           and not record.get("state")))
        admitted = not blocked and not unconfirmed and row.get("auxiliary_outcome") != "NOT_RUN"
        observed = admitted and (device_id in executed or _number(activity.get("active_seconds")) not in (None, 0))
        # Executed devices include interrupted workers even before their first
        # read. Readiness-only candidates have no actual assignment.
        planned = (record.get("effective_rate") or row.get("configured_rate") or {}) if observed else {}
        rates = fio_observed_rates(record) if observed else None
        active_seconds = _number(activity.get("active_seconds")) if observed else None
        drives.append({
            "physical_drive_id": device_id,
            "outcome": "ERROR" if unconfirmed else row.get("auxiliary_outcome") or (
                "NOT_RUN" if blocked else str(record.get("state") or "unavailable").upper()),
            "active_seconds": active_seconds,
            "read_operations": _count(record.get("read_ios")) if observed else None,
            "read_bytes": _count(record.get("read_bytes")) if observed else None,
            "assigned_iops": _number(planned.get("effective_iops")),
            "assigned_bytes_per_second": _number(planned.get("effective_bps")),
            "achieved_iops": rates[0] if rates else None,
            "achieved_bytes_per_second": rates[1] if rates else None,
            "stop_reason": record.get("stop_reason") or None,
        })
        if unconfirmed:
            drives[-1]["execution_disposition"] = "unconfirmed"
            drives[-1]["stop_reason"] = "Authenticated terminal execution evidence unavailable"
        if row.get("inactive_members"):
            drives[-1]["inactive_members"] = list(row["inactive_members"])
    return {
        "scope": "auxiliary_fio_reads",
        "verdict": disposition,
        "outcome": outcome,
        "io_admission_state": payload.get("io_admission_state"),
        "reasons": list(payload.get("reasons") or ()),
        "drives": drives,
    }


def activity_status(activity):
    parts = [activity.get(key) for key in ("verdict", "outcome", "io_admission_state")]
    return " / ".join(str(part) for part in parts if part) or "unavailable"


def activity_text(activity):
    yield "Thermal Assist auxiliary activity: " + activity_status(activity)
    if not activity["drives"]:
        yield "Per-drive activity unavailable."
    for row in activity["drives"]:
        def value(name, unit="", precision=None):
            number = row[name]
            if number is None:
                return "unavailable"
            formatted = str(number) if precision is None else f"{number:.{precision}f}"
            return f"{formatted} {unit}".strip()

        line = (
            f"{row['physical_drive_id']} ({row['outcome']}) · "
            f"Active {value('active_seconds', 's', 3)} · Reads {value('read_operations')} · "
            f"Bytes {value('read_bytes')} · "
            f"Assigned {value('assigned_iops', 'IOPS')} / {value('assigned_bytes_per_second', 'B/s')} · "
            f"Achieved {value('achieved_iops', 'IOPS', 2)} / {value('achieved_bytes_per_second', 'B/s', 2)}"
        )
        if row["stop_reason"]:
            line += f" · {row['stop_reason']}"
        if row.get("inactive_members"):
            members = ", ".join(f"{member['endpoint']} {member['kind'].upper()}" for member in row["inactive_members"])
            line += f" · Verified locally inactive at readiness ({members})"
        yield line
