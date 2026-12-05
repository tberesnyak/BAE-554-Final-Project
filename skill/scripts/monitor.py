"""Self-contained installed skill launcher with a fixed input/config root."""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INPUT_ROOT = ROOT if (ROOT / 'tools/process_monitor.py').exists() else ROOT.parent
sys.path.insert(0, str(INPUT_ROOT))
from tools.manager_monitor import review, SCENARIOS


def main():
    p = argparse.ArgumentParser(description=__doc__)
    modes=p.add_mutually_exclusive_group()
    modes.add_argument('--csv')
    modes.add_argument('--scenario',choices=sorted(SCENARIOS))
    modes.add_argument('--latest',action='store_true',help='Use the operator-configured snapshot; never chooses a demo')
    p.add_argument('--as-of',help='Optional for snapshot review; defaults to the trusted current UTC clock')
    p.add_argument('--format',choices=('json','manager'),default='json')
    args = p.parse_args()
    # In the source checkout tools/config/data are siblings of skill/.
    try:
        output=review(INPUT_ROOT,scenario=args.scenario,csv_name=args.csv,as_of=args.as_of)
    except ValueError as exc:
        p.error(str(exc))
    result=output['analysis']
    if args.format=='manager':print(output['manager_report'])
    else:print(json.dumps(result, sort_keys=True, allow_nan=False))
    return 2 if result.get('error') and result['error']!='no_snapshot_configured' else 0


if __name__ == '__main__':
    raise SystemExit(main())
