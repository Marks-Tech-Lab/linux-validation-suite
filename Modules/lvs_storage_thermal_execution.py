"""Run-local preparation and frontend-owned authorization for Thermal Assist.

Only the foreground frontend supplies interactive authorization. Execution consumes
one configuration-bound preparation; passive previews never load a bootstrap.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import replace
import json
import signal
import threading
import traceback

_PLANS = ContextVar('thermal_execution_plans', default=None)

class PreparationCancelled(Exception):
    """Operator cancelled before the one-use readiness receipt was issued."""


def key(stage):
    from .lvs_storage_thermal import stage_config
    return json.dumps(stage_config(stage).to_dict(), sort_keys=True)


def schedule(profile):
    # Bind stage order/count and enabled scope as well as individual settings.
    return [key(stage) if getattr(stage, 'enabled', False) and
            getattr(getattr(stage.modules, 'storage_thermal', None), 'enabled', False)
            else None for stage in getattr(profile, 'stages', ())]


def blocked(plan, reason):
    value = deepcopy(plan)
    value.pop('unmonitored_alternative', None)
    value.update(status='BLOCKED', execution_ready=False, inspection_only=False,
                 preparation_required=False, commands=[], runnable_devices=[])
    value['reasons'] = list(value.get('reasons') or []) + [reason]
    return value


def preparation_failure(plan, error, message):
    if getattr(error, 'operator_reason', None):
        message = error.operator_reason
    elif 'recovery' in str(error).lower():
        message = 'Recovery protection blocks Thermal Assist. Review diagnostics'
    result = blocked(plan, message)
    result.update(operator_reason=message, preparation_diagnostic=traceback.format_exc())
    return result


def release_preparation(profile):
    """Discard one-use preparation and close liveness only; never certify CLEAN."""
    receipt = profile.__dict__.pop('_thermal_execution_preparation', {})
    profile.__dict__.pop('_thermal_consents', None)
    if receipt.get('lease') is not None:
        receipt['lease'].close()


def preparation_current(profile, receipt):
    lease = receipt.get('lease')
    return receipt.get('stages') == schedule(profile) and (lease is None or lease.is_current())


def unmonitored_requests(profile, plans):
    """Return one request set for every enabled stage of the prepared run."""
    from .lvs_storage_thermal_consent import consent_requests
    return consent_requests({'plan': [dict(enabled=True, storage_thermal=plans.get(identity))
                                      for identity in schedule(profile) if identity is not None]}, profile)


def _ready_system_plans(profile, plans):
    from .lvs_storage_thermal_consent import effective_monitoring_plan
    plans = {key: effective_monitoring_plan(profile, plan) for key, plan in plans.items()}
    return {key: plan for key, plan in plans.items() if plan.get('status') == 'READY'
            and set(plan.get('runnable_devices', ())) & set(plan.get('configuration', {}).get('system_device_ids', ()))}


def swap_review_text(target):
    proof = target.get('system_authorization') or {}
    sources = proof.get('swap_sources')
    if sources is None:
        return 'Disk-backed swap disposition is unavailable in this readiness record.'
    if not sources:
        return 'No disk-backed swap on this system drive in the reviewed topology.'
    details = ', '.join(f"{source['path']} ({source['kind']})" for source in sources)
    return f'Existing disk-backed swap will remain active alongside shared reads ({details}).'


def confirm_system_execution(profile, plans):
    """Record affirmative review of the exact prepared run-local system scope."""
    system = _ready_system_plans(profile, plans)
    if not system:
        return True
    receipt = profile.__dict__.get('_thermal_execution_preparation', {})
    if not preparation_current(profile, receipt) or receipt.get('plans') != plans:
        return False
    from .lvs_storage_thermal_runtime import TRANSIENT_MODE
    if any(plan.get('installed_runtime', {}).get('runtime_mode') == TRANSIENT_MODE
           for plan in system.values()) and receipt.get('lease') is None:
        return False
    receipt['reviewed_system_plans'] = deepcopy(system)
    return True


def preparation_text(profile, plans):
    """Pure presentation of final effective plans; no inspection or authorization."""
    from .lvs_storage_thermal_results import storage_thermal_access_text
    from .lvs_storage_thermal_configuration import drive_label
    groups = {}
    for index, stage in enumerate(profile.stages, 1):
        if stage.enabled and stage.modules.storage_thermal.enabled:
            groups.setdefault(key(stage), []).append(str(index))
    if not groups:
        return ''
    lines = ['Thermal Assist preparation review — no workloads started.',
             'These results do not determine primary CPU/GPU/RAM PASS/FAIL.']
    for identity, stages in groups.items():
        plan = plans.get(identity) or {}
        config = json.loads(identity)
        stop = config['temperature_limit_c']
        warning = config['temperature_warning_c']
        stop_text = f"{stop:g} C" if stop is not None else "per drive"
        warning_text = f"{warning:g} C" if warning is not None else "per drive"
        authoritative = plan.get('execution_ready') is True
        backend_available = plan.get('backend', {}).get('status') == 'available'
        global_blocker = plan.get('status') != 'READY' and (
            plan.get('eligibility_status') == 'ELIGIBLE' or
            any(d.get('selected') and d.get('state') == 'ready' for d in plan.get('devices', [])))
        prepared = authoritative and backend_available and not global_blocker
        ready = list(plan.get('runnable_devices') or []) if prepared and plan.get('status') == 'READY' else []
        excluded = list(plan.get('blocked_devices') or [])
        names = {r['device_id']: drive_label(r) for r in plan.get('targets', []) if r.get('model')}
        def named(devices):return ', '.join(names.get(d, d) for d in devices) or '(none)'
        outcome = ('PREPARATION FAILED / UNAVAILABLE' if not prepared else
                   'ZERO ELIGIBLE DRIVES — Thermal Assist NOT_RUN' if not ready else
                   'PARTIAL COVERAGE — listed eligible subset only' if excluded or plan.get('partial_coverage') else
                   'ELIGIBLE TARGETS — execution pending')
        lines += [f"Stage(s) {', '.join(stages)}: {outcome}",
                  '  Access contract: ' + storage_thermal_access_text(config['access_mode']),
                  ('  Authoritative readiness inspection completed.' if prepared else
                   '  Executable readiness unavailable; no hardware rejection is implied.'),
                  f"  {config['duration_seconds']}s per stage; monitoring={config['monitoring']}; "
                  f"warning={warning_text}; emergency stop={stop_text}; "
                  f"aggregate={config['aggregate_iops_limit'] if config['aggregate_iops_limit'] is not None else 'unset'} IOPS / "
                  f"{config['aggregate_bps_limit'] if config['aggregate_bps_limit'] is not None else 'unset'} B/s",
                  f"  Eligible ({len(ready)}): {named(ready)}",
                  f"  Excluded requested targets ({len(excluded)}): {named(excluded)}"]
        system = [device for device in ready if device in config['system_device_ids']]
        if system:
            lines.append(f'  System drive for this run: {named(system)}. Shared read-only access. '
                         'LVS logs and recovery records may share the drive.')
            for target in plan.get('targets', ()):
                if target['device_id'] in system:
                    lines.append('  ' + swap_review_text(target))
        lines.append(f"  Requested: {config['block_size']} byte reads, QD{config['queue_depth']}; "
                     f"{config['rate_mode']}, ordinary {config['intensity_percent']}% / system {config['system_intensity_percent']}%")
        for row in plan.get('targets', []):
            if row['device_id'] in ready:
                rate = row.get('rate') or {}
                thermal = row.get('temperature_policy') or {}
                stop = thermal.get('stop_c')
                warning = thermal.get('warning_c')
                lines.append(f"  {names.get(row['device_id'], row['device_id'])}: planned {rate.get('effective_iops', 'unavailable')} IOPS / "
                             f"{rate.get('effective_bps', 'unavailable')} B/s (not achieved activity)")
                if stop is not None:
                    warning_text = f"{warning:g} C" if warning is not None else "unset"
                    lines.append(f"    Warning {warning_text}, emergency stop {stop:g} C.")
        if plan.get('operator_reason'):
            lines.append('  ' + plan['operator_reason'])
            continue
        reasons = list(plan.get('reasons') or [])
        if not backend_available:reasons += plan.get('backend', {}).get('reasons') or []
        reasons += [names.get(d['device_id'], d['device_id']) + ': ' + '; '.join(d.get('reasons') or [])
                    for d in plan.get('devices', []) if d.get('selected') and d.get('reasons')]
        if not plan:reasons.append('No final preparation result for this effective configuration.')
        lines.extend('  ' + reason for reason in dict.fromkeys(reasons))
    if diagnostics := getattr(profile, '_thermal_preparation_diagnostics', None):
        lines.append(f'Diagnostics: {diagnostics}')
    lines += ['Continue approves only the listed eligible subset, subject to existing coverage consent, '
              'final admission and revalidation.',
              'Workload limits do not bound all initialization, kernel or other application I/O.',
              '1. Continue run (primary validation can continue with Thermal Assist unavailable)',
              '2. Return to setup — readiness only / cancel launch [default]; release runtime hold']
    return '\n'.join(lines)


def confirmation_summary(profile, plans):
    """Operator coverage for the existing Review and run confirmation."""
    from .lvs_storage_thermal_configuration import drive_label
    from .lvs_storage_thermal_consent import effective_monitoring_plan
    from .lvs_storage_thermal_targets import inactive_members
    groups = {}
    for index, stage in enumerate(profile.stages, 1):
        if stage.enabled and stage.modules.storage_thermal.enabled:
            groups.setdefault(key(stage), []).append(str(index))
    lines = []
    for identity, stages in groups.items():
        plan = effective_monitoring_plan(profile, plans.get(identity, {}))
        ready = plan.get('runnable_devices', []) if plan.get('status') == 'READY' and plan.get('execution_ready') else []
        targets = {row['device_id']: row for row in plan.get('targets', [])}
        labels = [drive_label(targets[drive]) if drive in targets else 'Selected drive' for drive in ready]
        label = 'Thermal Assist, stage ' + ', '.join(stages)
        if ready:
            excluded = len(plan.get('blocked_devices', []))
            detail = ', '.join(labels)
            if excluded:
                detail += f' ({excluded} requested drive(s) unavailable)'
            lines.append(f'{label} — ready: {detail}')
            rates = [targets.get(drive, {}).get('rate') or {} for drive in ready]
            if all('effective_iops' in rate and 'effective_bps' in rate for rate in rates):
                total_iops = sum(rate['effective_iops'] for rate in rates)
                total_mib = sum(rate['effective_bps'] for rate in rates) / 1048576
                lines.append(f'  {len(ready)} scheduled drives · {total_iops:,} IOPS / {total_mib:,.2f} MiB/s assigned in total.')
            for drive in ready:
                target = targets.get(drive) or {}
                policy = target.get('temperature_policy') or {}
                rate = target.get('rate') or {}
                if 'effective_iops' in rate and 'effective_bps' in rate:
                    block_name = (target.get('identity') or {}).get('name') or drive
                    lines.append(f"  {block_name} · {rate['effective_iops']:,} IOPS / "
                                 f"{rate['effective_bps'] / 1048576:,.2f} MiB/s assigned.")
                for member in inactive_members(target.get('storage_ownership', ())):
                    kind = 'LVM' if member['kind'] == 'lvm' else 'ZFS'
                    lines.append(f"  {member['endpoint']}: verified locally inactive {kind} member.")
                stop, warning = policy.get('stop_c'), policy.get('warning_c')
                unmonitored = drive in plan.get('unmonitored_candidates', ()) and plan.get('requires_consent')
                if unmonitored:
                    lines.append(f'  {drive}: approved for this run with unavailable temperature telemetry.')
                elif stop is not None:
                    warning_text = f'{warning:g} C' if warning is not None else 'unset'
                    lines.append(f'  {drive}: warning {warning_text}, emergency stop {stop:g} C.')
                if drive in json.loads(identity)['system_device_ids']:
                    choice = targets[drive]
                    rate = choice['rate']
                    lines.append(f"  System drive {drive_label(choice)} ({drive}). "
                                 f"Shared read-only at {rate['effective_iops']} IOPS / {rate['effective_bps']} B/s. "
                                 "LVS logs and recovery records may share the drive.")
                    lines.append('  ' + swap_review_text(choice))
        else:
            reason = plan.get('operator_reason')
            if not reason:
                if any('recovery' in text.lower() for text in plan.get('reasons', [])):
                    reason = 'Recovery protection blocks storage activity'
                elif plan.get('execution_ready') and plan.get('backend', {}).get('status') == 'available':
                    reason = 'No requested drives ready'
                else:
                    reason = 'Preparation unavailable'
            lines.append(f'{label} — {reason}.')
        for reason in plan.get('reasons', ()):
            if reason not in ('Execution readiness pending Review and run', plan.get('operator_reason')):
                lines.append(f'  {reason}')
        for device in plan.get('devices', ()):
            if device['device_id'] in ready:
                continue
            identity_info = device.get('identity') or {}
            path = identity_info.get('path') or device['device_id']
            if not device.get('selected'):
                reason = device.get('reasons') or [
                    'System drive requires separate authorization' if device.get('system_drive') else 'Outside requested drive selection']
                state = 'Excluded'
            else:
                reason = device.get('reasons') or ['No nonzero workload rate or runnable plan']
                state = 'Blocked' if device.get('state') == 'blocked' else 'Unavailable'
            lines.append(f"  {state} {path} — {'; '.join(reason)}")
        if not ready and not plan.get('devices'):
            lines.append('  Drive eligibility unavailable because privileged inspection did not complete.')
    if lines and (diagnostics := getattr(profile, '_thermal_preparation_diagnostics', None)):
        lines.append(f'Diagnostics: {diagnostics}')
    return '\n'.join(lines)


def limited_coverage(profile, plans):
    from .lvs_storage_thermal_consent import effective_monitoring_plan
    for plan in plans.values():
        effective = effective_monitoring_plan(profile, plan)
        if (effective.get('status') != 'READY' or not effective.get('runnable_devices')
                or effective.get('partial_coverage')):
            return True
    return False


def prepare(profile, manager, authorize, *, status=None, session_only=False, cancel_check=None):
    if not session_only and threading.current_thread() is not threading.main_thread():
        raise RuntimeError('Thermal Assist preparation requires the frontend thread')
    try:
        def check_cancel():
            if cancel_check is not None and cancel_check():
                raise PreparationCancelled()
        return _prepare(profile, manager, authorize, status or (lambda message: None), session_only, check_cancel)
    except BaseException:
        release_preparation(profile)
        raise


def _prepare(profile, manager, authorize, status, session_only, check_cancel):
    """Prepare the effective configuration for Review and run.

    Authoritative inspection uses the authenticated runtime. On-demand startup
    requires foreground exact-source approval and the existing privilege manager;
    passive configuration/inspection never performs this work.
    """
    from .lvs_storage_thermal import stage_config
    from .lvs_storage_thermal_runtime import inspect
    from .lvs_storage_thermal_runtime import preview as execution_readiness
    release_preparation(profile)
    check_cancel()
    if manager is not None:manager.thermal_source_approval=''
    plans = {}
    resolved = {}
    for stage in profile.stages:
        stage.modules.storage_thermal.__dict__.pop('_resolved_aggregate_limits', None)
    for stage in profile.stages:
        if stage.enabled and getattr(stage.modules.storage_thermal, 'enabled', False):
            config = stage_config(stage)
            if config.temperature_limit_c is None and config.access_mode == 'exclusive' and config.selection in {'hdd', 'sata_sas'}:
                reason = 'Set an emergency stop temperature in Thermal Assist settings'
                plans[key(stage)] = dict(blocked(dict(configuration=config.to_dict(), devices=[], targets=[]), reason),
                                         operator_reason=reason, requires_consent=False)
                continue
            try:
                plans[key(stage)] = inspect(config)
                plans[key(stage)]['requires_consent'] = False
            except (OSError, ValueError, RuntimeError) as exc:
                plans[key(stage)] = preparation_failure(dict(configuration=config.to_dict(),
                    devices=[], targets=[], selected_devices=[], blocked_devices=[],
                    backend=dict(status='unavailable'), requires_consent=False), exc,
                    'Thermal Assist prerequisites could not be verified. Review diagnostics')
    ready = any(p.get('status') in {'READY', 'DEFERRED'} for p in plans.values())
    startup=any(p.get('on_demand_startup')for p in plans.values());approval=None;lease=None
    authorization = getattr(manager, 'thermal_authorization', None)
    startup_authorization = getattr(manager, 'thermal_startup_authorization', None)
    if not isinstance(authorization, dict):
        authorization = dict(status='missing', reason='No Thermal Assist source approval was recorded')
    if isinstance(startup_authorization, dict):
        authorization = dict(authorization, startup=startup_authorization)
    if ready and session_only:
        from .lvs_storage_thermal_transient import session_inputs
        approved = getattr(manager, 'thermal_session_inputs', None)
        operator_reason = None
        diagnostic = ''
        if not isinstance(approved, dict):
            operator_reason = authorization['reason']
            diagnostic = getattr(manager, 'thermal_session_unavailable', '')
        elif not manager.sudo_noninteractive_ready():
            operator_reason = 'Session credentials expired; retry Thermal Assist authorization'
            authorization = dict(authorization, status='expired', reason=operator_reason)
        else:
            try:
                if session_inputs() != approved:
                    operator_reason = 'LVS source changed; retry Thermal Assist authorization'
                    authorization = dict(authorization, status='expired', reason=operator_reason)
            except (OSError, ValueError, KeyError, RuntimeError) as exc:
                operator_reason = 'A complete authorized LVS snapshot is required for privileged Thermal Assist'
                authorization = dict(authorization, status='failed', reason=operator_reason)
                diagnostic = traceback.format_exc()
        if operator_reason:
            plans = {
                identity: dict(blocked(plan, operator_reason), operator_reason=operator_reason,
                               preparation_diagnostic=diagnostic)
                if plan.get('status') in {'READY', 'DEFERRED'} else plan
                for identity, plan in plans.items()
            }
            ready = False
    if ready and (startup or session_only):
        check_cancel()
        try:
            status('Verifying Thermal Assist source and tools…')
            from .lvs_storage_thermal_transient import prepare_candidate, approval_text
            previous = getattr(manager, 'thermal_approved_candidate', None)
            approval = prepare_candidate(previous=previous) if isinstance(previous, dict) else prepare_candidate()
            if manager is None:raise ValueError('Privilege manager unavailable')
            if session_only:
                if any(approval.get(name) != value for name, value in approved.items()):
                    raise ValueError('Prepared source does not match the authorized session')
            else:
                manager.thermal_source_approval = approval_text(approval)
        except (OSError, ValueError, RuntimeError) as exc:
            plans = {k: preparation_failure(p, exc, 'Thermal Assist source or tools could not be verified. Review diagnostics')
                     if p.get('status') in {'READY', 'DEFERRED'} else p for k, p in plans.items()}
            ready = False
    authorized = False
    reason = 'Thermal Assist execution authorization unavailable or declined'
    unavailable = None
    diagnostic = ''
    if ready:
        try:
            from .lvs_storage_thermal_transient import approval_identity
            cached = manager is not None and getattr(manager, 'thermal_approved_identity', None)
            needs_source = not session_only and startup and (not isinstance(cached, tuple) or cached != approval_identity(approval))
            if not needs_source and startup:
                manager.thermal_source_approval = ''
            if manager is not None:
                sudo_ready = manager.sudo_noninteractive_ready()
                if not needs_source and sudo_ready:
                    authorized = True
                elif not session_only and authorize is not None:
                    authorized = bool(authorize())
                elif session_only and not sudo_ready:
                    unavailable = 'Session credentials expired; retry Thermal Assist authorization'
                    authorization = dict(authorization, status='expired', reason=unavailable)
                if authorized and approval is not None:
                    manager.thermal_approved_identity = approval_identity(approval)
                    manager.thermal_approved_candidate = approval
            if authorized:
                authorization = dict(authorization, status='granted',
                                     reason='Exact-source approval and sudo credentials established')
                manager.start_keepalive()
        except (OSError, RuntimeError) as exc:
            authorized = False
            reason = 'Thermal Assist authorization unavailable. Review diagnostics'
            diagnostic = traceback.format_exc()
            authorization = dict(authorization, status='failed', reason=reason)
    if authorized and startup:
        check_cancel()
        interrupted = False
        previous_handler = None
        def defer_interrupt(_signum, _frame):
            nonlocal interrupted
            interrupted = True
        try:
            from .lvs_storage_thermal_transient import start_and_hold
            status('Starting the protected temporary helper…')
            # CLI Ctrl-C cancels the receipt without terminating the protected
            # handoff before systemd can account for its reservation.
            if (threading.current_thread() is threading.main_thread()
                    and signal.getsignal(signal.SIGINT) not in (None, signal.SIG_IGN)):
                previous_handler = signal.signal(signal.SIGINT, defer_interrupt)
            lease=start_and_hold(approval)
            profile._thermal_execution_preparation = dict(lease=lease)
        except (OSError,ValueError,RuntimeError)as exc:
            authorized = False
            failure = preparation_failure({}, exc, 'The protected Thermal Assist helper could not start. Review diagnostics')
            reason = failure['operator_reason']
            diagnostic = failure['preparation_diagnostic']
            unavailable = reason
        finally:
            if previous_handler is not None:
                signal.signal(signal.SIGINT, previous_handler)
        if interrupted:
            raise KeyboardInterrupt()
    if authorized:
        status('Checking drives, temperature protection and workload limits…')
    for stage in profile.stages:
        check_cancel()
        if not stage.enabled or not getattr(stage.modules.storage_thermal, 'enabled', False):
            continue
        identity = key(stage)
        automatic = stage.modules.storage_thermal.budget_mode == 'automatic'
        resolution = (identity, automatic)
        if resolution in resolved:
            limits = resolved[resolution]
            if limits is not None:
                stage.modules.storage_thermal._resolved_aggregate_limits = limits
            continue
        if plans[identity].get('status') not in {'READY', 'DEFERRED'}:
            continue
        if not authorized:
            plans[identity] = blocked(plans[identity], reason)
            if unavailable:
                plans[identity]['operator_reason'] = unavailable
            if diagnostic:
                plans[identity]['preparation_diagnostic'] = diagnostic
            continue
        try:
            options = {'expected_runtime': approval, 'generation': lease.generation if lease else None} if session_only else {}
            config = stage_config(stage)
            requested = (replace(config, monitoring='required', unmonitored_approval='')
                         if config.monitoring == 'approved_unmonitored' else config)
            plan = execution_readiness(requested, **options)
            check_cancel()
            alternative = None
            candidates = plan.get('unmonitored_candidates', ())
            if candidates:
                try:
                    from .lvs_storage_thermal_runner import approve_unmonitored
                    option = replace(requested, monitoring='approved_unmonitored', unmonitored_approval='pending review')
                    preview = execution_readiness(approve_unmonitored(option, candidates, 'readiness preview only'), **options)
                    if automatic:
                        from .lvs_storage_thermal_configuration import automatic_limits
                        limits = automatic_limits(option, preview)
                        if limits is not None:
                            option = replace(option, aggregate_iops_limit=limits[0], aggregate_bps_limit=limits[1])
                            preview = execution_readiness(approve_unmonitored(option, candidates, 'readiness preview only'), **options)
                    if (preview.get('status') == 'READY' and
                            set(preview.get('unmonitored_candidates', ())) == set(candidates) and
                            set(candidates) <= set(preview.get('runnable_devices', ())) and
                            preview.get('installed_runtime') == plan.get('installed_runtime')):
                        # A preview token conveys no act of operator consent.
                        preview['configuration']['unmonitored_approval'] = 'pending run-local review'
                        alternative = dict(preview, execution_ready=True, requires_consent=True)
                except (OSError, ValueError, RuntimeError):
                    plan['reasons'] = [*plan.get('reasons', ()), 'Unable to establish bounded readiness for targets without telemetry']
            check_cancel()
            limits = None
            if automatic:
                from .lvs_storage_thermal_configuration import automatic_limits
                limits = automatic_limits(requested, plan)
                if limits is not None:
                    stage.modules.storage_thermal._resolved_aggregate_limits = limits
                    requested = replace(requested, aggregate_iops_limit=limits[0], aggregate_bps_limit=limits[1])
                    plan = execution_readiness(requested, **options)
                else:
                    plan = blocked(plan, 'Automatic budgets unresolved: no qualified monitored nonzero-rate targets')
                    plan['operator_reason'] = 'Automatic safety limits could not be established'
            if alternative is not None:
                plan['unmonitored_alternative'] = alternative
            if session_only and lease is None and (plan.get('status') == 'READY' or alternative is not None):
                from .lvs_storage_thermal_transient import Hold
                runtime = (alternative or plan)['installed_runtime']
                lease = Hold(generation=runtime['generation'], source=approved['source'])
                profile._thermal_execution_preparation = dict(lease=lease)
            resolved[resolution] = limits
            identity = key(stage)
            plans[identity] = plan
            plans[identity]['execution_ready'] = True
            plans[identity]['requires_consent'] = False
        except (OSError, ValueError, RuntimeError) as exc:
            plans[key(stage)] = preparation_failure(plans.get(identity, {}), exc,
                                                    'Thermal Assist readiness could not be verified. Review diagnostics')
    plans = {identity: plans[identity] for identity in schedule(profile) if identity is not None}
    for plan in plans.values():
        plan['authorization'] = deepcopy(authorization)
        if 'unmonitored_alternative' in plan:
            plan['unmonitored_alternative']['authorization'] = deepcopy(authorization)
    ready_plans = [p for plan in plans.values() for p in (plan, plan.get('unmonitored_alternative') or {}) if p.get('status') == 'READY']
    if authorized and lease is None and any((p.get('installed_runtime') or {}).get('runtime_mode') == 'lvs.thermal.transient.data.v1' for p in ready_plans):
        try:
            from .lvs_storage_thermal_transient import Hold
            lease=Hold()
            profile._thermal_execution_preparation = dict(lease=lease)
        except OSError as exc:
            plans = {k: preparation_failure(p, exc, 'Thermal Assist readiness expired. Review diagnostics')
                     for k, p in plans.items()}
    if lease is not None and not ready_plans:
        lease.close();lease=None  # unavailable storage must not pin an idle root helper
        profile.__dict__.pop('_thermal_execution_preparation', None)
    check_cancel()
    profile._thermal_execution_preparation = dict(stages=schedule(profile), plans=deepcopy(plans),lease=lease)
    return deepcopy(plans)


@contextmanager
def readiness_scope(profile, receipt, *, execution=False):
    """Use a completed preparation for inspection without taking its hold."""
    plans = receipt.get('plans', {}) if preparation_current(profile, receipt) else {}
    if execution:
        system = _ready_system_plans(profile, plans)
        if system and system != receipt.get('reviewed_system_plans'):
            plans = {key: blocked(plan, 'Review and confirm the selected system-drive plan before running')
                     if key in system else plan for key, plan in plans.items()}
    token = _PLANS.set(plans)
    try:
        yield
    finally:
        _PLANS.reset(token)


@contextmanager
def execution_scope(profile, preparation=None):
    # One execution only. Changes to effective configuration cannot reuse a plan.
    receipt = profile.__dict__.pop('_thermal_execution_preparation', {}) if preparation is None else preparation
    try:
        with readiness_scope(profile, receipt, execution=True):
            yield
    finally:
        if receipt.get('lease') is not None:receipt['lease'].close()


def execution_plan(stage):
    plans = _PLANS.get()
    if plans is None:
        return None
    from .lvs_storage_thermal import stage_config
    return deepcopy(plans.get(key(stage)) or dict(status='BLOCKED', execution_ready=False,
        configuration=stage_config(stage).to_dict(),
        requires_consent=False, devices=[], targets=[], selected_devices=[], runnable_devices=[], blocked_devices=[], commands=[],
        backend=dict(status='unavailable'), reasons=['Final run-local Thermal Assist preparation missing or configuration changed']))
