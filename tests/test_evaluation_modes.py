"""ARCA_EVAL_MODES_V1: Mode A (market edge, 1 contract, no account) and Mode B (frozen funded account) see the same signals."""
import pandas as pd
import pytest

from src.backtest import evaluation_modes as modes
from src.backtest import replay_engine as engine
from src.backtest.orb15_break_retest import CONFIG, ORB15BreakRetest
from src.backtest.replay_resting_limit import RestingLimitV2Engine
from tests.test_orb15_break_retest import BREAK_UP, FLAT, RETEST_UP, session_frame

LOSER = [FLAT, BREAK_UP, RETEST_UP, (100.5, 100.75, 98.0, 98.5)]      # long signal, stop 99.75 taken out
WINNER = [FLAT, BREAK_UP, RETEST_UP, (100.75, 102.0, 100.5, 101.5), (103.0, 106.0, 102.75, 105.5), (105.5, 106, 105, 105.5)]


def frame(days, bars_for):
    return pd.concat([session_frame(d, bars_for(i), after=bars_for(i)[-1][3]) for i, d in enumerate(days)], ignore_index=True)


def days(n):
    return [d.strftime('%Y-%m-%d') for d in pd.bdate_range('2025-01-06', periods=n)]


def info(ds):
    return {'evaluation_sessions': ds, 'warmup_sessions': [], 'roll_sessions': []}


def run_both(ds, bars_for):
    return modes.evaluate_both(engine.MinuteData(frame(ds, bars_for)), CONFIG, info(ds), strategy_cls=ORB15BreakRetest)


def test_account_failure_truncates_only_mode_b():
    ds = days(90)                                                    # 10 contracts x ~$37 a loss reaches the $2,000 floor
    out = run_both(ds, lambda i: LOSER)
    a, b = out[modes.MARKET_EDGE], out[modes.FUNDED_ACCOUNT]
    assert out['signals'] == 90
    assert a['trades'] == 90 and a['max_quantity'] == 1            # every eligible signal traded at 1 contract
    assert b['trades'] < 90 and b['account_truncated'] > 0          # the funded account stopped trading
    assert a['account_truncated'] == 0
    assert a['topstep_mll_status'] == 'NOT_APPLICABLE'


def test_both_modes_see_identical_signals_and_identical_per_contract_prices():
    ds = days(12)
    out = run_both(ds, lambda i: WINNER if i % 3 == 0 else LOSER)
    ea, eb = out['engines'][modes.MARKET_EDGE], out['engines'][modes.FUNDED_ACCOUNT]
    assert modes.signal_keys(ea) == modes.signal_keys(eb)
    # Where both traded, entry, exit and exit reason agree: only quantity and account effects differ.
    tb = {t['signal_time']: t for t in eb.trades}
    shared = [t for t in ea.trades if t['signal_time'] in tb]
    assert shared
    for t in shared:
        u = tb[t['signal_time']]
        assert (t['entry'], t['exit'], t['exit_reason'], t['initial_stop'], t['target']) == (u['entry'], u['exit'], u['exit_reason'], u['initial_stop'], u['target'])
        assert t['quantity'] == 1
        assert t['net_r'] == pytest.approx(t['net_pnl'] / t['initial_risk_usd'])


def test_mode_a_keeps_execution_constraints():
    ds = days(3)
    rolled = {'evaluation_sessions': ds, 'warmup_sessions': [], 'roll_sessions': [ds[1]]}
    data = engine.MinuteData(frame(ds, lambda i: LOSER))
    a = modes.MarketEdgeEngine(data, CONFIG, rolled, strategy_cls=ORB15BreakRetest).run()
    assert [d['disposition'] for d in a.decisions].count('ROLL_SESSION_EXCLUDED') == 1
    assert len(a.trades) == 2


def test_mode_a_never_reaches_the_frozen_risk_cap_logic_or_floor():
    ds = days(90)
    a = modes.MarketEdgeEngine(engine.MinuteData(frame(ds, lambda i: LOSER)), CONFIG, info(ds), strategy_cls=ORB15BreakRetest).run()
    assert len(a.trades) == 90 and a.pnl < 0 and len(a.sessions) == 90   # losing all along, never stopped
    assert not any(t['exit_reason'].startswith(('ACCOUNT', 'DAILY')) for t in a.trades)


def test_mode_b_is_the_unchanged_frozen_engine():
    ds = days(40)
    data = engine.MinuteData(frame(ds, lambda i: LOSER))
    direct = RestingLimitV2Engine(data, CONFIG, info(ds), strategy_cls=ORB15BreakRetest).run()
    via = modes.evaluate_both(engine.MinuteData(frame(ds, lambda i: LOSER)), CONFIG, info(ds), strategy_cls=ORB15BreakRetest)['engines'][modes.FUNDED_ACCOUNT]
    assert direct.chain == via.chain and direct.trades == via.trades
