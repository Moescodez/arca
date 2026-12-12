#!/usr/bin/env python3
"""Run memory for native TradingView runs.

    .venv/bin/python scripts/tradingview_run_memory.py                 # classify all runs; show lessons and proposals
    .venv/bin/python scripts/tradingview_run_memory.py JOB_ID          # explain one run
    .venv/bin/python scripts/tradingview_run_memory.py approve "WANTED" "CANDIDATE"   # owner approves one alias
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.research import tradingview_run_memory as m  # noqa: E402


def main(argv):
    if argv[:1] == ['approve'] and len(argv) == 3:
        m.approve(argv[1], argv[2])
        print(f'Approved: when {argv[1]!r} is missing, the workflow may use {argv[2]!r}.')
        return 0
    ledger = m.build()
    if argv:
        row = next((r for r in ledger['jobs'] if r['job'] == argv[0]), None)
        if not row:
            print('No such job with an outcome'); return 1
        print(json.dumps(row, indent=1, ensure_ascii=False))
        for s in row['signatures']:
            sig = ledger['signatures'][s]
            print(f"KNOWN {s}: {sig['what']}. Fix: {sig['fix']} ({sig['shipped_in']}); seen {sig['count']}x")
        if row['new_failure']:
            print('NEW failure: no known signature. Ask Claude to diagnose it from the evidence folder.')
        for p in [p for p in ledger['alias_proposals'] if p['job'] == argv[0]]:
            print(f"PROPOSAL: {p['wanted']!r} -> {p['candidate']!r} ({p['role']}, similarity {p['similarity']}). "
                  f"Approve: .venv/bin/python scripts/tradingview_run_memory.py approve {json.dumps(p['wanted'])} {json.dumps(p['candidate'])}")
        return 0
    runs = [r for r in ledger['jobs']]
    print(f"{len(runs)} runs; passed {sum(r['passed'] for r in runs)}; legacy (retired operators) {sum(r['legacy'] for r in runs)}; "
          f"new failures {len(ledger['new_failures'])}")
    for r in runs:
        tag = 'PASS' if r['passed'] else ('NEW ' if r['new_failure'] else 'legacy' if r['legacy'] and not r['signatures'] else 'known')
        print(f"  {tag:5} {r['job'][:16]:16} {r['kind']:14} {','.join(r['signatures']) or r['error'][:70]}")
    print('Lessons (signature: seen, fix):')
    for k, v in ledger['signatures'].items():
        if v['count']:
            print(f"  {k}: {v['count']}x; {v['fix']} [{v['shipped_in']}]")
    for p in ledger['alias_proposals']:
        print(f"PROPOSAL {p['job'][:8]}: {p['wanted']!r} -> {p['candidate']!r} ({p['similarity']})")
    return 0


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
