"""Contextual research findings (memory fix 3, owner approved 2026-11-17).

A finding is a separate, append-only record type in the existing experiment registry (`event_type: research_finding`),
written only through `experiment_registry.append_event` (the pinned module is not edited). It records what was
observed, in what context, on what evidence, with what uncertainty, alternative explanations, exceptions and
applicability. A later finding event can QUALIFY, CONTRADICT or SUPERSEDE an earlier one by naming its event id; nothing
is ever edited or deleted. Findings are research memory only: `not_a_trading_rule` is always True and no code may treat a
finding as an instruction to trade.

Evidence classes (the owner's distinction):
- observation: a measured fact about saved results or data, within its stated scope;
- correlation: an association measured between variables, not a cause;
- causal_hypothesis: an explanation not yet tested as such (alternative explanations must be listed);
- validated_finding: the result of a preregistered validation on independent data (positive or negative), scope-limited.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVENT_TYPE = 'research_finding'
CLASSES = ('observation', 'correlation', 'causal_hypothesis', 'validated_finding')
STATUSES = ('ACTIVE', 'QUALIFIED', 'CONTRADICTED', 'SUPERSEDED')
REQUIRED = ('finding_id', 'title', 'evidence_class', 'direction', 'observation', 'context', 'supporting_evidence', 'uncertainty',
            'alternative_explanations', 'exceptions', 'applies_when', 'do_not_generalise_to', 'markets', 'families', 'source_experiments', 'sources')
CONTEXT_KEYS = ('market', 'timeframe', 'period', 'conditions', 'data_and_execution')
FORBIDDEN_WORDS = ('always works', 'never works', 'guaranteed', 'trade this', 'go live')


def validate(f):
    """Return a list of problems (empty when the finding is acceptable)."""
    p = [f'missing {k}' for k in REQUIRED if f.get(k) in (None, '', [], {})]
    if f.get('evidence_class') not in CLASSES:
        p.append(f"evidence_class must be one of {CLASSES}")
    if f.get('direction') not in ('positive', 'negative', 'no_edge', 'mixed', 'engineering'):
        p.append('direction must be positive, negative, no_edge, mixed or engineering')
    ctx = f.get('context') or {}
    p += [f'context.{k} missing' for k in CONTEXT_KEYS if not ctx.get(k)]
    for a in f.get('alternative_explanations') or []:
        if not str(a).lower().startswith('hypothesis:'):
            p.append('every alternative explanation must be labelled "Hypothesis: ..."')
            break
    if f.get('evidence_class') == 'validated_finding' and not f.get('validation_experiment'):
        p.append('validated_finding needs validation_experiment (the preregistered validation strategy_id)')
    text = json.dumps(f).lower()
    p += [f'forbidden wording: {w!r}' for w in FORBIDDEN_WORDS if w in text]
    for s in f.get('sources') or []:
        if not (ROOT/str(s).split('#')[0]).exists():
            p.append(f'source not found: {s}')
    if f.get('status', 'ACTIVE') not in STATUSES:
        p.append(f'status must be one of {STATUSES}')
    if f.get('status', 'ACTIVE') != 'ACTIVE' and not f.get('relates_to_event'):
        p.append('QUALIFIED/CONTRADICTED/SUPERSEDED must name relates_to_event (the earlier finding event id)')
    return p


def to_event(f, *, approved_by):
    """Build the registry event. Source files are hashed now, so later edits to a document are detectable."""
    problems = validate(f)
    if problems:
        raise ValueError(f"{f.get('finding_id')}: {problems}")
    hashes = {s: hashlib.sha256((ROOT/str(s).split('#')[0]).read_bytes()).hexdigest() for s in f['sources']}
    body = {k: f[k] for k in f}
    body.update(status=f.get('status', 'ACTIVE'), not_a_trading_rule=True, source_sha256=hashes, approved_by=approved_by)
    content = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
    return {'event_type': EVENT_TYPE, 'event_id': hashlib.sha256(f"finding|{f['finding_id']}|{content}".encode()).hexdigest(),
            'strategy_id': f"FINDING-{f['finding_id']}", 'finding': body, 'broker_execution_enabled': False,
            'recorded_at': datetime.now(timezone.utc).isoformat()}


def current(rows):
    """Latest finding per finding_id, with its full history (event ids in order). A finding whose latest event is
    SUPERSEDED is kept with that status; nothing is dropped."""
    hist = {}
    for r in rows:
        if r.get('event_type') == EVENT_TYPE:
            hist.setdefault(r['finding']['finding_id'], []).append(r)
    return {fid: {**evs[-1]['finding'], 'event_id': evs[-1]['event_id'], 'recorded_at': evs[-1]['recorded_at'],
                  'history': [e['event_id'] for e in evs]} for fid, evs in hist.items()}


def index_rows(findings):
    """Rows in the research index's shape, so search/retrieve/check_proposal can surface findings."""
    out = []
    for f in findings.values() if isinstance(findings, dict) else findings:
        ctx = f.get('context') or {}
        out.append({'experiment_id': f"finding:{f['finding_id']}", 'strategy_id': f"FINDING-{f['finding_id']}", 'kind': 'finding',
                    'family': (f.get('families') or [None])[0], 'families': f.get('families') or [], 'markets': f.get('markets') or [],
                    'horizon': ctx.get('horizon', 'any'), 'registered_at': f.get('recorded_at'), 'latest_status': f.get('status', 'ACTIVE'),
                    'closed': f.get('status') in ('SUPERSEDED', 'CONTRADICTED'), 'evidence_class': f.get('evidence_class'),
                    'title': f.get('title'), 'observation': f.get('observation'),
                    'context': ' '.join(str(v) for v in ctx.values()), 'applies_when': ' '.join(f.get('applies_when') or []),
                    'hypothesis': f"{f.get('title', '')} {' '.join(f.get('keywords') or [])}", 'source': ', '.join(f.get('sources') or []),
                    'sources': f.get('sources') or [], 'source_experiments': f.get('source_experiments') or []})
    return out
