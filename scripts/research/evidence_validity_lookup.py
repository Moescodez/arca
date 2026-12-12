#!/usr/bin/env python3
"""Read-only evidence-validity lookup (memory v3, the part that passed its gate). Answers "is this result still valid?".

    .venv/bin/python scripts/research/evidence_validity_lookup.py STRATEGY_ID_OR_PREFIX [...]
    .venv/bin/python scripts/research/evidence_validity_lookup.py --summary

Prints, per registration: validity (CURRENT, CORRECTED, INVALIDATED, SUPERSEDED, WITHDRAWN, NO_RESULT, REQUIRES_REVIEW), the reason,
the current result hash and the full result history. It does not match precedents and is not connected to any decision path.
"""
from __future__ import annotations

import argparse
import collections
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402
from src.research.research_index import build  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('ids', nargs='*')
    ap.add_argument('--summary', action='store_true')
    a = ap.parse_args()
    idx = build(registry.read_registry())
    if a.summary or not a.ids:
        print(dict(collections.Counter(r['validity'] for r in idx)))
        for r in idx:
            if r['validity'] in ('INVALIDATED', 'SUPERSEDED', 'REQUIRES_REVIEW', 'WITHDRAWN'):
                print(f"{r['validity']:<16} {r['strategy_id']:<60} {str(r['validity_reason'])[:90]}")
        return 0
    for q in a.ids:
        rows = [r for r in idx if r['strategy_id'] == q] or [r for r in idx if str(r['strategy_id']).startswith(q)]
        if not rows:
            print(f"{q}: not registered")
        for r in rows:
            print(f"{r['strategy_id']}  [{r['experiment_id'][:12]}]  {r['validity']}  status={r['latest_status']}")
            if r['validity_reason']:
                print(f"   reason: {r['validity_reason']}")
            if r['current_result']:
                print(f"   current result: {r['current_result']}")
            for o in r['results']:
                print(f"   result {str(o['result_sha256'])[:16]} {o['validity']:<15} {o.get('status') or ''} {('by ' + str(o['by'])[:70]) if o.get('by') else ''}")
            for h in r['evidence_history']:
                print(f"   history: {h[:120]}")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
