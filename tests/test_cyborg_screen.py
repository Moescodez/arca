"""Step 2 of CYBORG-LEADER-v1: the screen on made-up bars. No network and no market data."""
import copy
from datetime import date

import numpy as np
import pytest

from src.cyborg import rules, screen

CFG = rules.load()
DAYS = rules.sessions(date(2026, 8, 24), date(2026, 12, 4), CFG)          # 72 sessions


def bars(start, drift, n=len(DAYS), volume=3e6, wobble=0.0, seed=0):
    rng = np.random.default_rng(seed)
    close = start * np.cumprod(1 + drift + wobble * rng.standard_normal(n))
    return [{"o": c * 0.995, "h": c * 1.01, "l": c * 0.985, "c": c, "v": volume} for c in close]


def make(spec):
    return screen.panel_from_rows({d: [{"T": t, **rows[i]} for t, rows in spec.items() if rows[i] is not None]
                                   for i, d in enumerate(DAYS)})


SPEC = {
    "LEAD": bars(100, 0.004),                    # steady uptrend, strongest
    "GOOD": bars(200, 0.002),                    # steady uptrend, weaker
    "DOWN": bars(300, -0.003),                   # downtrend
    "CHEAP": bars(4, 0.004, volume=9e7),         # below $10
    "THIN": bars(50, 0.004, volume=1e5),         # $5M a day
    "GAPPY": [None if i == 40 else b for i, b in enumerate(bars(80, 0.004))],   # one missing session
    "FADE": bars(100, 0.004)[:60] + bars(100 * 1.004 ** 60, -0.004, n=len(DAYS) - 60),  # up, then below its averages
}


def test_only_liquid_uptrends_are_shown_and_ranked_by_strength():
    out = screen.screen(make(SPEC), len(DAYS) - 1, CFG)
    assert [r["ticker"] for r in out["rows"]] == ["LEAD", "GOOD"]
    assert out["counts"] == {"tickers_in_store": 7, "with_complete_windows": 6, "liquid": 4, "in_uptrend": 2, "shown": 2}
    lead = out["rows"][0]
    assert lead["rs_percentile"] == 100.0 and lead["rank"] == 1 and out["evidence_label"] == "RULE_SCREEN_UNTESTED"
    c = np.array([b["c"] for b in SPEC["LEAD"]])
    assert lead["rs_return_pct"] == pytest.approx(100 * (c[-1] / c[-64] - 1), abs=0.01)
    assert lead["prior_day_high"] == pytest.approx(c[-1] * 1.01, abs=1e-3) and lead["prior_day_low"] == pytest.approx(c[-1] * 0.985, abs=1e-3)
    tr = [max(1.01 * c[i] - 0.985 * c[i], abs(1.01 * c[i] - c[i - 1]), abs(0.985 * c[i] - c[i - 1])) for i in range(len(c) - 20, len(c))]
    assert lead["atr20"] == pytest.approx(np.mean(tr), abs=1e-3)
    assert lead["atr_trail_distance"] == pytest.approx(1.5 * np.mean(tr), abs=2e-3)


def test_the_universe_filter_is_applied_before_ranking():
    out = screen.screen(make(SPEC), len(DAYS) - 1, CFG, allowed={"GOOD", "DOWN"})
    assert [r["ticker"] for r in out["rows"]] == ["GOOD"] and out["counts"]["liquid"] == 2


INTERIM = "INTERIM_20D_WARMUP"


def test_the_rule_follows_the_stored_sessions_and_switches_by_itself_at_64():
    assert [screen.rule(CFG, n)["mode"] for n in (1, 19, 20, 21, 63, 64, 70)] == [
        screen.NO_RULE, screen.NO_RULE, INTERIM, INTERIM, INTERIM, screen.FULL_RULE, screen.FULL_RULE]
    assert screen.rule(CFG, 24) == {"mode": INTERIM, "sma_fast": 10, "sma_slow": 20, "rising_lookback": 0, "rs_lookback": 20, "sessions": 24}
    assert screen.rule(CFG, 64) == {"mode": screen.FULL_RULE, "sma_fast": 20, "sma_slow": 50, "rising_lookback": 5, "rs_lookback": 63, "sessions": 64}
    plain = copy.deepcopy(CFG)
    del plain["screen"]["interim_warmup"]                                # without the owner's interim rule nothing ranks before 64
    assert {screen.rule(plain, n)["mode"] for n in (20, 40, 63)} == {screen.NO_RULE} and screen.rule(plain, 64)["mode"] == screen.FULL_RULE
    assert screen.screen(make(SPEC), 40, plain)["rows"] == []


def test_a_short_history_shows_nothing_instead_of_a_partial_window():
    p = make(SPEC)
    for t in (10, 18):                                                   # under 20 stored sessions: no rule at all
        out = screen.screen(p, t, CFG)
        assert out["rows"] == [] and out["ranking_mode"] == screen.NO_RULE and out["counts"]["with_complete_windows"] == 0
    out = screen.screen(p, 19, CFG)                                      # exactly 20: a 20-session return needs 21 closes
    assert out["ranking_mode"] == INTERIM and out["rows"] == [] and out["counts"]["with_complete_windows"] == 0
    for t in (20, 49, 62):                                               # 21 to 63 sessions: the interim rule, labelled
        out = screen.screen(p, t, CFG)
        shown = [r["ticker"] for r in out["rows"]]
        assert out["ranking_mode"] == INTERIM and {"LEAD", "GOOD"} <= set(shown) and not {"DOWN", "CHEAP", "THIN"} & set(shown)
        assert all("sma10" in r and "sma20" in r and "sma50" not in r for r in out["rows"])
    assert "GAPPY" not in [r["ticker"] for r in screen.screen(p, 49, CFG)["rows"]]      # its 20-session windows hold the missing bar
    first_full = screen.screen(p, 63, CFG)                               # the first session with 64 closes: the full rule
    assert first_full["ranking_mode"] == screen.FULL_RULE and first_full["counts"]["with_complete_windows"] == 6
    assert all("sma50" in r and "sma10" not in r for r in first_full["rows"]) and first_full["rows"]
    assert screen.levels(p, 19, "LEAD", CFG) is None and screen.levels(p, 20, "LEAD", CFG) is not None
    assert screen.levels(p, 70, "NOPE", CFG) is None


def test_the_interim_rule_ranks_24_sessions_on_the_20_session_return():
    spec = {"FAST": bars(50, 0.006), "LEAD": bars(100, 0.004), "GOOD": bars(200, 0.002), "DOWN": bars(300, -0.003),
            "CHEAP": bars(4, 0.006, volume=9e7), "THIN": bars(50, 0.006, volume=1e5),
            # the largest 20-session return of all, but three hard down sessions leave the close under its 10-session average
            "DIP": bars(100, 0.02)[:21] + bars(100 * 1.02 ** 21, -0.05, n=len(DAYS) - 21)}
    t = 23                                                               # 24 stored sessions, as on 2026-12-04
    out = screen.screen(make(spec), t, CFG)
    assert out["ranking_mode"] == INTERIM and out["rule"]["sessions"] == 24 and out["evidence_label"] == "RULE_SCREEN_UNTESTED"
    assert [r["ticker"] for r in out["rows"]] == ["FAST", "LEAD", "GOOD"]
    assert out["counts"] == {"tickers_in_store": 7, "with_complete_windows": 7, "liquid": 5, "in_uptrend": 3, "shown": 3}
    fast = out["rows"][0]
    c = np.array([b["c"] for b in spec["FAST"]])
    assert fast["rs_return_pct"] == pytest.approx(100 * (c[t] / c[t - 20] - 1), abs=0.01)
    assert fast["sma10"] == pytest.approx(c[t - 9:t + 1].mean(), abs=1e-3) and fast["sma20"] == pytest.approx(c[t - 19:t + 1].mean(), abs=1e-3)
    dip = np.array([b["c"] for b in spec["DIP"]])
    assert dip[t] / dip[t - 20] > c[t] / c[t - 20] and dip[t] < dip[t - 9:t + 1].mean()      # strongest return, not in an uptrend
    assert [r["rs_percentile"] for r in out["rows"]] == [75.0, 50.0, 25.0]                # DIP holds 100, DOWN holds 0
    assert fast["prior_day_high"] == pytest.approx(c[t] * 1.01, abs=1e-3) and fast["prior_day_low"] == pytest.approx(c[t] * 0.985, abs=1e-3)
    tr = [max(1.01 * c[i] - 0.985 * c[i], abs(1.01 * c[i] - c[i - 1]), abs(0.985 * c[i] - c[i - 1])) for i in range(t - 19, t + 1)]
    assert fast["atr20"] == pytest.approx(np.mean(tr), abs=1e-3) and fast["atr_trail_distance"] == pytest.approx(1.5 * np.mean(tr), abs=2e-3)
    flat = {**spec, "SLOPE": bars(100, 0.004)[:14] + [dict(b) for b in bars(100, 0.004)[13:14]] * (len(DAYS) - 14)}
    assert "SLOPE" not in [r["ticker"] for r in screen.screen(make(flat), t, CFG)["rows"]]   # close equal to SMA10: not above it


def test_truncation_values_as_of_a_session_do_not_change_when_later_bars_arrive():
    spec = {k: (bars(100 + 7 * i, 0.001 * (i - 2), wobble=0.02, seed=i, volume=3e6)) for i, k in enumerate("ABCDEFGH")}
    full = make(spec)
    for t in (19, 20, 23, 40, 62, 63, 65, 68, 70):                       # no rule, the interim rule, the switch, the full rule
        cut = make({k: v[:t + 1] + [None] * (len(DAYS) - t - 1) for k, v in spec.items()})
        cut = screen.Panel(cut.days[:t + 1], cut.tickers, cut.o[:t + 1], cut.h[:t + 1], cut.l[:t + 1], cut.c[:t + 1], cut.v[:t + 1])
        assert screen.screen(cut, t, CFG) == screen.screen(full, t, CFG)
        for params in (None, screen.rule(CFG, t + 1)):
            a, b = screen.features(cut, t, CFG, params), screen.features(full, t, CFG, params)
            assert a.keys() == b.keys()
            for k in a:
                np.testing.assert_array_equal(a[k], b[k])
    assert screen.screen(full, 23, CFG)["rows"] and screen.screen(full, 62, CFG)["ranking_mode"] == INTERIM
    changed = copy.deepcopy(spec)
    for k in changed:
        for i in range(66, len(DAYS)):
            changed[k][i] = {x: y * 3 for x, y in changed[k][i].items()}
    assert screen.screen(make(changed), 65, CFG) == screen.screen(full, 65, CFG)
    for t in (23, 62):                                                   # the interim list of a session is fixed once it is made
        assert screen.screen(make(changed), t, CFG) == screen.screen(full, t, CFG)


def test_splits_are_applied_only_once_executed():
    raw = bars(400, 0.004)
    ex = DAYS[50]
    split_rows = [dict(b) if i < 50 else {**{k: b[k] / 4 for k in "ohlc"}, "v": b["v"] * 4} for i, b in enumerate(raw)]
    splits = [{"ticker": "LEAD", "execution_date": ex.isoformat(), "split_from": 1, "split_to": 4}]
    p = make({"LEAD": split_rows, "GOOD": SPEC["GOOD"], "DOWN": SPEC["DOWN"]})
    adj = screen.adjust_splits(p, splits, len(DAYS) - 1)
    k = adj.column("LEAD")
    np.testing.assert_allclose(adj.c[:, k], np.array([b["c"] for b in raw]) / 4)
    np.testing.assert_allclose(adj.c[:, k] * adj.v[:, k], [b["c"] * b["v"] for b in raw])
    assert screen.screen(adj, len(DAYS) - 1, CFG)["rows"][0]["ticker"] == "LEAD"
    before = screen.adjust_splits(p, splits, 49)                       # the split is not known yet on session 49
    np.testing.assert_array_equal(before.c, p.c)
    assert screen.split_factor(splits, "LEAD", DAYS[49], DAYS[60]) == 0.25
    assert screen.split_factor(splits, "LEAD", DAYS[50], DAYS[60]) == 1.0 and screen.split_factor(splits, "GOOD", DAYS[0], DAYS[60]) == 1.0


def test_bad_rows_are_dropped_not_repaired():
    rows = {DAYS[0]: [{"T": "A", "o": 1, "h": 2, "l": 0.5, "c": 1.5, "v": 10}, {"T": "B", "o": 1, "h": 0.9, "l": 0.5, "c": 1, "v": 10},
                      {"T": "C", "o": 1, "h": 2, "l": 0.5, "c": float("nan"), "v": 10}, {"T": "D", "o": 1, "h": 2, "l": 0.5, "c": 1, "v": 0}]}
    p = screen.panel_from_rows(rows)
    assert np.isfinite(p.c[0]).tolist() == [True, False, False, False]
