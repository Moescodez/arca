import sys
from pathlib import Path

import pytest

from src.research.research_index import build, classify, search

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'scripts/research'))


def reg(sid, hyp='', inst='MNQ', tf='5m', eid=None, ts='2026-11-01T00:00:00+00:00'):
    return {'event_type': 'experiment_registration', 'experiment_id': eid or sid, 'strategy_id': sid, 'hypothesis': hyp,
            'instrument': inst, 'timeframe': tf, 'experiment_timestamp': ts}


def test_classify_known_ids():
    assert classify(reg('TF-MNQ-HTF-TREND_PULLBACK-5-2R-v1'))['family'] == 'trend_pullback'
    assert classify(reg('tv-orb15-nq-1m-confirmed-breakout-3r-v1', inst='CME_MINI:NQ1!'))['family'] == 'opening_range_breakout'
    assert classify(reg('TF-PAPER-MNQ-C1-R2-S1'))['kind'] == 'forward_paper'
    assert classify(reg('TF-MNQ-FOMCC-v1-ALL'))['family'] == 'calendar_fomc'
    c = classify(reg('D1_LONGER_HORIZON_V1_DISCOVERY', inst='NQ, GC', tf='1D TradingView'))
    assert c['family'] == 'd1_trend_pullback_calendar' and c['horizon'] == 'daily' and c['markets'] == ['GOLD', 'NQ']


def test_build_one_row_per_registration_with_latest_status_and_cutoff():
    rows = [reg('A-x', eid='1', ts='2026-11-01T00:00:00+00:00'), reg('TF-MNQ-HTF-TREND_PULLBACK-x', eid='2', ts='2026-11-03T00:00:00+00:00'),
            {'event_type': 'experiment_outcome', 'experiment_id': '2', 'status': 'COMPLETED_DEVELOPMENT'},
            {'event_type': 'experiment_disposition', 'experiment_id': '2', 'status': 'REJECTED'}]
    idx = build(rows)
    assert len(idx) == 2 and idx[1]['latest_status'] == 'REJECTED' and idx[1]['closed']
    assert [r['experiment_id'] for r in search(idx, ['pullback'], before='2026-11-02T00:00:00+00:00')] == []
    assert len(search(idx, ['pullback'])) == 1


def test_checker_refuses_missing_and_blocks_order_flow():
    from check_proposal import check
    assert check({'title': 'x'}, [])['verdict'] == 'REFUSED'
    p = {'title': 't', 'as_of': '2026-11-17T00:00:00+00:00', 'mechanism': 'orderflow absorption at the opening range', 'who_pays': 'x', 'falsifier': 'y',
         'markets': ['NQ'], 'horizon': 'intraday', 'entry_type': 'breakout', 'data': {'available_at': 'bar close', 'needs_order_flow': True},
         'sample': {'trades_per_year': 50, 'discovery_years': 2, 'validation_years': 3}, 'benchmarks': ['random-entry twins', 'direction-only']}
    r = check(p, [])
    assert r['verdict'] == 'NEEDS_WORK' and any('order flow' in f for f in r['flags'])


@pytest.mark.skipif(not (ROOT/'data/research/experiment_registry.jsonl').exists(), reason='registry not present')
def test_full_registry_and_h6_retro_precedent():
    import yaml
    from check_proposal import check
    from src.research import experiment_registry as registry
    rows = registry.read_registry()
    idx = build(rows)
    regs = [r for r in rows if r['event_type'] == 'experiment_registration']
    assert len(idx) == len(regs) and all(r['family'] for r in idx)
    p = yaml.safe_load((ROOT/'docs/research/proposals/retro/H6_turn_of_month.yaml').read_text())
    res = check(p, idx)
    assert 'calendar_turn_of_month' in res['prior']['families']
    assert any(e['strategy_id'].startswith('TF-MNQ-FOMCC') for e in res['prior']['related'])   # related (keyword fomc), never direct
    assert not any(e['strategy_id'].startswith('TF-MNQ-FOMCC') for e in res['prior']['direct'])


def test_correction_annotates_and_never_becomes_status():
    rows = [reg('X', eid='e'),
            {'event_type': 'experiment_outcome', 'experiment_id': 'e', 'status': 'CONFIRMATION_COMPLETE', 'result_sha256': 'old'},
            {'event_type': 'experiment_outcome', 'experiment_id': 'e', 'status': 'CONFIRMATION_COMPLETE_CORRECTED', 'result_sha256': 'new'},
            {'event_type': 'experiment_outcome_correction', 'experiment_id': 'e', 'status': 'SUPERSEDED_INVALID_EXPORT',
             'superseded_result_sha256': 'old', 'replacement_result_sha256': 'new', 'reason': 'NaN exits'}]
    row = build(rows)[0]
    assert row['latest_status'] == 'CONFIRMATION_COMPLETE_CORRECTED' and row['original_analysis_superseded']
    assert row['corrections'][0]['superseded_result_sha256'] == 'old' and not row['closed']


def test_multi_trial_families_vocabulary_and_quoted_query():
    c = classify(reg('D1_LONGER_HORIZON_V1_DISCOVERY', hyp='multi-day trend breakouts (H4), pullbacks within a daily trend (H5) and the NQ turn-of-month (H6)', tf='1D'))
    assert {'trend_following_breakout', 'trend_pullback', 'calendar_turn_of_month'} <= set(c['families'])
    assert 'calendar_fomc' in classify(reg('p', hyp='hold NQ long for the week after each FOMC meeting'))['families']
    assert 'trend_pullback' in classify(reg('p', hyp='a daily NQ dip-buying rule'))['families']
    idx = build([reg('MNQ_ORB_OWNER_B_RVOL_V1')])
    assert len(search(idx, ['orb rvol'])) == 1


def test_retrieve_ranks_by_family_market_and_words():
    from src.research.research_index import retrieve
    idx = build([reg('WEDGE_VALIDATION_V1_NQ', hyp='NQ rising wedge + RVOL short', inst='NQ'), reg('tv-orb15-es-x', hyp='opening range', inst='ES')])
    top = retrieve('Proposal: trade falling wedges on ES with volume confirmation', idx)
    assert top[0]['strategy_id'] == 'WEDGE_VALIDATION_V1_NQ'


def _prop(**kw):
    p = {'title': 't', 'as_of': '2026-12-01T00:00:00+00:00', 'mechanism': 'falling wedge breakout', 'who_pays': 'late sellers', 'falsifier': 'y',
         'markets': ['ES'], 'horizon': 'intraday', 'entry_type': 'wedge breakout', 'data': {'available_at': 'bar close'},
         'sample': {'trades_per_year': 50, 'discovery_years': 2, 'validation_years': 3}, 'benchmarks': ['random-entry twins', 'direction-only']}
    p.update(kw)
    return p


def test_checker_cross_market_precedent_requires_what_differs_and_placeholders_refused():
    from check_proposal import check
    rows = [reg('WEDGE_VALIDATION_V1_NQ', hyp='NQ rising wedge', inst='NQ', eid='w', ts='2026-11-17T09:00:00+00:00'),
            {'event_type': 'experiment_disposition', 'experiment_id': 'w', 'status': 'CLOSED_NOT_VALIDATED'}]
    idx = build(rows)
    r = check(_prop(), idx)
    assert r['verdict'] == 'NEEDS_WORK' and any('materially differs' in f for f in r['flags'])
    assert r['prior']['closed_other_markets'] == 1
    r2 = check(_prop(what_differs='ES 15m with a volume filter; prior was NQ 5m'), idx)
    assert r2['verdict'] == 'READY_FOR_SPEC' and any('materially differs' in n for n in r2['notes'])
    assert check(_prop(who_pays='unstated'), idx)['verdict'] == 'REFUSED'


def test_assess_tiers_direct_related_weak_none_and_superseded():
    from src.research.research_index import assess
    rows = [reg('TF-MNQ-HTF-TREND_PULLBACK-5-2R-v1', hyp='trend pullback', inst='MNQ', tf='5m entry, 15m structure, 1h trend', eid='a'),
            reg('TF-GOLD-MGC-TREND_PULLBACK-5-2R-v1', hyp='trend pullback', inst='MGC', tf='5m entry', eid='b'),
            reg('TF-MNQ-HTF-TREND_PULLBACK-15-2R-v1', hyp='trend pullback', inst='MNQ', tf='15m entry, 1h trend', eid='c'),
            reg('OLD-MNQ-PULLBACK', hyp='trend pullback', inst='MNQ', tf='5m', eid='d'),
            {'event_type': 'experiment_disposition', 'experiment_id': 'd', 'status': 'SUPERSEDED_SIGNAL_DEFECT'}]
    idx = build(rows)
    ev = assess('MNQ 5-minute trend pullback', idx)
    assert [r['strategy_id'] for r in ev['DIRECT']] == ['TF-MNQ-HTF-TREND_PULLBACK-5-2R-v1']
    assert {r['strategy_id'] for r in ev['RELATED']} == {'TF-GOLD-MGC-TREND_PULLBACK-5-2R-v1', 'TF-MNQ-HTF-TREND_PULLBACK-15-2R-v1'}
    assert [r['strategy_id'] for r in ev['SUPERSEDED']] == ['OLD-MNQ-PULLBACK'] and ev['verdict'] == 'PRECEDENT_REGISTERED_NO_RESULT'  # no outcomes in this fixture
    none = assess('fade the weekly crude oil inventory spike', idx)
    assert none['verdict'] == 'NO_VERIFIED_MATCHING_PRECEDENT' and not none['DIRECT']
    rel = assess('gold 5-minute trend pullback on ES', idx, markets={'ES'})
    assert not rel['DIRECT'] and rel['verdict'].startswith('RELATED_ONLY')


def _out(eid, sha, sid):
    return {'event_type': 'experiment_outcome', 'experiment_id': eid, 'strategy_id': sid, 'result_sha256': sha, 'status': 'DONE'}


def test_v3_validity_every_correction_mechanism():
    from src.research.research_index import evidence_validity
    rows = [reg('A', eid='a'), _out('a', 'h1', 'A'),
            {'event_type': 'experiment_defect_notice', 'experiment_id': 'a', 'strategy_id': 'A', 'result_sha256': 'file-hash-not-outcome', 'status': 'X_INVALID'},
            reg('B', eid='b'), _out('b', 'h2', 'B'), {'event_type': 'experiment_outcome_correction', 'experiment_id': 'b', 'superseded_result_sha256': 'h2',
                                                      'replacement_result_sha256': 'h3', 'status': 'SUPERSEDED_INVALID'}, _out('b', 'h3', 'B'),
            reg('C', eid='c'), _out('c', 'h4', 'C'), {'event_type': 'experiment_disposition', 'experiment_id': 'c', 'status': 'SUPERSEDED_SIGNAL_DEFECT'},
            reg('D', eid='d'), _out('d', 'h5', 'D'), {'event_type': 'integrity_limitation', 'strategy_id': 'D', 'name': 'LIM-1', 'effect': 'cite with label'},
            reg('E', eid='e'), {'event_type': 'research_decision', 'name': 'E-WITHDRAWN-1', 'payload': {}},
            reg('F', eid='f'), _out('f', 'h6', 'F')]
    v = evidence_validity(rows)
    assert v['a']['validity'] == 'INVALIDATED'          # stable experiment_id link when the notice's hash names no outcome
    assert v['b']['validity'] == 'CORRECTED' and v['b']['current_result'] == 'h3'
    assert v['c']['validity'] == 'SUPERSEDED'
    assert v['d']['validity'] == 'REQUIRES_REVIEW'
    assert v['e']['validity'] == 'WITHDRAWN'
    assert v['f']['validity'] == 'CURRENT'


def test_v3_decisions_respect_chain_order_and_replacements():
    from src.research.research_index import evidence_validity
    rows = [reg('X-v1-T1', eid='x1'), _out('x1', 'a', 'X-v1-T1'),
            reg('S1', eid='s_old'),
            reg('X-v2-T1', eid='y1'),
            {'event_type': 'research_decision', 'name': 'X-v1-TECHNICAL-FAILURE-1', 'payload': {}},          # family link
            {'event_type': 'research_decision', 'name': 'OLD-SUPERSEDED-1', 'payload': {'superseded': ['S1'], 'by': 'X-v2-T1'}},
            reg('S1', eid='s_new'),                                                                           # re-registered after the decision
            reg('Z', eid='z'), {'event_type': 'research_decision', 'name': 'Z-TECHNICAL-FAILURE-1', 'payload': {}}, _out('z', 'ok', 'Z')]
    v = evidence_validity(rows)
    assert v['x1']['validity'] == 'REQUIRES_REVIEW'     # family-level link: not a guessed exact state
    assert v['s_old']['validity'] == 'SUPERSEDED' and v['s_new']['validity'] == 'NO_RESULT'
    assert v['y1']['validity'] == 'NO_RESULT'           # named only as the replacement
    assert v['z']['validity'] == 'CURRENT'              # result recorded after the failure notice (a valid rerun)


def test_v3_conditions_not_invented():
    from src.research.research_index import probe
    p = probe("Does the morning move on Nasdaq continue on days with a large expected range for the day's trading?")
    assert p['horizon'] == 'intraday'
    q = probe('Does a sweep of a level followed by a reclaim work?')
    assert q['horizon'] == 'unknown' and q['provenance']['markets'] == 'unknown' and q['provenance']['timeframe'] == 'unknown'
    assert probe('hold for 5 days after a 20-day breakout on gold')['horizon'] == 'daily'
    assert probe('first 30 minutes range on ES')['timeframes'] == set()


def test_v3_invalidated_and_unknown_market_never_direct():
    from src.research.research_index import assess
    rows = [reg('MNQ-SWEEP', hyp='sweep and reclaim of the prior session low', eid='a'), _out('a', 'h', 'MNQ-SWEEP'),
            {'event_type': 'experiment_defect_notice', 'experiment_id': 'a', 'result_sha256': 'x', 'status': 'INVALID'},
            reg('MNQ-SWEEP-2', hyp='sweep and reclaim of the prior session low', eid='b'), _out('b', 'h2', 'MNQ-SWEEP-2')]
    idx = build(rows)
    ev = assess('MNQ intraday sweep and reclaim of the prior session low', idx)
    assert [r['strategy_id'] for r in ev['DIRECT']] == ['MNQ-SWEEP-2'] and [r['strategy_id'] for r in ev['INVALIDATED']] == ['MNQ-SWEEP']
    nomkt = assess('intraday sweep and reclaim of the prior session low', idx)
    assert not nomkt['DIRECT'] and 'market' in nomkt['RELATED'][0]['why']


def test_v3_results_recorded_as_decisions_and_range_length():
    from src.research.research_index import assess, evidence_validity
    rows = [reg('GOLD-FADE-v1', hyp='fade after the LBMA auction', inst='MGC', eid='g'),
            {'event_type': 'research_decision', 'name': 'GOLD-FADE-v1-RESULT-1', 'payload': {'verdict': 'NO_SUPPORTED_EDGE', 'file_sha256': 'f'}},
            reg('FAM-v2-D-MNQ', eid='m'), {'event_type': 'research_decision', 'name': 'FAM-v2-STAGE-D-GATE-1', 'payload': {}},
            reg('tv-orb15-es-1m-breakout-v1', hyp='opening range breakout', inst='ES', eid='o'), _out('o', 'x', 'tv-orb15-es-1m-breakout-v1'),
            reg('ES-OR-RETEST', hyp='opening range retest', inst='ES', eid='q'), _out('q', 'y', 'ES-OR-RETEST')]
    v = evidence_validity(rows)
    assert v['g']['validity'] == 'CURRENT' and v['m']['validity'] == 'CURRENT'
    row = [r for r in build(rows) if r['experiment_id'] == 'g'][0]
    assert row['latest_status'] == 'NO_SUPPORTED_EDGE' and row['closed']
    ev = assess('breakout of the first hour range on ES', build(rows))
    assert not ev['DIRECT'] and len(ev['RELATED']) == 2
    ev15 = assess('breakout of the first 15 minutes range on ES', build(rows))
    assert [r['strategy_id'] for r in ev15['DIRECT']] == ['tv-orb15-es-1m-breakout-v1']
