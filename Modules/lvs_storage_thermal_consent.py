"""Scope and operator consent for bounded Thermal Assist without telemetry."""

from dataclasses import asdict
import hashlib
import json
import time


def decision_key(plan):
    """Include safety/coverage, not volatile sensor readings or memory headroom.

    Every material identity, requested setting, blocker and backend change expires
    consent. A temperature becoming critical changes eligibility/reasons.
    """
    configuration = dict(plan['configuration'])
    configuration['unmonitored_approval'] = ''
    payload = dict(configuration=configuration, status=plan['status'], schedule_scope=plan.get('schedule_scope'),
                   devices=[{k:d.get(k) for k in ('device_id','identity','selected','state','system_drive','reasons','rate','system_authorization')}
                            for d in plan.get('devices',[]) if d.get('selected')],
                   backend=plan.get('backend'),source=(plan.get('source_provenance') or {}).get('source'), reasons=plan.get('reasons',[]),
                   unmonitored_candidates=sorted(plan.get('unmonitored_candidates') or []),
                   monitoring=[dict(device_id=r['device_id'], sensors=r.get('sensors',[]), policy=r.get('temperature_policy'),
                      holder_proofs=r.get('holder_proofs', []), storage_ownership=r.get('storage_ownership'),
                      complete=r.get('initial_temperature',{}).get('complete'))
                      for r in plan.get('targets',[])])
    return hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()


def schedule_scope(profile):
    stages = [dict(stage_id=s.id, enabled=s.enabled, duration_seconds=s.duration_seconds,
                   thermal=asdict(s.modules.storage_thermal)) for s in getattr(profile, 'stages', ())]
    return hashlib.sha256(json.dumps(stages,sort_keys=True).encode()).hexdigest()


def consent_requests(report, profile):
    consents = getattr(profile, '_thermal_consents', {})
    scope = schedule_scope(profile)
    requests = []
    for item in report.get('plan', []):
        plan = item.get('storage_thermal') or {}
        candidate = plan.get('unmonitored_alternative', plan)
        if item.get('enabled') and candidate.get('requires_consent'):
            scoped = dict(candidate, schedule_scope=scope)
            if not consent_decided(scoped, consents):
                requests.append(scoped)
    return requests


def effective_monitoring_plan(profile, plan):
    alternative = plan.get('unmonitored_alternative')
    if alternative:
        scoped = dict(alternative, schedule_scope=schedule_scope(profile))
        if consent_valid(scoped, getattr(profile, '_thermal_consents', {})):
            return scoped
    return plan


def consent_valid(plan, consents):
    record = consents.get(decision_key(plan), {})
    return record.get('expires_unix',0) > time.time() and record.get('approved') is True


def consent_decided(plan, consents):
    record = consents.get(decision_key(plan), {})
    return record.get('expires_unix',0) > time.time() and type(record.get('approved')) is bool


def consent_text(plans):
    lines = ['Explicit approval is needed only for the requested unmonitored Thermal Assist activity.',
        f"Scope: {len(plans)} stage(s), {sum(p['configuration']['duration_seconds'] for p in plans)} seconds total."]
    for plan in {decision_key(p):p for p in plans}.values():
        c=plan['configuration']
        lines.append(f"{c['duration_seconds']}s per stage, {c['intensity_percent']}% data drive / {c['system_intensity_percent']}% system drive")
        devices = plan.get('unmonitored_candidates', plan.get('runnable_devices', []))
        for row in plan.get('targets', []):
            if row['device_id'] in devices:
                from .lvs_storage_thermal_configuration import drive_label
                rate = row.get('rate') or {}
                lines.append(f"  {drive_label(row)} ({row['device_id']}) at {rate.get('effective_iops', '?')} IOPS / "
                             f"{rate.get('effective_bps', '?')} B/s without verified temperature telemetry.")
    lines.append('LVS cannot enforce a temperature stop on these drives while telemetry is unavailable. '
                 'Native drive protections remain active. Approval applies only to this bounded run.')
    lines.append('You may continue with primary validation and eligible monitored Thermal Assist.')
    return '\n'.join(lines)


def record_unmonitored_decision(profile, plans, approved):
    duration = sum(int(s.duration_seconds or 0) for s in profile.stages if s.enabled)
    records = getattr(profile, '_thermal_consents', {}).copy()
    for plan in plans:
        if plan['configuration']['monitoring']!='approved_unmonitored':
            continue
        plan['schedule_scope'] = schedule_scope(profile)
        records[decision_key(plan)] = dict(approved=bool(approved), expires_unix=time.time()+duration+600,
            scope='exact_stage_requested_unmonitored_duration', unmonitored=bool(approved))
    profile._thermal_consents = records


def approve_coverage(profile, plans):
    """Compatibility name for the uncommitted UI adapter; unmonitored scope only."""
    record_unmonitored_decision(profile, plans, True)
