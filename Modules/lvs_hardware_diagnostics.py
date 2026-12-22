"""Lossless hardware diagnostic serialization for self-contained result documents.

Compatibility retains its complete Findings v1 records. Manifest-only readers
have an independent canonical collection. References identify records by
content, never by an absolute path or an external service.
"""
from __future__ import annotations

import hashlib
import json
import re

from .lvs_faults import HARDWARE_FAULT_CATEGORIES

HARDWARE_CATEGORIES = HARDWARE_FAULT_CATEGORIES | {"apei", "ghes", "aer", "mce", "edac"}
REFERENCE = "hardware_diagnostic_reference"
COLLECTION = "hardware_diagnostics"
CONTRACT_ID = "linux_validation_suite.hardware_diagnostics"
_REASON_KEYS = {"failure_reasons", "FailureReasons", "Reasons"}


def is_hardware_record(value):
    return (isinstance(value, dict) and value.get("category") in HARDWARE_CATEGORIES
            and isinstance(value.get("message"), str) and isinstance(value.get("raw_lines"), list)
            and bool(value["raw_lines"]) and all(isinstance(line, str) for line in value["raw_lines"]))


def record_digest(event):
    return hashlib.sha256(json.dumps(event, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def _summary(event, digest):
    return f"{event['raw_lines'][0]} [hardware diagnostic {digest}]"


def canonical_event(event, digest):
    """Store the original message losslessly when it duplicates the raw lines."""
    result = dict(event)
    if "original_message_format" not in event and event["message"] == "\n".join(event["raw_lines"]):
        result["message"] = _summary(event, digest)
        result["original_message_format"] = "joined_raw_lines"
    return result


def original_event(event):
    result = dict(event)
    if result.pop("original_message_format", None) == "joined_raw_lines":
        if not is_hardware_record(result):
            raise ValueError("Hardware diagnostic has missing or invalid original raw lines")
        result["message"] = "\n".join(result["raw_lines"])
    return result


def _reference(collection, index, digest):
    return {"collection": collection, "index": index, "sha256": digest}


def _compact(event, ref):
    return {**{k: v for k, v in event.items() if k not in {"raw_lines", "message"}},
            "message": _summary(event, ref["sha256"]), REFERENCE: ref}


def _rewrite(value, refs, reasons, *, skip_findings=False):
    """Copy only containers that actually change; leave primary data intact."""
    if isinstance(value, dict):
        if is_hardware_record(value):
            ref = refs.get(record_digest(value))
            return _compact(value, ref) if ref is not None else value
        result = value
        for key, item in value.items():
            if key == COLLECTION or skip_findings and key == "Findings":
                continue
            if key in _REASON_KEYS and isinstance(item, list):
                replacement = [reasons.get(entry, entry) if isinstance(entry, str) else entry for entry in item]
                if replacement == item:
                    replacement = item
            else:
                replacement = _rewrite(item, refs, reasons, skip_findings=skip_findings)
            if replacement is not item:
                if result is value:
                    result = dict(value)
                result[key] = replacement
        return result
    if isinstance(value, list):
        result = value
        for i, item in enumerate(value):
            replacement = _rewrite(item, refs, reasons, skip_findings=skip_findings)
            if replacement is not item:
                if result is value:
                    result = list(value)
                result[i] = replacement
        return result
    return value


def _records_from_manifest(manifest):
    records = []
    seen = set()
    # Record each full diagnostic exactly once. Stage arrays retain their
    # original ordering and multiplicity through the compact references.
    for number, stage in enumerate(manifest.get("stage_windows") or [], 1):
        for event in [*(stage.get("error_events") or []), *(stage.get("system_faults") or [])]:
            if is_hardware_record(event):
                digest = record_digest(event)
                if digest not in seen:
                    seen.add(digest)
                    records.append({"stage_number": number, "event": event})
    for key in ("events", "error_events", "warning_events"):
        for event in manifest.get(key) or []:
            if is_hardware_record(event):
                digest = record_digest(event)
                if digest not in seen:
                    seen.add(digest)
                    index = event.get("stage_index")
                    records.append({"stage_number": index + 1 if type(index) is int and index >= 0 else None, "event": event})
    return records


def _project_records(records, collection):
    result, refs, reasons = [], {}, {}
    for index, record in enumerate(records):
        event = record.get("event") or {}
        if not is_hardware_record(event):
            result.append(record)
            continue
        digest = record_digest(event)
        ref = _reference(collection, index, digest)
        refs.setdefault(digest, ref)
        message, summary = event["message"], _summary(event, digest)
        # An old text reason alone cannot disambiguate two differently
        # identified records with identical message strings.
        reasons[message] = message if message in reasons and reasons[message] != summary else summary
        result.append({**record, "event": canonical_event(event, digest), "diagnostic_sha256": digest})
    return result, refs, reasons


def compact_manifest(manifest):
    if COLLECTION in manifest:
        DiagnosticResolver(manifest).verify(manifest)
        return manifest
    records = _records_from_manifest(manifest)
    if not records:
        return manifest
    canonical, refs, reasons = _project_records(records, "manifest")
    return {**_rewrite(manifest, refs, reasons), COLLECTION: {
        "contract_id": CONTRACT_ID, "contract_version": 1, "kind": "hardware_diagnostics",
        "records": canonical,
    }}


def compact_compatibility(payload):
    findings = payload.get("Findings") or {}
    if findings.get("hardware_diagnostic_encoding") == "inline_raw_lines_v1":
        DiagnosticResolver(payload).verify(payload)
        return payload
    records = findings.get("raw_evidence") or []
    canonical, refs, reasons = _project_records(records, "findings")
    if not refs:
        return payload
    return {**_rewrite(payload, refs, reasons, skip_findings=True),
            "Findings": {**findings, "raw_evidence": canonical,
                         "hardware_diagnostic_encoding": "inline_raw_lines_v1"}}


def compact_extended(payload):
    # The embedded compatibility export is independently usable. Outer stage
    # windows reference that very same collection.
    compat = payload.get("compatibility_export") or {}
    findings = compat.get("Findings") or {}
    refs, reasons = {}, {}
    for index, record in enumerate(findings.get("raw_evidence") or []):
        if record.get("diagnostic_sha256"):
            event = original_event(record["event"])
            digest = record["diagnostic_sha256"]
            if record_digest(event) != digest:
                raise ValueError("Hardware diagnostic digest mismatch during extended export")
            refs[digest] = _reference("findings", index, digest)
            message, summary = event["message"], _summary(event, digest)
            reasons[message] = message if message in reasons and reasons[message] != summary else summary
    if not refs:
        return payload
    outer = {k: v for k, v in payload.items() if k != "compatibility_export"}
    return {**_rewrite(outer, refs, reasons), "compatibility_export": compat}


class DiagnosticResolver:
    """Resolve and verify references using the enclosing document alone."""

    def __init__(self, payload):
        self.collections = {
            "findings": ((payload.get("Findings") or
                          (payload.get("compatibility_export") or {}).get("Findings") or {}).get("raw_evidence") or []),
            "manifest": (payload.get(COLLECTION) or {}).get("records") or [],
        }
        self.cache = {}
        self.reason_index = None

    def _canonical_record(self, collection, index):
        records = self.collections.get(collection)
        if records is None or type(index) is not int or not 0 <= index < len(records):
            raise ValueError(f"Missing hardware diagnostic record {collection}/{index}")
        key = (collection, index)
        if key not in self.cache:
            record = records[index]
            if not isinstance(record, dict) or not isinstance(record.get("event"), dict):
                raise ValueError(f"Invalid hardware diagnostic record {collection}/{index}")
            original = original_event(record["event"])
            actual = record_digest(original)
            if not is_hardware_record(original) or actual != record.get("diagnostic_sha256"):
                raise ValueError(f"Corrupt hardware diagnostic record {collection}/{index}")
            self.cache[key] = (actual, _compact(original, _reference(collection, index, actual)), record["event"])
        return self.cache[key]

    def _verified_reference(self, event):
        ref = event.get(REFERENCE)
        if not isinstance(ref, dict):
            raise ValueError("Invalid hardware diagnostic reference")
        collection, index, digest = ref.get("collection"), ref.get("index"), ref.get("sha256")
        actual, compact, canonical = self._canonical_record(collection, index)
        if actual != digest or compact != event:
            raise ValueError(f"Hardware diagnostic reference mismatch {collection}/{index}")
        return canonical

    def resolve(self, event):
        canonical = self._verified_reference(event) if REFERENCE in event else event
        return original_event(canonical)

    def _reason_record(self, reason):
        if not isinstance(reason, str) or " [hardware diagnostic " not in reason:
            return None
        match = re.search(r" \[hardware diagnostic ([0-9a-f]{64})\]$", reason)
        if not match:
            raise ValueError("Invalid hardware diagnostic reason reference")
        digest = match.group(1)
        if self.reason_index is None:
            self.reason_index = {record["diagnostic_sha256"]: (collection, index)
                                 for collection, records in self.collections.items()
                                 for index, record in enumerate(records)
                                 if isinstance(record, dict) and record.get("diagnostic_sha256")}
        if digest not in self.reason_index:
            raise ValueError("Missing hardware diagnostic reason record " + digest)
        actual, compact, canonical = self._canonical_record(*self.reason_index[digest])
        if actual != digest or compact["message"] != reason:
            raise ValueError("Hardware diagnostic reason reference mismatch " + digest)
        return canonical

    def resolve_reason(self, reason):
        record = self._reason_record(reason)
        return original_event(record)["message"] if record is not None else reason

    def resolved_events(self, events):
        return [self.resolve(event) if isinstance(event, dict) else event for event in events or []]

    def verify(self, value):
        """Validate referenced records without expanding the mirrored payload."""
        if isinstance(value, dict):
            if value.get("hardware_diagnostic_encoding") == "inline_raw_lines_v1":
                records = value.get("raw_evidence")
                if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
                    raise ValueError("Missing or invalid Findings evidence collection")
                indices = []
                for group in value.get("groups") or []:
                    group_indices = []
                    for item in group.get("items") or []:
                        refs = item.get("evidence_indices") or []
                        if (len(refs) != item.get("count") or any(type(i) is not int or not 0 <= i < len(records) for i in refs)):
                            raise ValueError("Invalid Findings evidence index or occurrence count")
                        recorded_stages = {records[i].get("stage_number") for i in refs} - {None}
                        if not recorded_stages <= set(item.get("stage_numbers") or []):
                            raise ValueError("Findings stage association mismatch")
                        if "section_count" in item and item["section_count"] != sum(records[i].get("section_count", 0) for i in refs):
                            raise ValueError("Findings hardware section count mismatch")
                        group_indices.extend(refs)
                    if len(group_indices) != group.get("count"):
                        raise ValueError("Findings group occurrence count mismatch")
                    if "section_count" in group and group["section_count"] != sum(records[i].get("section_count", 0) for i in group_indices):
                        raise ValueError("Findings group hardware section count mismatch")
                    indices.extend(group_indices)
                if sorted(indices) != list(range(len(records))):
                    raise ValueError("Findings evidence coverage is incomplete or duplicated")
            if REFERENCE in value:
                self._verified_reference(value)
                return
            if "diagnostic_sha256" in value and "event" in value:
                event = original_event(value["event"])
                if not is_hardware_record(event) or record_digest(event) != value["diagnostic_sha256"]:
                    raise ValueError("Corrupt canonical hardware diagnostic record")
                return
            for key, item in value.items():
                if key in _REASON_KEYS and isinstance(item, list):
                    for reason in item:
                        self._reason_record(reason)
                else:
                    self.verify(item)
        elif isinstance(value, list):
            for item in value:
                self.verify(item)


def resolve_finding_segments(segments, resolver):
    """Reconstruct raw stage records for a report lacking saved Findings."""
    result = []
    for segment in segments:
        row = dict(segment)
        messages = {}
        for key in ("ErrorEvents", "SystemFaults"):
            events = row.get(key) or []
            resolved = resolver.resolved_events(events)
            for before, after in zip(events, resolved):
                if isinstance(before, dict) and isinstance(after, dict):
                    if before.get("message") != after.get("message"):
                        messages[before["message"]] = after["message"]
            row[key] = resolved
        row["FailureReasons"] = [messages.get(reason, reason) for reason in row.get("FailureReasons") or []]
        result.append(row)
    return result
