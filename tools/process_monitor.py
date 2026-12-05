"""Deterministic, read-only CSV monitor. Python 3.10+, standard library only."""
import argparse
import csv
import hashlib
import io
import json
import math
from datetime import datetime, timezone
from pathlib import Path

SENSORS = ('temperature_c', 'pressure_kpa', 'flow_l_min')
MAX_BYTES = 2_000_000
MAX_ROWS = 10000


def timestamp(value):
    dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError('timestamp needs timezone')
    return dt.astimezone(timezone.utc)


def read_confined(root, name):
    base = Path(root).resolve(strict=True)
    path = (base / name).resolve(strict=True)
    if not path.is_relative_to(base) or not path.is_file():
        raise ValueError('path outside allowed root or not a regular file')
    # Bounded read also protects against growth between stat and open.
    with path.open('rb') as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError('file too large')
    return raw


def validate_config(cfg):
    if set(cfg) != {'sensors', 'quality'} or set(cfg['sensors']) != set(SENSORS):
        raise ValueError('invalid config keys')
    q = cfg['quality']
    if set(q) != {'max_age_seconds', 'max_gap_seconds', 'min_samples', 'flatline_samples'}:
        raise ValueError('invalid quality keys')
    for key, value in q.items():
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError('quality limits must be positive finite numbers')
    for key in ('min_samples', 'flatline_samples'):
        if type(q[key]) is not int or not 2 <= q[key] <= MAX_ROWS:
            raise ValueError('sample counts must be integers in 2..10000')
    keys = ('plausible_min', 'critical_min', 'warning_min', 'warning_max', 'critical_max', 'plausible_max')
    for limits in cfg['sensors'].values():
        if set(limits) != set(keys) | {'max_abs_slope_per_minute'}:
            raise ValueError('invalid sensor limits')
        if any(type(v) not in (int, float) or not math.isfinite(v) for v in limits.values()):
            raise ValueError('limits must be finite numbers')
        values = [limits[k] for k in keys]
        if values != sorted(values) or len(set(values)) != len(values):
            raise ValueError('limits must be strictly increasing')
        if limits['max_abs_slope_per_minute'] <= 0:
            raise ValueError('slope limit must be positive')


def failure(code='input_error'):
    return {'schema_version': 1, 'status': 'unknown', 'escalate': True,
            'recommendation': 'contact_operator', 'quality': [code], 'events': [],
            'sensors': {}, 'error': code}


def analyze(root, csv_name, config_name, as_of):
    """Never writes files or uses network, subprocesses, device APIs, or current time.

    root is a trusted operator boundary, not a model-controlled argument.
    All rows in the supplied bounded snapshot are analyzed; timestamps are not sorted.
    """
    try:
        now = timestamp(as_of)
        raw = read_confined(root, csv_name)
        config_raw = read_confined(root, config_name)
        cfg = json.loads(config_raw)
        validate_config(cfg)
        reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')), strict=True)
        if reader.fieldnames != ['timestamp', *SENSORS]:
            return failure('schema_error')
        rows = []
        for row in reader:
            if len(rows) >= MAX_ROWS:
                return failure('row_limit')
            rows.append(row)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, csv.Error, UnicodeError):
        return failure()

    issues, events = set(), []
    q = cfg['quality']
    times, valid = [], {s: [] for s in SENSORS}
    if len(rows) < q['min_samples']:
        issues.add('insufficient_samples')
    for index, row in enumerate(rows, 2):
        if None in row or any(v is None for v in row.values()):
            issues.add('row_shape')
        try:
            t = timestamp(row['timestamp'])
            times.append(t)
            if t > now:
                issues.add('future_timestamp')
        except (ValueError, TypeError, AttributeError):
            t = None
            issues.add('invalid_timestamp')
        for sensor in SENSORS:
            try:
                value = float(row[sensor])
                if not math.isfinite(value):
                    raise ValueError('nonfinite')
            except (ValueError, TypeError):
                issues.add(sensor + ':invalid_numeric')
                continue
            limits = cfg['sensors'][sensor]
            if not limits['plausible_min'] <= value <= limits['plausible_max']:
                issues.add(sensor + ':implausible')
                continue
            if value <= limits['critical_min'] or value >= limits['critical_max']:
                level = 'critical'
            elif value <= limits['warning_min'] or value >= limits['warning_max']:
                level = 'warning'
            else:
                level = None
            if level:
                events.append({'code': sensor + ':' + level, 'level': level,
                               'row': index, 'value': value})
            if t is not None:
                valid[sensor].append((t, value))
    if times:
        if (now - max(times)).total_seconds() > q['max_age_seconds']:
            issues.add('stale_data')
        for before, after in zip(times, times[1:]):
            delta = (after - before).total_seconds()
            if delta == 0:
                issues.add('duplicate_timestamp')
            elif delta < 0:
                issues.add('out_of_order')
            elif delta > q['max_gap_seconds']:
                issues.add('sampling_gap')
    stats = {}
    for sensor, pairs in valid.items():
        values = [p[1] for p in pairs]
        if len(values) < q['min_samples']:
            issues.add(sensor + ':insufficient_valid_samples')
        if not values:
            continue
        chronological = sorted(pairs, key=lambda p: p[0])
        first, last = chronological[0], chronological[-1]
        minutes = (last[0] - first[0]).total_seconds() / 60
        slope = (last[1] - first[1]) / minutes if minutes > 0 else None
        tail = [p[1] for p in chronological[-q['flatline_samples']:]]
        if len(tail) >= q['flatline_samples'] and len(set(tail)) == 1:
            issues.add(sensor + ':flatline')
        if slope is not None and abs(slope) > cfg['sensors'][sensor]['max_abs_slope_per_minute']:
            events.append({'code': sensor + ':trend', 'level': 'warning',
                           'slope_per_minute': round(slope, 6)})
        stats[sensor] = {'count': len(values), 'min': min(values), 'max': max(values),
                         'mean': round(sum(values) / len(values), 6), 'latest': last[1],
                         'slope_per_minute': round(slope, 6) if slope is not None else None}
    critical = any(e['level'] == 'critical' for e in events)
    status = 'critical' if critical else 'unknown' if issues else 'warning' if events else 'normal'
    escalate = critical or bool(issues)
    return {'schema_version': 1, 'as_of': as_of, 'rows': len(rows),
            'input_sha256': hashlib.sha256(raw).hexdigest(),
            'config_sha256': hashlib.sha256(config_raw).hexdigest(),
            'status': status, 'escalate': escalate,
            'recommendation': 'contact_operator' if escalate else 'inspect' if events else 'routine',
            'quality': sorted(issues), 'events': events, 'sensors': stats}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--csv', required=True)
    parser.add_argument('--config', default='config/thresholds.json')
    parser.add_argument('--as-of', required=True, help='ISO 8601 with timezone; no implicit clock')
    args = parser.parse_args()
    result = analyze(args.root, args.csv, args.config, args.as_of)
    print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 2 if result.get('error') else 0


if __name__ == '__main__':
    raise SystemExit(main())
