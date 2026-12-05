"""Read-only selection and plain-language presentation for the monitoring tool."""
import json
from datetime import datetime, timezone

from tools.process_monitor import analyze, failure, read_confined

REFERENCE = '2026-12-01T12:03:00Z'
SCENARIOS = {
    'normal': ('normal', REFERENCE),
    'warning': ('warning', REFERENCE),
    'pressure-alarm': ('critical', REFERENCE),
    'temperature-alarm': ('boundary', REFERENCE),
    'missing-readings': ('missing', REFERENCE),
    'stale-data': ('stale', '2026-12-01T12:10:00Z'),
    'stuck-sensor': ('flatline', REFERENCE),
    'rapid-temperature-rise': ('trend', REFERENCE),
}
LABELS = {'temperature_c': ('Temperature', 'C'), 'pressure_kpa': ('Pressure', 'kPa'),
          'flow_l_min': ('Flow', 'L/min')}
QUALITY = {
    'stale_data': 'The readings are too old for this review.',
    'future_timestamp': 'A reading is dated after the review time.',
    'duplicate_timestamp': 'Some readings have duplicate timestamps.',
    'out_of_order': 'The readings are not in chronological order.',
    'sampling_gap': 'There is a gap in the measurement sequence.',
    'invalid_timestamp': 'A timestamp is invalid or is missing its timezone.',
    'insufficient_samples': 'There are too few readings to assess the snapshot.',
    'schema_error': 'The file columns or measurement units do not match the expected format.',
    'row_shape': 'A data row has missing or extra cells.',
    'input_error': 'The snapshot, review time or configuration could not be read safely.',
    'row_limit': 'The snapshot exceeds the supported row limit.',
    'no_snapshot_configured': 'No current equipment snapshot is connected.',
    'monitoring_config_error': 'The monitoring source configuration needs operator review.',
}


def number(value):
    return format(value, '.6g')


def manager_report(context, result):
    """All measurements and severity come from the analyzer, never a model."""
    if context['mode'] == 'unconfigured':
        return ('No current equipment readings are connected.\n'
                'I can show a normal example, a pressure-alarm example, or a missing-reading example.\n'
                'For a plant check, connect an approved CSV snapshot in config/monitoring.json '
                'and review the equipment-specific limits first.')
    mode = 'DEMO — synthetic recorded example, not live plant data' if context['mode']=='demo' else 'RECORDED SNAPSHOT REVIEW'
    status = {'normal': 'Within configured limits', 'warning': 'Inspection recommended',
              'critical': 'Critical alert — operator review required',
              'unknown': 'Unable to confirm condition — operator review required'}[result['status']]
    lines = [mode, 'Equipment: '+context['asset_label'], 'Status: '+status,
             'Reviewed as of: '+str(context['as_of'] or 'not available'), 'Limits: '+context['limits_label']]
    seen=set()
    attention=[]
    for event in result['events']:
        if event['code'] in seen:continue
        seen.add(event['code'])
        sensor=event['code'].split(':')[0];label,unit=LABELS[sensor]
        if 'value' in event:
            attention.append(f"{label} had a {event['level']} reading of {number(event['value'])} {unit}.")
        else:
            attention.append(f"{label} changed at {number(event['slope_per_minute'])} {unit} per minute (trend warning).")
    for code in result['quality']:
        if code in QUALITY:attention.append(QUALITY[code]);continue
        sensor,_,issue=code.partition(':')
        label=LABELS.get(sensor,(sensor,''))[0]
        detail={'invalid_numeric':'has an unusable or missing reading',
                'implausible':'has a reading outside the configured plausible range',
                'flatline':'is constant across the trailing samples; check the sensor',
                'insufficient_valid_samples':'has too few valid timestamped readings'}.get(issue,'needs review ('+code+')')
        attention.append(label+' '+detail+'.')
    if attention:
        lines.append('What needs attention:')
        lines.extend('- '+item for item in attention)
    latest=[f'{LABELS[s][0]} {number(v["latest"])} {LABELS[s][1]}' for s,v in result['sensors'].items()]
    if latest:lines.append('Latest valid readings: '+'; '.join(latest)+'.')
    if result['status']=='critical':
        lines.append('The earlier critical reading remains an alert even if the latest value recovered.')
    next_step={'routine':'Continue routine review under the established operating procedure.',
               'inspect':'Arrange an operator inspection and review the measurements.',
               'contact_operator':'Have the responsible operator review the alert or data problem under the site procedure.'}
    lines.append('Next step: '+next_step[result['recommendation']])
    lines.append('This is an advisory snapshot review; no equipment action or notification was performed.')
    return '\n'.join(lines)


def review(root, *, scenario=None, csv_name=None, as_of=None, now=None):
    """Use a named demo, explicit snapshot, or configured source. Never scans for an arbitrary newest file."""
    context={'mode':'recorded','asset_label':'Equipment snapshot','snapshot':csv_name,
             'limits_label':'Example limits — not validated for real equipment'}
    config_name='config/thresholds.json'
    if scenario is not None:
        if scenario not in SCENARIOS:raise ValueError('unknown demo scenario')
        if csv_name is not None or as_of is not None:raise ValueError('a demo has a fixed snapshot and reference time')
        dataset,as_of=SCENARIOS[scenario]
        csv_name='data/'+dataset+'.csv'
        context.update(mode='demo',asset_label='Demo equipment',snapshot=csv_name)
    elif csv_name is None:
        try:
            cfg=json.loads(read_confined(root,'config/monitoring.json'))
            if set(cfg)!={'asset_label','snapshot','thresholds','limits_label'}:
                raise ValueError('unknown monitoring settings')
            if not all(isinstance(cfg[k],str) and cfg[k].strip() for k in ('asset_label','thresholds','limits_label')):
                raise ValueError('missing monitoring settings')
            if cfg['snapshot'] is None:
                context.update(mode='unconfigured',as_of=None,snapshot=None)
                result=failure('no_snapshot_configured')
                return {'context':context,'analysis':result,'manager_report':manager_report(context,result)}
            if not isinstance(cfg['snapshot'],str):raise ValueError('invalid snapshot setting')
            csv_name=cfg['snapshot'];config_name=cfg['thresholds']
            context.update(asset_label=cfg['asset_label'],snapshot=csv_name,limits_label=cfg['limits_label'])
        except (OSError,ValueError,TypeError,KeyError):
            context.update(as_of=as_of)
            result=failure('monitoring_config_error')
            return {'context':context,'analysis':result,'manager_report':manager_report(context,result)}
    if not isinstance(csv_name,str) or not csv_name.startswith('data/'):
        raise ValueError('CSV must be a data/ relative path')
    if as_of is None:
        clock=now if now is not None else datetime.now(timezone.utc)
        if clock.tzinfo is None:raise ValueError('clock needs a timezone')
        as_of=clock.astimezone(timezone.utc).isoformat()
    context.update(snapshot=csv_name,as_of=as_of)
    result=analyze(root,csv_name,config_name,as_of)
    return {'context':context,'analysis':result,'manager_report':manager_report(context,result)}
