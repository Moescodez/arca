#!/usr/bin/env python3
"""Validate or record contextual research findings (memory fix 3).

    .venv/bin/python scripts/research/record_findings.py --validate docs/research/findings/DRAFT_FINDINGS_v1.yaml
    .venv/bin/python scripts/research/record_findings.py --write FILE --approved-by "owner, <date>, <message>"   # after owner review
    .venv/bin/python scripts/research/record_findings.py --list

--write appends one `research_finding` event per finding to the existing registry through `append_event` (idempotent by
event id; nothing is edited). It refuses unless every finding validates and --approved-by is given.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import experiment_registry as registry  # noqa: E402
from src.research import research_findings as rf  # noqa: E402


def load(path):
    return yaml.safe_load(Path(path).read_text())['findings']


def main():
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument('--validate')
    g.add_argument('--write')
    g.add_argument('--list', action='store_true')
    ap.add_argument('--approved-by')
    a = ap.parse_args()
    if a.list:
        for fid, f in sorted(rf.current(registry.read_registry()).items()):
            print(f"{fid:<6} {f['status']:<12} {f['evidence_class']:<18} {f['title']}")
        return 0
    findings = load(a.validate or a.write)
    bad = {f.get('finding_id'): rf.validate(f) for f in findings}
    bad = {k: v for k, v in bad.items() if v}
    ids = [f['finding_id'] for f in findings]
    if len(ids) != len(set(ids)):
        bad['_duplicates'] = ['duplicate finding_id']
    print(json.dumps({'findings': len(findings), 'problems': bad}, indent=1))
    if bad:
        return 1
    if a.validate:
        return 0
    if not a.approved_by:
        raise SystemExit('--approved-by is required to write findings')
    written = sum(registry.append_event(rf.to_event(f, approved_by=a.approved_by)) for f in findings)
    print(f'Appended {written} research_finding event(s); {len(findings) - written} already present.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
