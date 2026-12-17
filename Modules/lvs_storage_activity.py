"""Passive Linux whole-device activity and stage-window aggregation."""
from __future__ import annotations

from collections import Counter, defaultdict
import math
from pathlib import Path
import re


CONTRACT_ID = 'linux_validation_suite.physical_drive_activity'
SCOPE = 'whole_device_block_io'
METRICS = {
    'busy_percent': ('Block busy time', 'percent', 'storage_busy'),
    'read_iops': ('Read IOPS', 'iops', 'storage_iops'),
    'write_iops': ('Write IOPS', 'iops', 'storage_iops'),
    'read_bps': ('Read throughput', 'bytes_per_second', 'storage_throughput'),
    'write_bps': ('Write throughput', 'bytes_per_second', 'storage_throughput'),
}
STATUS = ('unavailable', 'baseline', 'measured', 'counter_reset', 'identity_changed', 'ambiguous')
_COUNTERS = (0, 2, 4, 6, 9)  # read ops/sectors, write ops/sectors, I/O ticks
_DISKSTATS = Path('/proc/diskstats')
_NAMESPACE = re.compile(r'(nvme\d+)n\d+')


def _diskstats(text):
    snapshots = {}
    duplicate_keys = set()
    for line in (text or '').splitlines():
        fields = line.split()
        if len(fields) < 14:
            continue
        try:
            key = (int(fields[0]), int(fields[1]))
            values = tuple(int(fields[index + 3]) for index in _COUNTERS)
        except ValueError:
            continue
        if key in snapshots:
            duplicate_keys.add(key)
        if min(values) >= 0:
            snapshots[key] = (fields[2], values)
    for key in duplicate_keys:
        snapshots.pop(key, None)
    return snapshots


class PhysicalDriveActivity:
    def __init__(self, devices, primary, read_text, same_endpoint):
        self.read_text = read_text
        self.same_endpoint = same_endpoint
        self.previous = {}
        self.sources = []
        self.members = {}
        self.ambiguous = set()
        groups = defaultdict(list)
        identity_groups = defaultdict(set)
        serial_groups = defaultdict(set)
        kernel_counts = Counter()
        path_counts = Counter()
        for name, row in devices.items():
            identity = row['identity']
            group = self._group(name, row)
            groups[group].append(name)
            identity_groups[identity['device_id']].add(group)
            if identity['serial']:
                serial_groups[row['transport'], identity['serial']].add(group)
            kernel_counts[(identity.get('major'), identity.get('minor'))] += 1
            path_counts[identity['sysfs']] += 1
        for name, source in primary.items():
            members = groups[self._group(name, devices[name])]
            namespace = _NAMESPACE.fullmatch(name)
            stem = f"storage_drive_{source['drive_index']}_activity"
            self.members[stem] = [devices[member]['identity'] for member in members]
            if any(len(identity_groups[d['device_id']]) > 1 or path_counts[d['sysfs']] > 1
                   or len(serial_groups[devices[d['name']]['transport'], d['serial']]) > 1
                   or kernel_counts[(d['major'], d['minor'])] > 1
                   for d in self.members[stem] if 'major' in d and 'minor' in d):
                self.ambiguous.add(stem)
            self.sources.append({
                'stem': stem, 'drive_index': source['drive_index'],
                'physical_drive_id': source['physical_drive_id'],
                'block_device': name, 'block_devices': members,
                'label': source['device_name'], 'attachment': source['attachment'],
                'serial': source.get('serial'), 'drive_class': source.get('drive_class'),
                'provider': 'linux_diskstats',
                'namespace_controller': namespace[1] if namespace else None,
                'busy_available': len(members) == 1 and stem not in self.ambiguous,
                'identity_status': 'ambiguous' if stem in self.ambiguous else 'associated',
            })

    @staticmethod
    def _group(name, row):
        if row['transport'] == 'nvme':
            return ('nvme', str(Path(row['identity']['sysfs']).parent))
        return ('endpoint', name)

    def _snapshot(self, source, disks, namespaces):
        stem = source['stem']
        if stem in self.ambiguous:
            return 'ambiguous', None
        controller = source['namespace_controller']
        if controller and namespaces[controller] - set(source['block_devices']):
            return 'identity_changed', None
        records = []
        for identity in self.members[stem]:
            name = identity['name']
            if not self.same_endpoint(name, identity):
                return 'identity_changed', None
            entry = disks.get((identity.get('major'), identity.get('minor')))
            if entry is None:
                return 'unavailable', None
            if entry[0] != name:
                return 'identity_changed', None
            records.append(entry[1])
        return 'baseline', records

    def sample(self, timestamp):
        if not self.sources:
            return {}
        disks = _diskstats(self.read_text(_DISKSTATS))
        namespaces = defaultdict(set)
        for name, _ in disks.values():
            if match := _NAMESPACE.fullmatch(name):
                namespaces[match[1]].add(name)
        values = {}
        for source in self.sources:
            stem = source['stem']
            status, current = self._snapshot(source, disks, namespaces)
            previous = self.previous.pop(stem, None)
            if current is not None:
                self.previous[stem] = (timestamp, current)
            interval = None
            rates = (None,) * len(METRICS)
            if current is not None and previous is not None and timestamp > previous[0]:
                deltas = [tuple(new - old for old, new in zip(before, after))
                          for before, after in zip(previous[1], current)]
                if any(min(delta) < 0 for delta in deltas):
                    status = 'counter_reset'
                else:
                    status = 'measured'
                    interval = timestamp - previous[0]
                    reads, read_sectors, writes, write_sectors, busy_ms = map(sum, zip(*deltas))
                    # Integer millisecond counters and sampling skew can overshoot by a tick.
                    # An overlong interval above that tolerance is unavailable as busy time.
                    busy = (min(100.0, busy_ms / interval / 10)
                            if source['busy_available'] and busy_ms <= interval * 1000 + 10 else None)
                    rates = (busy, reads / interval, writes / interval,
                             read_sectors * 512 / interval, write_sectors * 512 / interval)
            values.update({f'{stem}_{metric}': value for metric, value in zip(METRICS, rates)})
            values[f'{stem}_status'] = STATUS.index(status)
            values[f'{stem}_end_monotonic'] = timestamp
            values[f'{stem}_interval_seconds'] = interval
        return values


def activity_catalog(sources):
    return {
        'contract_id': CONTRACT_ID, 'contract_version': 1, 'scope': SCOPE,
        'status_codes': dict(enumerate(STATUS)), 'drives': sources,
    }


def storage_activity_fields(catalog):
    for source in catalog['drives']:
        fields = {metric: (label, unit) for metric, (label, unit, _) in METRICS.items()}
        fields.update(status=('Activity sample status', ''), end_monotonic=('Interval end', 'seconds'),
                      interval_seconds=('Interval duration', 'seconds'))
        for metric, (label, unit) in fields.items():
            field = f"{source['stem']}_{metric}"
            yield field, {
                'field': field, 'category': 'storage', 'metric': metric, 'provider': source['provider'],
                'label': f"{source['label']} ({source['block_device']}) {label}", 'path': str(_DISKSTATS),
                'drive_index': source['drive_index'], 'physical_drive_id': source['physical_drive_id'],
                'device_name': source['label'], 'block_name': source['block_device'],
                'serial': source['serial'], 'attachment': source['attachment'], 'drive_class': source['drive_class'],
                'normalized_units': unit, 'source_scope': SCOPE, 'measurement_semantics': 'kernel_counter_delta',
            }


def metric_for_field(field):
    prefix, marker, metric = field.rpartition('_activity_')
    if prefix.startswith('storage_drive_') and marker:
        return METRICS.get(metric)
    return None


def activity_interval(stem, values, start, end):
    stop = values.get(f'{stem}_end_monotonic')
    duration = values.get(f'{stem}_interval_seconds')
    if (not isinstance(stop, (int, float)) or not math.isfinite(stop)
            or not isinstance(duration, (int, float)) or not math.isfinite(duration) or duration <= 0):
        return None
    if stop - duration < start or stop > end:
        return None
    return stop, duration


def summarize_activity(catalog, rows, start, end):
    """Use whole observed intervals inside the analysis window for weighted statistics."""
    drives = catalog.get('drives', [])
    if not drives:
        return None
    window = max(0.0, end - start)
    result = {key: catalog[key] for key in ('contract_id', 'contract_version', 'scope')}
    result['analysis_window_seconds'] = window
    result['drives'] = []
    for source in drives:
        stem = source['stem']
        metrics = {metric: [] for metric in METRICS}
        statuses = Counter()
        previous_stop = start
        for timestamp, values in rows:
            observed_at = values.get(f'{stem}_end_monotonic', timestamp)
            status = values.get(f'{stem}_status')
            if (isinstance(observed_at, (int, float)) and start <= observed_at <= end
                    and isinstance(status, (int, float)) and status in range(len(STATUS))):
                statuses[STATUS[int(status)]] += 1
            interval = activity_interval(stem, values, start, end)
            if interval is None:
                continue
            stop, duration = interval
            if stop <= previous_stop or stop - duration < previous_stop - 1e-6:
                continue
            previous_stop = stop
            for metric, samples in metrics.items():
                value = values.get(f'{stem}_{metric}')
                if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0:
                    samples.append((value, duration))
        output = {}
        for metric, samples in metrics.items():
            observed = sum(duration for _, duration in samples)
            output[metric] = {
                'unit': METRICS[metric][1],
                'min': min((value for value, _ in samples), default=None),
                'avg': sum(value * duration for value, duration in samples) / observed if observed else None,
                'max': max((value for value, _ in samples), default=None),
                'sample_count': len(samples), 'observed_seconds': round(observed, 6),
                'coverage_fraction': min(1.0, observed / window) if window else None,
            }
        result['drives'].append(dict(source, metrics=output, status_counts=dict(statuses)))
    return result
