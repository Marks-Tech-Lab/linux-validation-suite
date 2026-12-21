"""Version-1 thermal contracts and pure pilot planning.

These provisional rate policies do not establish hardware or thermal acceptance.
The shared providers remain experimental and require explicit authorization.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field, replace
import math
from typing import Any

VERSION = 1
POLICY = 'thermal_pilot_v1'
MODERATE_POLICY = 'thermal_moderate_v2'
GROUPS = ('all_internal', 'sata_sas', 'nvme', 'hdd', 'ssd', 'individual')
ACCESS_MODES = ('exclusive', 'shared_readonly_opt_in')
STATES = ('discovered', 'selected', 'blocked', 'ready', 'running', 'completed',
          'failed', 'cancelled', 'incomplete', 'skipped')
# 64 KiB reference operations, deliberately low pilot ceilings; not rated IOPS.
CEILINGS = {'hdd': (30, 2 * 1024**2), 'ssd': (128, 8 * 1024**2),
            'nvme': (256, 16 * 1024**2)}
MODERATE_BLOCK_SIZE = 65536
# The reviewed 50% operating points are also the provisional upper bounds.
MODERATE_DATA_IOPS = {'hdd': 40, 'ssd': 1024, 'nvme': 2048}
NVME_WARNING_C = 70
NVME_STOP_C = 90
SHARED_DATA_TEMPERATURE_DEFAULTS = {'hdd': (50, 70), 'ssd': (60, 90)}

def valid_configured_temperature(value):
    if type(value) not in (int, float):
        return False
    try:
        return value > 0 and math.isfinite(value)
    except OverflowError:
        return False


class ThermalAdmissionEnded(ValueError):
    """Authorization ended; stop owned work and reconcile its actual evidence."""


def integer(value: Any, low: int, high: int, name: str) -> None:
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'{name} must be an integer between {low} and {high}')


def canonical_lease_identity(value, *, optional=False):
    """JSON representation of the exact kernel (st_dev, st_ino), never coercion."""
    if value is None and optional:return None
    if (not isinstance(value,(tuple,list)) or len(value)!=2 or
            any(type(v) is not int or not 0<=v<=2**64-1 for v in value)):
        raise ValueError('Expected two nonnegative uint64 kernel lease identity integers')
    return list(value)


@dataclass(frozen=True)
class ThermalConfig:
    contract_id: str = 'lvs.storage_thermal.config'
    contract_version: int = VERSION
    access_mode: str = 'exclusive'
    system_device_ids: tuple[str, ...] = ()
    control_plane_colocation: bool = False
    system_swap: bool = False
    aggregate_iops_limit: int | None = None
    aggregate_bps_limit: int | None = None
    selection: str = 'all_internal'
    device_ids: tuple[str, ...] = ()
    intensity_percent: int = 50
    system_intensity_percent: int = 25
    per_device_percent: dict[str, int] = field(default_factory=dict)
    duration_seconds: int = 120
    block_size: int = 65536
    rate_mode: str = 'percent'
    iops: int | None = None
    bandwidth_bytes_per_second: int | None = None
    monitoring: str = 'required'
    unmonitored_approval: str = ''
    temperature_limit_c: float | None = None
    temperature_warning_c: float | None = None
    scheduling: str = 'normal'
    queue_depth: int = 1
    policy: str = POLICY

    def __post_init__(self):
        if (self.contract_id != 'lvs.storage_thermal.config' or self.contract_version != VERSION
                or type(self.contract_version) is not int or self.policy not in (POLICY, MODERATE_POLICY)):
            raise ValueError('unsupported thermal configuration contract/policy')
        if self.access_mode not in ACCESS_MODES:raise ValueError('unsupported access mode')
        if type(self.control_plane_colocation) is not bool or type(self.system_swap) is not bool:
            raise ValueError('system authorization flags must be booleans')
        if (not isinstance(self.system_device_ids,(tuple,list)) or
                any(type(v) is not str or not v.strip() for v in self.system_device_ids) or
                len(set(self.system_device_ids))!=len(self.system_device_ids)):
            raise ValueError('explicit distinct system physical IDs required')
        if self.system_device_ids:
            if self.access_mode != 'shared_readonly_opt_in' or not self.control_plane_colocation:
                raise ValueError('system authorization requires shared access and explicit co-location')
            if self.selection == 'individual' and not set(self.system_device_ids) <= set(self.device_ids):
                raise ValueError('system authorization must identify an individually selected drive')
            if self.selection != 'individual' and len(self.system_device_ids) != 1:
                raise ValueError('a data group can include only one explicitly authorized system drive')
        elif self.control_plane_colocation or self.system_swap:
            raise ValueError('co-location/swap authorization requires explicit system IDs')
        for name,value in (('aggregate IOPS',self.aggregate_iops_limit),('aggregate bytes/s',self.aggregate_bps_limit)):
            if value is not None:integer(value,1,2**40,name)
        if self.access_mode!='exclusive' and (self.aggregate_iops_limit is None or self.aggregate_bps_limit is None):
            raise ValueError('shared opt-in requires explicit aggregate IOPS/bandwidth budgets')
        if self.selection not in GROUPS or self.scheduling != 'normal' or self.queue_depth != 1:
            raise ValueError('unsupported selection/scheduling/queue depth')
        integer(self.queue_depth, 1, 1, 'queue depth')
        if not isinstance(self.per_device_percent, dict):
            raise ValueError('per-device overrides must be a mapping')
        if not isinstance(self.device_ids, (tuple, list)) or any(not isinstance(v, str) or not v.strip() for v in self.device_ids):
            raise ValueError('invalid stable device IDs')
        if len(set(self.device_ids)) != len(self.device_ids) or (self.selection == 'individual' and not self.device_ids):
            raise ValueError('individual selection needs distinct device IDs')
        for value in (self.intensity_percent, self.system_intensity_percent, *self.per_device_percent.values()):
            integer(value, 0, 100, 'intensity')
        if any(not isinstance(k, str) or not k.strip() for k in self.per_device_percent):
            raise ValueError('per-device overrides require stable IDs')
        integer(self.duration_seconds, 1, 86400, 'duration')
        integer(self.block_size, 4096, 1048576, 'read size')
        if self.block_size & (self.block_size - 1):
            raise ValueError('read size must be a power of two')
        if self.rate_mode not in ('percent', 'advanced'):
            raise ValueError('unsupported rate mode')
        if self.rate_mode == 'percent' and (self.iops is not None or self.bandwidth_bytes_per_second is not None):
            raise ValueError('percentage and advanced rates are distinct modes')
        if self.rate_mode == 'advanced' and self.iops is None and self.bandwidth_bytes_per_second is None:
            raise ValueError('advanced mode needs a rate')
        for name, value in (('IOPS', self.iops), ('bandwidth', self.bandwidth_bytes_per_second)):
            if value is not None:
                integer(value, 1, 2**40, name)
        if self.monitoring not in ('required', 'approved_unmonitored'):
            raise ValueError('unsupported monitoring policy')
        if not isinstance(self.unmonitored_approval, str) or (self.monitoring == 'approved_unmonitored' and not self.unmonitored_approval.strip()):
            raise ValueError('unmonitored activity requires explicit approval evidence')
        if self.temperature_limit_c is not None and not valid_configured_temperature(self.temperature_limit_c):
            raise ValueError('Emergency stop temperature must be a finite positive Celsius value')
        if self.temperature_warning_c is not None and (
                not valid_configured_temperature(self.temperature_warning_c)
                or self.temperature_limit_c is not None and self.temperature_warning_c >= self.temperature_limit_c):
            raise ValueError('Warning temperature must be a finite positive Celsius value below the emergency stop')

    def to_dict(self):
        return asdict(self)


def effective_temperature_config(config: ThermalConfig, drive_class: str) -> ThermalConfig:
    """Resolve missing limits using discovered media class and operator settings."""
    if drive_class == 'nvme':
        default_warning, default_stop = NVME_WARNING_C, NVME_STOP_C
    elif config.access_mode == 'shared_readonly_opt_in' and drive_class in SHARED_DATA_TEMPERATURE_DEFAULTS:
        default_warning, default_stop = SHARED_DATA_TEMPERATURE_DEFAULTS[drive_class]
    else:
        return config
    stop = config.temperature_limit_c if config.temperature_limit_c is not None else default_stop
    warning = config.temperature_warning_c
    if warning is None and default_warning < stop:
        warning = default_warning
    return replace(config, temperature_limit_c=stop, temperature_warning_c=warning)


def pilot_rate(config: ThermalConfig, device_id: str, drive_class: str, *, system: bool = False) -> dict:
    """Resolve the recorded policy to a bounded per-drive IOPS and byte rate."""
    ThermalConfig(**config.to_dict())  # revalidate nested mutable JSON containers
    if drive_class not in CEILINGS:
        raise ValueError('unknown drive class; no capacity/model-based fallback')
    maximum_iops, maximum_bps = CEILINGS[drive_class]
    moderate = (config.policy == MODERATE_POLICY and not system
                and config.access_mode == 'shared_readonly_opt_in' and config.monitoring == 'required'
                and config.block_size == MODERATE_BLOCK_SIZE)
    if moderate:
        maximum_iops = MODERATE_DATA_IOPS[drive_class]
        maximum_bps = maximum_iops * MODERATE_BLOCK_SIZE
    percent = config.per_device_percent.get(device_id,
                config.system_intensity_percent if system else config.intensity_percent)
    limits = [maximum_iops, maximum_bps / config.block_size]
    if config.rate_mode == 'percent':
        full_rate_percent = 50 if moderate else 100
        requested = min(limits) * min(percent, full_rate_percent) / full_rate_percent
    else:
        if config.iops is not None:
            limits.append(config.iops)
        if config.bandwidth_bytes_per_second is not None:
            limits.append(config.bandwidth_bytes_per_second / config.block_size)
        requested = min(limits)
    effective = math.floor(requested)
    if requested > 0 and effective == 0:
        raise ValueError('requested rate below one IOPS; no upward rounding or hidden burst mode')
    return dict(policy=config.policy, provisional=True, drive_class=drive_class,
                requested_percent=percent if config.rate_mode == 'percent' else None,
                rate_mode=config.rate_mode, ceiling_iops=maximum_iops, ceiling_bps=maximum_bps,
                requested_iops=requested, effective_iops=effective,
                effective_bps=effective * config.block_size, block_size=config.block_size,
                rounding='floor_to_whole_iops', physical_thermal_acceptance=False)


@dataclass
class ThermalDevice:
    device_id: str
    identity: dict[str, Any]
    state: str = 'discovered'
    selected: bool = False
    system_drive: bool = False
    reasons: list[str] = field(default_factory=list)
    rate: dict[str, Any] = field(default_factory=dict)
    system_authorization: dict = field(default_factory=dict)

    def validate(self):
        if not self.device_id or not isinstance(self.identity, dict) or self.state not in STATES:
            raise ValueError('invalid device contract')
        if self.state == 'blocked' and not self.reasons:
            raise ValueError('blocked devices require reasons')
        if self.state in ('ready', 'running', 'completed') and not self.selected:
            raise ValueError('execution state requires selection')
        if self.system_drive and self.state in ('ready', 'running', 'completed'):
            from .lvs_storage_thermal_system import valid_system_proof
            if not valid_system_proof(self.system_authorization,self.device_id):
                raise ValueError('system-drive execution has no approved backend')


def ambiguous_execution_identities(inventory, referenced_ids=()):
    """Conflicting endpoints can remain in inventory only outside execution."""
    counts = Counter()
    execution_ids = set(referenced_ids)
    for device_id, state in inventory:
        counts[device_id] += 1
        if state not in ('blocked', 'discovered'):
            execution_ids.add(device_id)
    return {device_id for device_id in execution_ids if counts[device_id] > 1}


def readiness(config: ThermalConfig, devices: list[ThermalDevice], backend: dict,
              *, source_provenance: dict | None = None, hardware_identity: dict | None = None,
              launch_implemented: bool = False, commands: list | None = None) -> dict:
    """Serialize a caller's resolved evidence; never discovers or authorizes devices."""
    ThermalConfig(**config.to_dict())
    for device in devices:
        device.validate()
    runnable = [d.device_id for d in devices if d.selected and d.state == 'ready']
    blocked = list(dict.fromkeys(d.device_id for d in devices if d.selected and d.state == 'blocked'))
    # Keep all conflicting inventory endpoints for diagnostics, outside execution.
    command_ids = [command['device_id'] for command in commands or []]
    if (ambiguous_execution_identities(((d.device_id, d.state) for d in devices), command_ids)
            or len(set(command_ids)) != len(command_ids)):
        raise ValueError('ambiguous physical target in execution plan')
    ok = bool(runnable) and not blocked and backend.get('status') == 'available'
    return dict(contract_id='lvs.storage_thermal.readiness', contract_version=VERSION,
                status='READY' if ok and launch_implemented and commands else 'BLOCKED',
                eligibility_status='ELIGIBLE' if ok else 'BLOCKED',
                completion_scope='readiness_only_not_execution',
                configuration=config.to_dict(), devices=[asdict(d) for d in devices], backend=backend,
                source_provenance=source_provenance or {}, hardware_identity=hardware_identity or {},
                candidate_devices=runnable if ok else [], runnable_devices=runnable if ok and launch_implemented and commands else [],
                blocked_devices=blocked, commands=commands or [], launch_implemented=launch_implemented,
                reasons=[] if ok and launch_implemented and commands else ['no approved runnable workload in this readiness decision'])


@dataclass
class ThermalResult:
    device_id: str
    identity: dict[str, Any]
    contract_id: str = 'lvs.storage_thermal.result'
    contract_version: int = VERSION
    state: str = 'selected'
    activity_scope: str = 'unverified'
    access_mode: str = 'exclusive'
    system_authorization: dict = field(default_factory=dict)
    source_provenance: dict = field(default_factory=dict)
    executable_provenance: dict = field(default_factory=dict)
    effective_rate: dict = field(default_factory=dict)
    started_monotonic: float | None = None
    ended_monotonic: float | None = None
    launch_requested_monotonic: float | None = None
    duration_completed: bool = False
    cleanup_confirmed: bool = False
    terminal_published: bool = False
    identity_unchanged: bool = False
    guard_confirmed: bool = False
    provenance_confirmed: bool = False
    forced_kill: bool = False
    shutdown_timed_out: bool = False
    safety_stop: bool = False
    exit_code: int | None = None
    read_ios: int = 0
    read_bytes: int = 0
    write_ios: int = 0
    discard_ios: int = 0
    flush_ios: int = 0
    errors: int = 0
    outstanding_descriptors: int = 0
    temperature_status: str = 'unmeasured'
    heating_status: str = 'unmeasured'
    stop_reason: str = ''
    topology_revalidation: dict = field(default_factory=dict)

    def to_dict(self):
        if self.state not in STATES or not self.device_id or not isinstance(self.identity, dict):
            raise ValueError('invalid result contract')
        return asdict(self)


# fio reports millisecond runtime; parent sampling is 100 ms. This allowance
# covers observation/rounding only, never missing configured fio runtime.
TIMING_OBSERVATION_TOLERANCE = 0.1
SUCCESSFUL_EXIT_GRACE = 5.0  # existing runner completion timeout


def fio_observed_rates(record):
    """Derive achieved rates from final fio counters and its own active interval."""
    activity = record.get('fio_activity')
    active = activity.get('active_seconds') if isinstance(activity, dict) else None
    ios, size = record.get('read_ios'), record.get('read_bytes')
    if (type(active) not in (int, float) or active <= 0
            or any(type(count) is not int or count < 0 for count in (ios, size))):
        return None
    try:
        rates = (ios / active, size / active)
        if math.isfinite(active) and all(math.isfinite(rate) for rate in rates):
            return rates
    except OverflowError:
        pass
    return None


def fio_rate_summary(record):
    """Keep planned workload and measured activity distinct in operator results."""
    planned = record.get('effective_rate')
    planned = planned if isinstance(planned, dict) else {}
    effective_iops, effective_bps = planned.get('effective_iops'), planned.get('effective_bps')
    text = (f'Planned {effective_iops} IOPS / {effective_bps} B/s' if
            type(effective_iops) is int and type(effective_bps) is int else 'Planned rate unavailable')
    rates = fio_observed_rates(record)
    if rates is None:
        return text + '. Achieved fio rate unavailable.'
    active = record['fio_activity']['active_seconds']
    return text + f'. Achieved {rates[0]:.2f} IOPS / {rates[1]:.2f} B/s over {active:.3f} s of fio activity.'


def device_timing_errors(record, configured_seconds=None, context=None, observed_ns=None, closed_ns=None, admission_ns=None):
    errors=[]
    def finite(v):return type(v) in (int,float) and math.isfinite(v)
    start,end=record.get('started_monotonic'),record.get('ended_monotonic')
    activity=record.get('fio_activity') or {}
    active=activity.get('active_seconds') if isinstance(activity,dict) else None
    if not finite(start) or not finite(end) or end<start:
        return ['Missing or impossible worker timestamps']
    launched=record.get('launch_requested_monotonic')
    earliest=start if launched is None else launched
    if not finite(earliest) or earliest>start:return ['Invalid launch-request timestamp']
    if admission_ns is not None:
        if type(admission_ns) is not int:return ['Invalid native admission timestamp']
        if launched is not None and earliest>admission_ns/1e9+TIMING_OBSERVATION_TOLERANCE:return ['Launch request postdates native admission']
        earliest=max(earliest,admission_ns/1e9)
    if not finite(active) or active<=0:errors.append('Missing or invalid independent fio runtime')
    else:
        if active>end-earliest+TIMING_OBSERVATION_TOLERANCE:errors.append('fio runtime exceeds observed worker lifetime')
        if configured_seconds is not None and (not finite(configured_seconds) or active<configured_seconds):
            errors.append('fio runtime does not complete effective configured duration')
    # Older evidence may contain only active_seconds. When a producer supplies
    # achieved rates, both must agree with the independent counters and runtime.
    fields = ('achieved_iops', 'achieved_bps')
    if isinstance(activity, dict) and any(field in activity for field in fields):
        rates = fio_observed_rates(record)
        try:
            consistent = rates is not None and all(
                type(activity.get(field)) in (int, float)
                and math.isclose(activity[field], expected, rel_tol=1e-9)
                for field, expected in zip(fields, rates)
            )
        except OverflowError:
            consistent = False
        if not consistent:
            errors.append('Achieved fio rates disagree with final read counters or active runtime')
    if record.get('duration_completed') is not True:errors.append('Duration completion not established')
    if context is not None:
        low,high=context['started_ns']/1e9,context['deadline_ns']/1e9
        if not low<=earliest<=start<high:errors.append('Worker start outside authorized window')
        if closed_ns is not None:high=min(high,closed_ns/1e9)
        if finite(active) and earliest+active>high+TIMING_OBSERVATION_TOLERANCE+1e-6:
            errors.append('Reported activity extends beyond authorized read window')
        if end>high+SUCCESSFUL_EXIT_GRACE:errors.append('Worker completion exceeds authorized shutdown allowance')
    if observed_ns is not None and end>observed_ns/1e9+TIMING_OBSERVATION_TOLERANCE:
        errors.append('Worker completion lies after primary terminal observation')
    return errors


def result_successful(record: dict) -> bool:
    """Strict terminal contract; arithmetic/integrity verification is not claimed."""
    if not isinstance(record, dict):
        return False
    required = ('duration_completed', 'cleanup_confirmed', 'terminal_published', 'identity_unchanged', 'provenance_confirmed')
    rate = record.get('effective_rate')
    if not isinstance(rate, dict):
        return False
    block_size = rate.get('block_size')
    if type(block_size) is not int or not 4096 <= block_size <= 1048576 or block_size & (block_size-1):
        return False
    started, ended = record.get('started_monotonic'), record.get('ended_monotonic')
    if (type(started) not in (int, float) or type(ended) not in (int, float)
            or not math.isfinite(started) or not math.isfinite(ended) or ended < started):
        return False
    return (record.get('contract_id') == 'lvs.storage_thermal.result'
            and type(record.get('contract_version')) is int and record['contract_version'] == VERSION
            and record.get('state') == 'completed'
            and not device_timing_errors(record,record.get('configured_duration_seconds'))
            and isinstance(record.get('device_id'), str) and bool(record['device_id'].strip())
            and isinstance(record.get('identity'), dict) and bool(record['identity'])
            and all(isinstance(record.get(k), dict) and bool(record[k]) for k in
                    ('source_provenance', 'executable_provenance'))
            and all(record.get(k) is False for k in ('forced_kill', 'shutdown_timed_out', 'safety_stop'))
            and all(record.get(k) is True for k in required)
            and type(record.get('exit_code')) is int and record['exit_code'] == 0
            and type(record.get('read_ios')) is int and record['read_ios'] > 0
            and type(record.get('read_bytes')) is int and record['read_bytes'] == record['read_ios'] * block_size
            and all(type(record.get(k)) is int and record[k] == 0 for k in
                    ('errors', 'write_ios', 'discard_ios', 'flush_ios', 'outstanding_descriptors'))
            and record.get('guard_confirmed') is True)


def stage_config(stage):
    values = asdict(stage.modules.storage_thermal)
    budget_mode = values.pop('budget_mode', 'manual')
    if budget_mode not in ('manual', 'automatic'):raise ValueError('unsupported aggregate budget mode')
    if budget_mode == 'automatic':
        # An unresolved automatic plan cannot admit useful reads. Foreground
        # preparation replaces this probe-only cap using authoritative rates.
        values['aggregate_iops_limit'],values['aggregate_bps_limit'] = getattr(
            stage.modules.storage_thermal, '_resolved_aggregate_limits', (1, 1))
    if type(values["enabled"]) is not bool:
        raise ValueError("Thermal enabled must be a boolean")
    values.pop('enabled')
    # Dynamic run-local attributes are excluded from dataclass/profile JSON.
    for key in ('system_device_ids','control_plane_colocation','system_swap'):
        if hasattr(stage.modules.storage_thermal,'_'+key):values[key]=getattr(stage.modules.storage_thermal,'_'+key)
    # Saved profiles express intent only. The session must explicitly approve
    # the entire bounded scope before this placeholder can become executable.
    if values['monitoring'] == 'approved_unmonitored':
        values['unmonitored_approval'] = 'pending explicit run-local approval'
    duration = stage.duration_seconds if stage.modules.storage_thermal.enabled else 120
    policy = MODERATE_POLICY if values['access_mode'] == 'shared_readonly_opt_in' else POLICY
    return ThermalConfig(**values, duration_seconds=duration, policy=policy)
