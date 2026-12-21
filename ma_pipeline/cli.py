"""python -m ma_pipeline <command>. Commands marked 'not built yet' are filled in by later milestones."""
from __future__ import annotations

import argparse
import json
import sys

from . import core, db as dbm, fields as F

NOT_BUILT = ('discover', 'dedup', 'eligibility', 'crawl', 'extract', 'gaps', 'validate', 'writeback', 'qa')


def cmd_init_db(args) -> int:
    db = dbm.connect(args.db)
    n = {t: db.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0] for t in dbm.TABLES}
    print(f'database ready: {args.db or core.DB_PATH}')
    print(json.dumps(n))
    return 0


def cmd_fields(args) -> int:
    fs = F.build_fields_json() if args.rebuild else F.load()
    from collections import Counter
    print(f'{len(fs)} fields; by stage: {dict(Counter(f["stage"] for f in fs))}')
    print(f'writable (allow-list): {len(F.writable_fields())}')
    if args.list:
        for f in fs:
            print(f"{f['column']:>3} {f['name']:<32} {f['stage']:<16} {f['type']}")
    return 0


def cmd_cost(args) -> int:
    db = dbm.connect(args.db)
    rows = core.usage_summary(db)
    total = core.total_spend(db)
    for r in rows:
        print(f"{r['step']:<24} {r['model']:<16} calls={r['calls']:<5} in={r['input_tokens']:<9} "
              f"out={r['output_tokens']:<8} searches={r['tool_calls']:<4} ${r['cost_usd']:.4f}")
    print(f'TOTAL ${total:.4f} of budget ${core.BUDGET_USD:.2f} (MA_BUDGET_USD)')
    return 0


def cmd_sample(args) -> int:
    db = dbm.connect(args.db)
    if args.action == 'list':
        for r in core.rows(db, 'SELECT sample, COUNT(*) n, SUM(answer_key) answer_key FROM samples GROUP BY sample'):
            print(r)
        return 0
    print('sample: only "list" is built; tagging comes with the pilot (M4)')
    return 0


def not_built(name):
    def run(args) -> int:
        print(f'{name}: not built yet')
        return 0
    return run


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog='ma_pipeline', description='Metering-provider M&A longlist pipeline')
    p.add_argument('--db', help='SQLite path (default data/ma.sqlite or env MA_DB)')
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('init-db', help='create data/ma.sqlite (idempotent)').set_defaults(fn=cmd_init_db)
    s = sub.add_parser('fields', help='show fields.json; --rebuild re-parses the workbook Data Dictionary')
    s.add_argument('--rebuild', action='store_true')
    s.add_argument('--list', action='store_true')
    s.set_defaults(fn=cmd_fields)
    sub.add_parser('cost', help='usage and cost summary').set_defaults(fn=cmd_cost)
    s = sub.add_parser('sample', help='pilot cohorts')
    s.add_argument('action', nargs='?', default='list', choices=['list'])
    s.set_defaults(fn=cmd_sample)
    for name in NOT_BUILT:
        sub.add_parser(name, help='not built yet').set_defaults(fn=not_built(name))
    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except core.BudgetExceeded as e:
        print(f'STOP: {e}', file=sys.stderr)
        return 2
