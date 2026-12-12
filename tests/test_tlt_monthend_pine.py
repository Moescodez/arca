"""TLT-MONTHEND-FLOW-v1: local checks of the Pine file and its Python calendar mirror. No price data; synthetic closes only."""
import re
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest
from dateutil.easter import easter as du_easter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/research"))
import tlt_monthend_calendar_check as C  # noqa: E402
from src.research import pine_lookahead as la  # noqa: E402

PINE = ROOT / "pinescript/TLT_MONTHEND_FLOW_v1.pine"
SRC = PINE.read_text()
CODE = la._strip_comments(SRC)
REF, _ = C.reference_closures()


# ---- Pine text --------------------------------------------------------------------------------------------------------
def test_static_lookahead_check_passes():
    r = la.static_check(SRC)
    assert r["clean"], r["problems"]


@pytest.mark.parametrize("token", ["barstate.islast", "varip", "timenow", "request.", "security", "lookahead",
                                   "barstate.isrealtime", "strategy.percent_of_equity"])
def test_no_forbidden_token_in_code(token):
    assert token not in CODE


def test_no_negative_history_offset():
    assert not re.search(r"\[\s*-", CODE)


def test_strategy_properties_are_exactly_the_green_build():
    assert SRC.splitlines()[0] == "//@version=6"
    args = " ".join(la._calls(CODE, "strategy")[0].split())
    for prop in ["initial_capital = 100000", "default_qty_type = strategy.fixed",
                 "commission_type = strategy.commission.cash_per_contract", "commission_value = 0.005", "slippage = 1",
                 "backtest_fill_limits_assumption = 1", "use_bar_magnifier = true", "process_orders_on_close = true",
                 "calc_on_order_fills = false", "calc_on_every_tick = false", "pyramiding = 0",
                 "fill_orders_on_standard_ohlc = true"]:
        assert prop in args, prop


def test_inputs_windows_and_guards():
    assert 'input.string("Discovery", "Window", options = ["Discovery", "Out-of-Sample"])' in CODE
    assert re.search(r"bool oosApproved = input\.bool\(false,", CODE)
    assert re.search(r"int N = input\.int\(3,", CODE)
    assert re.search(r"float dollars = input\.float\(25000\.0,", CODE)
    assert "math.floor(dollars / close[1])" in CODE
    for k in ("20100101", "20211231", "20220101", "20260630"):
        assert k in CODE
    assert "d8 <= 20260630" in CODE                                    # hard end, any inputs
    assert "timeframe.isdaily" in CODE and "chart.is_standard" in CODE and "runtime.error(" in CODE
    assert "syminfo.timezone" in CODE
    assert CODE.count("strategy.entry(") == 1 and CODE.count("strategy.close(") == 2


def test_pine_calendar_constants_match_the_python_mirror():
    body = CODE.split("f_dow(int y, int m, int d) =>")[1].split("f_nthWd")[0]
    table = [int(v) for _, v in re.findall(r"^\s+(\d+) => (\d+)$", body, re.M)]
    default = int(re.search(r"^\s+=> (\d+)$", body, re.M).group(1))
    assert table + [default] == [0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4]
    assert "y >= 2022 and f_fixedObs(y, m, d, 6, 19, true)" in CODE
    assert "f_fixedObs(y, m, d, 1, 1, false)" in CODE
    assert "f_fixedObs(y, m, d, 12, 25, true)" in CODE and "f_fixedObs(y, m, d, 7, 4, true)" in CODE
    assert "if d < dim" in CODE                                         # Pine for-loops count down when start > end


# ---- calendar mirror --------------------------------------------------------------------------------------------------
def test_day_of_week_and_easter_arithmetic():
    d = date(2009, 1, 1)
    while d.year <= 2027:
        assert C.dow(d.year, d.month, d.day) == (d.weekday() + 1) % 7
        d += timedelta(days=1)
    for y in range(1900, 2101):
        e = du_easter(y)
        assert C.easter(y) == (e.month, e.day)


def test_scheduled_rules_equal_reference_except_unscheduled_closures():
    sched = C.scheduled_holidays()
    assert sched <= REF
    assert sorted(REF - sched) == sorted(C.UNSCHEDULED)


@pytest.mark.parametrize("n", [3, 5])
def test_exactly_one_entry_and_one_exit_every_month(n):
    sim = C.simulate(n, REF)
    pm = sim["per_month"]
    assert len(pm) == 198 and sim["bad_last_bar_months"] == []
    for m, rec in pm.items():
        assert len(rec["entries"]) == 1 and len(rec["exits"]) == 1 and not rec["fallback_exits"], m
        assert rec["entries"][0] < rec["exits"][0]
        assert rec["entries"][0][:7] == rec["exits"][0][:7] == m


def test_n2_neighbour_loses_only_october_2012_to_sandy():
    pm = C.simulate(2, REF)["per_month"]
    assert [m for m, r in pm.items() if len(r["entries"]) != 1] == ["2012-10"]


def test_trade_counts_144_discovery_54_out_of_sample():
    sim = C.simulate(3, REF)
    assert C.window_count(sim, *C.DISCOVERY) == 144
    assert C.window_count(sim, *C.OUT_OF_SAMPLE) == 54


def test_months_the_scheduled_calendar_gets_wrong():
    assert C.months_touched(3, REF) == ["2012-10", "2025-01"]
    assert C.months_touched(2, REF) == ["2012-10"]
    assert C.months_touched(5, REF) == ["2012-10", "2018-12", "2025-01"]


def test_good_friday_month_ends():
    # Good Friday is the last weekday of March in 2013, 2018 and 2024: the Thursday before is the month's last bar
    for d in ("2013-03-28", "2018-03-29", "2024-03-28"):
        y, m, dd = map(int, d.split("-"))
        assert C.td_left(y, m, dd) == 0 and C.true_days(y, m, REF)[-1].isoformat() == d


# ---- table mirror on synthetic closes ---------------------------------------------------------------------------------
def _days(y0=2010, y1=2021):
    return [d for y, m in C.months((y0, 1), (y1, 12)) for d in C.true_days(y, m, REF)]


def _closes(rets):
    return list(100.0 * np.cumprod(1 + np.asarray(rets)))


def test_lookahead_truncation_leaves_completed_months_unchanged():
    days = _days()
    rng = np.random.default_rng(7)
    closes = _closes(rng.normal(0, 0.01, len(days)))
    full = {r["month"]: r for r in C.month_stats(days, closes, 3)}
    for cut in (300, 1111, 2500):
        perturbed = closes[:cut] + list(np.asarray(closes[cut:]) * rng.uniform(0.5, 1.5, len(days) - cut))
        part = C.month_stats(days, perturbed, 3)
        done = [r for r in part if r["month"] < f"{days[cut].year}-{days[cut].month:02d}"]
        assert done and all(r == full[r["month"]] for r in done)


def test_planted_signal_is_recovered():
    days = _days()
    rng = np.random.default_rng(11)
    rets = rng.normal(0, 0.005, len(days))
    for i, d in enumerate(days):
        if 0 <= C.td_left(d.year, d.month, d.day) < 3:               # the 3 sessions held: C(3) -> C(0)
            rets[i] += 0.002
    rows = C.month_stats(days, _closes(rets), 3)
    sig = np.array([r["signal"] for r in rows])
    paired = np.array([r["paired"] for r in rows])
    assert len(rows) == 143                                            # first month excluded (not seen from its start)
    assert abs(sig.mean() - 0.006) < 0.002
    assert paired.mean() / (paired.std(ddof=1) / np.sqrt(len(paired))) > 3


def test_zero_edge_random_closes():
    days = _days()
    rng = np.random.default_rng(3)
    rows = C.month_stats(days, _closes(rng.normal(0, 0.01, len(days))), 3)
    for key in ("signal", "paired"):
        x = np.array([r[key] for r in rows])
        assert abs(x.mean()) < 3 * x.std(ddof=1) / np.sqrt(len(x))
