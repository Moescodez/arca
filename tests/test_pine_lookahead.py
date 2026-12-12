import json
from pathlib import Path
from src.research import pine_lookahead as la
from src.research import tradingview_workflow as wf

ROOT = Path(__file__).resolve().parents[1]


def test_registered_demo_stays_flagged_for_its_documented_trigger():
    r = la.static_check(wf.SOURCE.read_text())
    assert not r['clean'] and any('calc_on_order_fills' in p for p in r['problems'])


def test_clean_strategy_passes_and_common_traps_fail():
    clean = '//@version=6\nstrategy("x", calc_on_order_fills=false)\nh = request.security(syminfo.tickerid, "D", high[1], lookahead=barmerge.lookahead_on)\nplot(h)\n'
    assert la.static_check(clean)['clean']
    assert not la.static_check(clean.replace('high[1]', 'high'))['clean']                       # lookahead_on without offset
    assert not la.static_check('strategy("x")\nx = request.security(syminfo.tickerid, "D", close)\n')['clean']   # implicit
    assert not la.static_check('strategy("x")\nt = timenow\n')['clean']
    assert la.static_check('strategy("x")\n// calc_on_order_fills=true in a comment\n')['clean']


def test_native_flag_reads_tradingviews_own_report():
    report = {'nodes': [{'role': 'AXStaticText', 'value': 'This strategy may use look-ahead bias, which can lead to unrealistically profitable results.'}]}
    assert la.native_flag(report) is True and la.native_flag({'nodes': []}) is False and la.native_flag(None) is None
    assert la.assess('strategy("x")\n', {'nodes': []})['status'] == 'CLEAN'
    assert la.assess('strategy("x")\n', report)['status'] == 'PLATFORM_FLAGGED_UNEXPLAINED'
    assert la.assess(wf.SOURCE.read_text(), report)['status'] == 'POTENTIALLY_CONTAMINATED'
