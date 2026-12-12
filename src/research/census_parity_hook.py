"""Workflow parity hook for preset TV-MNQ-PATTERN-CENSUS-PARITY-v1. It adapts scripts/tradingview/pattern_census_parity.py
to the interface `tradingview_workflow.Session.parity` expects.

Engineering verification only, not a trial. The verdict is never PARITY_PASS by itself:
- **INTEGRITY_FAIL:** a sequence gap, a duplicate, or a truncated record.
- **CENSUS_COMPARED:** integrity is clean. Every remaining difference still has to be explained under the fixed
  acceptance rule in docs/research/TRADINGVIEW_CENSUS_VERIFICATION_RUN_v1.md §4.
"""
from __future__ import annotations

import csv
import importlib.util
import json
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location('pattern_census_parity', ROOT/'scripts/tradingview/pattern_census_parity.py')
pcp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pcp)


def signals_from_export(rows: list[dict]) -> list[dict]:
    return rows


def compare(rows: list[dict]) -> dict:
    with tempfile.TemporaryDirectory() as d:
        path = Path(d)/'export.csv'
        with path.open('w', newline='') as fh:
            w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else ['Trade number', 'Type', 'Signal'])
            w.writeheader()
            w.writerows(rows)
        rep = pcp.compare(path)
        audit = pcp.bar_audit(path)
    integ = rep['integrity']
    clean = not integ['missing_seq'] and integ['duplicate_seq'] == 0 and integ['unterminated'] == 0
    fields = rep['fields']['by_field']
    off = {k: v['compared'] - v['within'] + v['one_na'] for k, v in fields.items() if v['compared'] - v['within'] + v['one_na']}
    unmatched = rep['arca_records'] - rep['matched'] + rep['tv_records'] - rep['matched']
    out = {'verdict': 'CENSUS_COMPARED' if clean else 'INTEGRITY_FAIL', 'reference_signals': rep['arca_records'],
           'tradingview_signals': rep['tv_records'], 'matched_sessions': None, 'exact': rep['matched'],
           'missing': [list(k) for k in rep['arca_only_sample']], 'extra': [list(k) for k in rep['tv_only_sample']],
           'causal_problems': [], 'agreement': round(rep['matched'] / max(1, rep['arca_records']), 4),
           'integrity': integ, 'unmatched_records': unmatched, 'fields_out_of_tolerance': off, 'by_pattern': rep['by_pattern'],
           'bar_audit': audit, 'acceptance': 'every unmatched record and out-of-tolerance field must be explained (run doc section 4)'}
    (pcp.OUT/'workflow_summary.json').write_text(json.dumps(out, indent=1, default=str))
    return out
