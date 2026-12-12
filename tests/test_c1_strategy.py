"""C1 adapter (prior-session sweep and reclaim) on synthetic minutes: the frozen rule's edges, one at a time.
The exact reproduction against saved MNQ-C1 signals is `scripts/paper/verify_c1_adapter.py`; these tests need no data."""
import math
from datetime import date

import numpy as np
import pandas as pd
import pytest

from src.backtest.replay_engine import MinuteBar
from src.paper_execution import environment
from src.paper_execution import topstep_rules as tr
from src.paper_execution.c1_strategy import C1Strategy, _WilderATR, tickround
from src.paper_execution.report import build
from src.paper_execution.runner import PaperRun, minute_frame
from src.research.prospective_futures_collector import _normalize

DAYS = ["2026-11-02", "2026-11-03"]
SWEEP_MINUTE = 597           # inside the five-minute bar 09:55-10:00 (minutes 595..599), which ends at 10:00


def flat_session(day, contract="NQZ6", base=100.0):
    """390 minutes, open = close = base, high = base + 0.5, low = base - 0.5, so the session range is base +/- 0.5."""
    return [dict(session=day, contract=contract, et_minute=570 + i, open=base, high=base + .5, low=base - .5,
                 close=base, volume=100.0) for i in range(390)]


def bars(rows):
    out = []
    for i, r in enumerate(rows):
        h, mnt = divmod(r["et_minute"] + 1, 60)
        out.append(MinuteBar(i, r["session"], r["contract"], 0, r["et_minute"], "", f"{r['session']}T{h:02d}:{mnt:02d}:00-05:00",
                             r["open"], r["high"], r["low"], r["close"], r["volume"]))
    return out


def run(rows, scheduled=DAYS, **kw):
    strategy, signals, evals = C1Strategy(scheduled, **kw), [], []
    for b in bars(rows):
        s = strategy.on_minute(b, lambda kind, **p: evals.append(p))
        if s:
            signals.append(s)
    return signals, evals


def sweep_day(direction=1, contract="NQZ6", minute=SWEEP_MINUTE, close=100.0, day=DAYS[1]):
    rows = flat_session(day, contract)
    r = next(x for x in rows if x["et_minute"] == minute)
    if direction == 1:
        r["low"] = 99.0                     # two ticks below the prior low of 99.5
    else:
        r["high"] = 101.0                   # two ticks above the prior high of 100.5
    end = next(x for x in rows if x["et_minute"] == minute - (minute - 570) % 5 + 4)
    end["close"] = close
    return rows


def exact_reference_atr(high, low, close):
    """The adapter's recursion in exact rationals, rounding to float only where IEEE operations round: fma and the
    multiply and divide each round once. Identical on every platform, so it checks the adapter, not the machine."""
    from fractions import Fraction as F
    from src.paper_execution.c1_strategy import ALPHA, OLD_WT_FACTOR
    out, weighted, prev, n = [], None, None, 0
    for h, lo, c in zip(high, low, close):
        tr = h - lo if prev is None else max(h - lo, abs(h - prev), abs(lo - prev))
        prev = c
        if n == 0:
            weighted = tr
        elif weighted != tr:
            fma = float(F(OLD_WT_FACTOR) * F(weighted) + F(float(F(ALPHA) * F(tr))))
            weighted = float(F(fma) / F(OLD_WT_FACTOR + ALPHA))
        n += 1
        out.append(weighted if n >= 14 else math.nan)
    return out


def test_atr_matches_an_exact_rational_reference_on_any_platform():
    rng = np.random.default_rng(11)
    close = 15000 + np.cumsum(rng.integers(-12, 13, 400)) * 0.25
    high, low = close + rng.integers(0, 9, 400) * 0.25, close - rng.integers(0, 9, 400) * 0.25
    atr = _WilderATR()
    got = [atr.update(h, lo, c) for h, lo, c in zip(high, low, close)]
    want = exact_reference_atr(high.tolist(), low.tolist(), close.tolist())
    assert all((a != a and b != b) or a == b for a, b in zip(got, want))


@pytest.mark.skipif(environment.problems(strict=True) != [], reason="pandas' fused ewm kernel is pinned: pandas 3.0.3 on arm64")
def test_atr_matches_pandas_ewm_bit_for_bit():
    rng = np.random.default_rng(7)
    for segment in range(3):                                   # the frozen code groups by contract segment
        n = 300
        close = 15000 + np.cumsum(rng.integers(-12, 13, n)) * 0.25
        high = close + rng.integers(0, 9, n) * 0.25
        low = close - rng.integers(0, 9, n) * 0.25
        frame = pd.DataFrame({"high": high, "low": low, "close": close})
        pc = frame.close.shift(1)
        true_range = pd.concat([frame.high - frame.low, (frame.high - pc).abs(), (frame.low - pc).abs()], axis=1).max(axis=1)
        expected = true_range.ewm(alpha=1/14, adjust=False, min_periods=14).mean().tolist()
        atr = _WilderATR()
        got = [atr.update(h, lo, c) for h, lo, c in zip(high, low, close)]
        assert all((a != a and b != b) or a == b for a, b in zip(got, expected)), segment
        assert all(math.isnan(x) for x in got[:13]) and not math.isnan(got[13])


def test_long_sweep_and_reclaim_of_the_prior_low():
    signals, _ = run(flat_session(DAYS[0]) + sweep_day(1))
    assert len(signals) == 1
    s = signals[0]
    assert s["direction"] == 1 and s["session"] == DAYS[1] and s["signal_time"].endswith("T10:00:00-05:00")
    assert s["stop"] == 98.75                                   # one tick below the bar's low, rounded away
    atr = s["atr"]
    assert 1.0 < atr < 1.1 and s["limit"] == tickround(100.0 + .25 * atr, .25, -1) == 100.25
    assert s["prior5_volume"] == 500.0 and s["contract"] == "NQZ6" and s["setup"] == "prior_session_sweep_reclaim"


def test_short_mirrors_at_the_prior_high():
    signals, _ = run(flat_session(DAYS[0]) + sweep_day(-1))
    assert [s["direction"] for s in signals] == [-1]
    assert signals[0]["stop"] == 101.25 and signals[0]["limit"] == 99.75


def test_no_reclaim_no_signal():
    # The close must come back at least a tick inside the prior range: 99.5 + 0.25. A close at 99.5 is not enough.
    signals, evals = run(flat_session(DAYS[0]) + sweep_day(1, close=99.5))
    assert signals == [] and all(e["result"] == "NO_SETUP" for e in evals)


def test_an_incomplete_five_minute_bar_is_never_judged():
    day = [r for r in sweep_day(1) if r["et_minute"] != 595]   # the sweep bar loses its first minute
    signals, _ = run(flat_session(DAYS[0]) + day)
    assert signals == []


def test_window_and_minimum_bar_index():
    def signals_at(minute, keep=lambda r: True):
        return run(flat_session(DAYS[0]) + [r for r in sweep_day(1, minute=minute) if keep(r)])[0]
    # Bar end must be 09:45..11:30 AND the bar at least the fourth complete one (index >= 3), as frozen. In a
    # complete session the 09:45 bar is only the third, so the first eligible bar ends 09:50.
    assert signals_at(582) == []                                         # ends 09:45, index 2
    assert len(signals_at(587)) == 1                                     # ends 09:50, index 3
    assert len(signals_at(687)) == 1                                     # ends 11:30
    assert signals_at(692) == []                                         # ends 11:35
    assert signals_at(587, keep=lambda r: r["et_minute"] >= 575) == []   # 09:30 bar missing: 09:50 is index 2


def test_prior_session_must_be_the_scheduled_previous_one_on_the_same_contract():
    # A scheduled session in between was not seen: no prior levels, so no signal (the frozen rule does not reach back).
    gap = flat_session(DAYS[0]) + sweep_day(1, day="2026-11-04")
    assert run(gap, scheduled=[DAYS[0], "2026-11-03", "2026-11-04"])[0] == []
    assert len(run(gap, scheduled=[DAYS[0], "2026-11-04"])[0]) == 1     # same bars, no session missing: a signal
    # A contract roll between the sessions: the prior session's levels belong to another contract.
    assert run(flat_session(DAYS[0], contract="NQU6") + sweep_day(1))[0] == []


def test_signals_outside_evaluation_sessions_are_withheld():
    rows = flat_session(DAYS[0]) + sweep_day(1)
    signals, evals = run(rows, evaluation_sessions=[DAYS[0]])
    assert signals == [] and any(e["result"] == "SIGNAL" for e in evals)  # judged, recorded, not returned


def test_c1_in_the_paper_runner(tmp_path):
    """End to end on synthetic prices: one signal, every R:R arm decides, fills and exits; nothing else trades."""
    frames = []
    for rows in (flat_session(DAYS[0], base=20000.0), sweep_day_at(20000.0)):
        day = rows[0]["session"]
        et = pd.date_range(f"{day} 09:30", periods=390, freq="min", tz="America/New_York")
        raw = pd.DataFrame({"window_start": et.tz_convert("UTC").as_unit("ns").asi8,
                            "open": [r["open"] for r in rows], "high": [r["high"] for r in rows],
                            "low": [r["low"] for r in rows], "close": [r["close"] for r in rows],
                            "volume": 100, "session_end_date": day, "ticker": "NQZ6", "transactions": 10,
                            "dollar_volume": 1.0})
        frames.append(_normalize(raw, "NQZ6", date.fromisoformat(day))[0])
    data = minute_frame(pd.concat(frames, ignore_index=True), "NQ")
    paper = PaperRun(run_id="c1", mode="SYNTHETIC", strategy=C1Strategy(DAYS), strategy_config={"id": "C1"},
                     symbol="MNQ", journal_path=tmp_path / "c1.jsonl", calendar=tr.Calendar("synthetic"),
                     kill_path=tmp_path / "KILL", feed={"kind": "synthetic", "sessions": DAYS}, entry_eligible_bars=1,
                     flat_et_minute=955)
    paper.run(data)
    report = build(paper.journal.path)
    assert report["signals"]["traded"] == 1
    assert len(report["arms"]) == 4 and all(a["decisions"] == {"ACCEPTED": 1} for a in report["arms"].values())


def sweep_day_at(base):
    """The long sweep day shifted to `base`, then rising a tick a minute from 10:01 so the entry limit fills."""
    rows = sweep_day(1)
    shift = base - 100.0
    for r in rows:
        for k in ("open", "high", "low", "close"):
            r[k] += shift
    for r in rows:
        if r["et_minute"] >= 600:
            step = 0.25 * (r["et_minute"] - 599)
            r["open"], r["close"] = base + step - 0.25, base + step
            r["high"], r["low"] = r["close"] + .25, r["open"] - .25
    return rows

