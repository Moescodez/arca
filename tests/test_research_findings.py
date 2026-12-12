from pathlib import Path

import yaml

from src.research import research_findings as rf
from src.research.research_index import build_with_findings, retrieve

ROOT = Path(__file__).resolve().parents[1]
DRAFT = ROOT/'docs/research/findings/DRAFT_FINDINGS_v1.yaml'


def base(**kw):
    f = yaml.safe_load(DRAFT.read_text())['findings'][0]
    f.update(kw)
    return f


def test_draft_findings_validate():
    fs = yaml.safe_load(DRAFT.read_text())['findings']
    assert len(fs) >= 15 and all(rf.validate(f) == [] for f in fs)


def test_validation_rules():
    assert any('Hypothesis' in p for p in rf.validate(base(alternative_explanations=['it is chance'])))
    assert any('validation_experiment' in p for p in rf.validate(base(evidence_class='validated_finding')))
    assert any('forbidden' in p for p in rf.validate(base(observation='this setup always works')))
    assert any('relates_to_event' in p for p in rf.validate(base(status='SUPERSEDED')))


def test_event_is_append_only_history_and_never_a_rule():
    e1 = rf.to_event(base(), approved_by='test')
    assert e1['event_type'] == 'research_finding' and e1['finding']['not_a_trading_rule'] is True and e1['strategy_id'] == 'FINDING-F01'
    e2 = rf.to_event(base(status='QUALIFIED', relates_to_event=e1['event_id'], observation='qualified text'), approved_by='test')
    cur = rf.current([e1, e2])['F01']
    assert cur['status'] == 'QUALIFIED' and cur['history'] == [e1['event_id'], e2['event_id']]


def test_draft_findings_are_retrievable_and_marked_provisional():
    draft = yaml.safe_load(DRAFT.read_text())['findings']
    idx = build_with_findings([], draft=draft)
    top = retrieve('a daily strategy exits at the TradingView daily close but live fills differ', idx)
    assert top[0]['strategy_id'] == 'FINDING-F07' and top[0]['provisional_draft']
