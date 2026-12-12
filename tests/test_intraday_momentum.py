"""MNQ_INTRADAY_MOMENTUM_1515_V1: synthetic-market and causality tests (no market data)."""
import pandas as pd

from src.backtest import replay_engine as engine
from src.backtest import replay_resting_limit as resting
from src.backtest.intraday_momentum import CONFIG, IntradayMomentum


def day_frame(day, base, late_up):
    """One regular session: flat at `base` until 15:14 except the 15:10 bar closing at base +/- 2; late range 4 points."""
    rows, start = [], pd.Timestamp(f'{day} 09:30', tz='America/New_York')
    for k in range(390):
        t = start + pd.Timedelta(minutes=k)
        minute = 570 + k
        p = base
        if 910 <= minute < 915:
            p = base + (2 if late_up else -2)
        h, l = p + 0.5, p - 0.5
        if 915 <= minute < 945:
            h, l = p + 2, p - 2
        rows.append({'open': p, 'high': h, 'low': l, 'close': p, 'volume': 10000.0, 'session_end_date': day, 'selected_contract': 'MNQZ5',
                     'bar_start_utc': t.tz_convert('UTC'), 'bar_start_et': t, 'instrument': 'MNQ'})
    return rows


def frame(n=22, last_up=True):
    days = pd.bdate_range('2025-04-01', periods=n).strftime('%Y-%m-%d')
    rows = []
    for i, d in enumerate(days):
        rows += day_frame(d, 100.0, last_up if i == n - 1 else True)
    return pd.DataFrame(rows), list(days)


def run_signals(f, evaluation):
    data = engine.MinuteData(f)
    s = IntradayMomentum(CONFIG, evaluation, .25)
    out = []
    for i in range(data.n):
        m = data.bar(i)
        sig = s.on_minute(m, lambda *a, **k: None)
        if sig:
            out.append((m.session, m.iso_et[11:16], sig))
    return out


def test_no_signal_before_twenty_previous_ranges_then_one_per_session_at_1515():
    f, days = frame(22)
    out = run_signals(f, days)
    assert [o[0] for o in out] == days[20:]               # sessions 21 and 22 only
    assert all(o[1] == '15:14' for o in out)               # emitted on the minute completing the 15:10 bar
    sig = out[-1][2]
    assert sig['direction'] == 1 and sig['stop_distance'] == 4.0 and sig['stop'] == 102.0 - 4.0


def test_direction_follows_the_sign_of_the_previous_close_to_1514_return():
    f, days = frame(22, last_up=False)
    assert run_signals(f, days)[-1][2]['direction'] == -1


def test_predictor_uses_only_the_previous_sessions_close():
    f, days = frame(22)
    out = run_signals(f, days)
    assert abs(out[-1][2]['predictor'] - (102.0 / 100.0 - 1)) < 1e-12


def test_engine_flattens_at_1545_and_never_holds_overnight():
    f, days = frame(22)
    data = engine.MinuteData(f)
    info = {'evaluation_sessions': days, 'warmup_sessions': [], 'roll_sessions': []}
    e = resting.RestingLimitV2Engine(data, CONFIG, info, product='MNQ', slip=1, strategy_cls=IntradayMomentum)
    e.run()
    assert e.trades and all('1545' in t['exit_reason'] or 'STOP' in t['exit_reason'] or 'TARGET' in t['exit_reason'] for t in e.trades)
    assert all(t['exit_time'][:10] == t['session'] for t in e.trades)
