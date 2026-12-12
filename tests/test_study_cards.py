from src.research.study_cards import compare


def f(x):
    return {'value': x, 'source': 't', 'needs_human_review': False}


CARDS = [
    {'card_id': f('C1'), 'mechanism': f('sweep_reclaim'), 'markets': f(['NQ']), 'holding_period': f('same_session'), 'entry_timeframe': f(5),
     'arms': [{'arm_id': f('primary'), 'strategy_ids': f(['S']), 'study_role': f('strategy'), 'result_validity': f('CURRENT')},
              {'arm_id': f('control'), 'strategy_ids': f(['R']), 'study_role': f('control'), 'result_validity': f('CURRENT')},
              {'arm_id': f('old'), 'strategy_ids': f(['O']), 'study_role': f('strategy'), 'result_validity': f('INVALIDATED')},
              {'arm_id': f('fwd'), 'strategy_ids': f(['P']), 'study_role': f('registration_no_outcome'), 'result_validity': f('NO_RESULT')}]},
    {'card_id': f('ORB'), 'mechanism': f('orb'), 'markets': f(['ES']), 'holding_period': f('same_session'), 'entry_timeframe': f('UNKNOWN'),
     'mechanism_detail': f({'range_minutes': 15}),
     'arms': [{'arm_id': f('a'), 'strategy_ids': f(['E']), 'study_role': f('strategy'), 'result_validity': f('REQUIRES_REVIEW')},
              {'arm_id': f('b'), 'strategy_ids': f(['E2']), 'study_role': f('strategy'), 'result_validity': f('CURRENT')}]},
]


def ids(r, t):
    return [a['arm_id'] for a in r[t]]


def test_direct_only_when_all_known_and_strategy_role():
    r = compare({'mechanism': 'sweep_reclaim', 'markets': ['MNQ'], 'holding_period': 'same_session', 'entry_timeframe': '5m'}, CARDS)
    assert ids(r, 'DIRECT') == ['primary'] and ids(r, 'RELATED') == ['control'] and ids(r, 'INVALIDATED') == ['old']
    assert ids(r, 'NO_RESULT') == ['fwd'] and r['verdict'] == 'PRECEDENT_FOUND'


def test_holding_difference_and_unknowns_never_direct():
    held = compare({'mechanism': 'sweep_reclaim', 'markets': ['NQ'], 'holding_period': 'overnight_next_session', 'entry_timeframe': 5}, CARDS)
    assert not held['DIRECT'] and 'primary' in ids(held, 'RELATED')
    unk = compare({'mechanism': 'sweep_reclaim', 'markets': 'UNKNOWN', 'holding_period': 'UNKNOWN', 'entry_timeframe': 'UNKNOWN'}, CARDS)
    assert not unk['DIRECT'] and ids(unk, 'CONDITIONAL') == ['primary'] and unk['verdict'].startswith('CONDITIONAL')


def test_study_unknown_detail_conflict_validity_and_no_mechanism():
    r = compare({'mechanism': 'orb', 'markets': ['ES'], 'holding_period': 'same_session', 'entry_timeframe': 1}, CARDS)
    assert ids(r, 'REQUIRES_REVIEW') == ['a'] and ids(r, 'CONDITIONAL') == ['b']      # study does not state its timeframe
    d = compare({'mechanism': 'orb', 'markets': ['ES'], 'holding_period': 'same_session', 'entry_timeframe': 1, 'mechanism_detail': {'range_minutes': 60}}, CARDS)
    assert ids(d, 'RELATED') == ['b']
    assert compare({'mechanism': 'other_unlisted'}, CARDS)['verdict'] == 'NO_VERIFIED_MATCHING_PRECEDENT'
    assert compare({'mechanism': 'ichimoku'}, CARDS)['verdict'] == 'NO_VERIFIED_MATCHING_PRECEDENT'


def test_mixed_mechanism_card_matches_per_arm():
    card = {'card_id': f('MIX'), 'mechanism': f(['a', 'b']), 'markets': f(['GOLD']), 'holding_period': f('same_session'), 'entry_timeframe': f(1),
            'arms': [{'arm_id': f('x'), 'arm_mechanism': f('a'), 'study_role': f('strategy'), 'result_validity': f('CURRENT')},
                     {'arm_id': f('y'), 'arm_mechanism': f('b'), 'study_role': f('strategy'), 'result_validity': f('CURRENT')},
                     {'arm_id': f('z'), 'study_role': f('strategy'), 'result_validity': f('CURRENT')}]}
    r = compare({'mechanism': 'b', 'markets': ['MGC'], 'holding_period': 'same_session', 'entry_timeframe': 1}, [card])
    assert ids(r, 'DIRECT') == ['y']                         # the arm without its own mechanism on a mixed card is never matched
