#!/usr/bin/env python3
"""Build the research index (M3) from the experiment registry. Read-only on the registry.

    .venv/bin/python scripts/research/build_research_index.py                 # write reports/research/research_index_v1/
    .venv/bin/python scripts/research/build_research_index.py --query intraday nq pullback
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402
from src.research.research_index import build, build_with_findings, family_summary, retrieve, search  # noqa: E402

OUT = ROOT/'reports/research/research_index_v1'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--query', nargs='*')
    ap.add_argument('--ask', help='plain-language question: ranked registrations and findings')
    ap.add_argument('--draft-findings')
    a = ap.parse_args()
    rows = registry.read_registry()
    draft = None
    if a.draft_findings:
        import yaml
        draft = yaml.safe_load(Path(a.draft_findings).read_text())['findings']
    if a.ask:
        from src.research.research_index import assess
        ev = assess(a.ask, build_with_findings(rows, draft=draft))
        print(f"VERDICT: {ev['verdict']}" + ('   (MIXED EVIDENCE: supportive and negative records both match)' if ev['mixed_evidence'] else ''))
        unk = [k for k, v in ev['probe']['provenance'].items() if v == 'unknown']
        if unk:
            print(f"NOT STATED (not assumed): {', '.join(unk)}")
        labels = {'DIRECT': 'DIRECT precedent', 'RELATED': 'RELATED, not equivalent', 'INVALIDATED': 'INVALIDATED / SUPERSEDED (not current evidence)',
                  'REQUIRES_REVIEW': 'REQUIRES REVIEW (validity not established)', 'WEAK': 'WEAK keyword match, not evidence'}
        for t in ('DIRECT', 'RELATED', 'INVALIDATED', 'REQUIRES_REVIEW', 'WEAK'):
            if ev[t]:
                print(f"-- {labels[t]}")
                for h in ev[t]:
                    tag = ' [DRAFT finding, unapproved]' if h.get('provisional_draft') else ''
                    print(f"   {h['strategy_id']:<44} {h.get('latest_status') or '':<30} {h['why'][:80]}{tag}")
        return 0
    index = build(rows)
    if a.query:
        for h in search(index, a.query):
            print(f"{h['strategy_id']:<60} {h['family'] or '?':<28} {','.join(h['markets']):<12} {h['horizon']:<8} {h['kind']:<12} {h['latest_status'] or ''}")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    reg_path = Path(registry.PATH)
    summ = family_summary(index)
    rep = {'kind': 'READ_ONLY_RESEARCH_INDEX', 'registry_sha256': hashlib.sha256(reg_path.read_bytes()).hexdigest(),
           'module_sha256': hashlib.sha256((ROOT/'src/research/research_index.py').read_bytes()).hexdigest(),
           'registrations': len(index), 'unclassified': [r['strategy_id'] for r in index if r['family'] is None],
           'families': summ, 'rows': index, 'generated_at': datetime.now(timezone.utc).isoformat()}
    (OUT/'research_index.json').write_text(json.dumps(rep, indent=1, default=str))
    lines = ['# Research index (read-only, M3)', '', f"{len(index)} registrations; {len(rep['unclassified'])} unclassified (listed at the end for owner review).", '',
             '| Family | Registrations | Trials | Closed | Markets | Horizons |', '|---|---|---|---|---|---|']
    for k, v in summ.items():
        lines.append(f"| {k} | {v['registrations']} | {v['trials']} | {v['closed']} | {', '.join(v['markets'])} | {', '.join(v['horizons'])} |")
    lines += ['', '## Unclassified', ''] + [f'- {s}' for s in rep['unclassified']]
    (OUT/'RESEARCH_INDEX.md').write_text('\n'.join(lines) + '\n')
    print('\n'.join(lines[:40]))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
