"""CARRY-PORTFOLIO v1 engine draft: trade dating, measurement rule, expiry gaps, signals (synthetic data only)."""
import json
from datetime import datetime, timezone

from src.research import carry_portfolio as C
from src.research import trend_portfolio as T


def _ts(y, m, d, h):
    return int(datetime(y, m, d, h, tzinfo=timezone.utc).timestamp())


def test_trade_date_of_futures_session_opening_the_evening_before():
    assert C.trade_date(_ts(2022, 10, 31, 22)) == 20221101     # CME session for Tue 2022-11-01
    assert C.trade_date(_ts(2022, 10, 31, 0)) == 20221031      # grains open 19:00 Chicago the evening before
    assert C.trade_date(_ts(1991, 1, 1, 23)) == 19910102       # first ZF2 bar in the raw pages


def test_load_page_drops_bars_after_the_cutoff(tmp_path):
    p = tmp_path / "CME_MINI_ES1_p1.json"
    p.write_text(json.dumps({"bars": {"t": [_ts(2022, 10, 27, 22), _ts(2022, 10, 30, 22), _ts(2022, 10, 31, 22)],
                                      "c": [1.0, 2.0, 3.0]}}))
    assert C.load_page(p) == {20221028: 1.0, 20221031: 2.0}
    pairs = C.load_raw_dir(tmp_path)
    assert list(pairs) == ["ES"] and 1 in pairs["ES"]


def test_raw_file_names_parse_to_roots():
    for name, root, k in [("CME_MINI_ES1_p1", "ES", "1"), ("CBOT_MINI_YM2_p1", "YM", "2"), ("CME_6E1_p1", "6E", "1"),
                          ("CBOT_ZT2_p1", "ZT", "2"), ("NYMEX_CL1_p1", "CL", "1"), ("CME_MINI_RTY1_p1", "RTY", "1")]:
        m = C._NAME.match(name)
        assert m and m["root"] == root and m["k"] == k, name


def test_measurement_day_skips_identical_and_missing_closes():
    f1 = {20200125: 10.0, 20200128: 10.0, 20200129: 11.0, 20200130: 12.0, 20200131: 13.0}
    f2 = {20200125: 9.0, 20200128: 9.5, 20200129: 11.0, 20200130: 12.0}          # 01-31 missing, 01-29/30 identical
    assert C.measurement_day(f1, f2, 202001, window=5) == 20200128
    assert C.measurement_day(f1, f2, 202001, window=3) is None


def test_expiry_gaps_follow_the_tradingview_roll_calendar():
    assert all(C.expiry_gap("ES", 2020 * 100 + mo) == 3 for mo in range(1, 13))
    assert all(C.expiry_gap("CL", 2020 * 100 + mo) == 1 for mo in range(1, 13))
    gc = [C.expiry_gap("GC", 202000 + mo) for mo in range(1, 13)]
    assert gc == [2, 2, 2, 2, 4, 4, 2, 2, 2, 2, 2, 2]       # Q -> Z (Aug -> Dec) is front from the May roll to Jul
    zs = [C.expiry_gap("ZS", 202000 + mo) for mo in range(1, 13)]
    assert zs[6] == 2 and zs[4] == 4                         # Jul: X -> F; May: N -> X


def test_carry_sign_and_annualisation():
    assert C.carry_value(102.0, 100.0, 3) == (2 / 100) * 4    # backwardation: positive carry
    assert C.carry_value(98.0, 100.0, 1) < 0
    assert C.carry_value(1.0, 0.0, 1) is None and C.carry_value(1.0, -5.0, 1) is None


def _engine_data(syms, months):
    return {s: {ym: {"me": 100.0, "ex": 100.0 + i, "sd": 1.0, "rl": 0, "nd": 20} for i, ym in enumerate(months)}
            for s in syms}


def test_signals_use_the_previous_month_and_rank_cross_sectionally():
    months = T._months(202001, 202003)
    syms = ["CL1!", "GC1!", "ZN1!", "6E1!", "ES1!", "ZC1!"]
    data = _engine_data(syms, months)
    carry = {"CL": 0.30, "GC": -0.05, "ZN": 0.02, "6E": -0.20, "ES": 0.10, "ZC": -0.01}
    cmap = {r: {201912: {"d": 20191231, "carry": c, "m": 1}} for r, c in carry.items()}
    sig = C.signals(data, cmap, months, c2_mode="pooled_thirds")
    assert sig["C1"][202001] == {"CL1!": 1.0, "GC1!": -1.0, "ZN1!": 1.0, "6E1!": -1.0, "ES1!": 1.0, "ZC1!": -1.0}
    assert sig["C2"][202001] == {"CL1!": 1.0, "ES1!": 1.0, "6E1!": -1.0, "GC1!": -1.0}
    assert sig["C1"][202002] == {} and sig["C2"][202002] == {}         # no January measurement -> no February signal


def test_evaluate_runs_on_the_frozen_engine():
    months = T._months(201001, 201212)
    syms = ["CL1!", "GC1!", "ZN1!"]
    data = {s: {ym: {"me": 100.0, "ex": 100.0 + (i if s == "CL1!" else -i) * 0.5, "sd": 1.0, "rl": 0, "nd": 20}
                for i, ym in enumerate(T._months(200912, 201301))} for s in syms}
    cmap = {"CL": {}, "GC": {}, "ZN": {}}
    for ym in T._months(200912, 201211):
        cmap["CL"][ym] = {"d": ym * 100 + 28, "carry": 0.1, "m": 1}
        cmap["GC"][ym] = {"d": ym * 100 + 28, "carry": -0.1, "m": 2}
        cmap["ZN"][ym] = {"d": ym * 100 + 28, "carry": 0.0, "m": 3}
    out = C.evaluate(data, cmap, 201001, 201212, n_twins=50)
    c1 = out["trials"]["C1"]
    assert c1["net"]["sharpe"] is not None and c1["net"]["sharpe"] > 0      # long the riser, short the faller
    assert 0 < c1["p_holm"] <= 1 and out["best_trial"] in C.TRIALS


def test_within_class_rank_weights_follow_the_paper():
    cur = {"CL1!": 0.30, "NG1!": -0.10, "GC1!": -0.05, "SI1!": 0.02, "HG1!": 0.01, "ES1!": 0.10}
    w = C._within_class_ranks(cur)
    assert w["CL1!"] == 1.0 and w["NG1!"] == -1.0                 # energy: two markets -> +-1
    assert w["SI1!"] > 0 > w["GC1!"] and "HG1!" not in w            # metals: middle rank gets zero weight
    assert abs(sum(abs(w[s]) for s in ("GC1!", "SI1!")) / 3 - 1.0) < 1e-12
    assert "ES1!" not in w                                          # a class with one market is skipped


def test_c2_mode_switch():
    months = T._months(202001, 202001)
    syms = ["CL1!", "NG1!", "GC1!", "SI1!"]
    data = _engine_data(syms, months)
    cmap = {r: {201912: {"d": 20191231, "carry": c, "m": 1}} for r, c in
            {"CL": 0.3, "NG": 0.2, "GC": -0.1, "SI": -0.2}.items()}
    pooled = C.signals(data, cmap, months, c2_mode="pooled_thirds")["C2"][202001]
    within = C.signals(data, cmap, months)["C2"][202001]                 # D7 default
    assert pooled == {"CL1!": 1.0, "SI1!": -1.0}
    assert within == {"CL1!": 1.0, "NG1!": -1.0, "GC1!": 1.0, "SI1!": -1.0}


def test_zc_roll_rule_switches_in_2000():
    # 1990s: TradingView rolled ZC in the contract month -> in August the front is Sep, then Dec: m = 3
    assert C.expiry_gap("ZC", 199508) == 3
    # March 1995 (roll month, roll done): front May, then Jul
    assert C.expiry_gap("ZC", 199503) == 2
    # from 2000: rolls Feb/Apr/Jun/Aug/Nov; in March the front is May (next roll April), then Jul
    assert C.expiry_gap("ZC", 200503) == 2
    # September 2005: next roll Nov -> front Dec, then Mar: m = 3
    assert C.expiry_gap("ZC", 200509) == 3
    assert C.calendar("ZC", 199912)[1] == (3, 5, 7, 9, 12) and C.calendar("ZC", 200001)[1] == (2, 4, 6, 8, 11)


def test_rolls_detected_and_back_adjusted_additively():
    # CL rolls every month. Front trades 100, 101, 102 then expires; next contract 106 -> 107, 108 (roll on Jan 6)
    f1 = {20200101: 100.0, 20200102: 101.0, 20200103: 102.0, 20200106: 107.0, 20200107: 108.0}
    f2 = {20200101: 103.0, 20200102: 104.0, 20200103: 106.0, 20200106: 110.0, 20200107: 111.0}
    v1 = {20200101: 50.0, 20200102: 40.0, 20200103: 20.0, 20200106: 900.0, 20200107: 950.0}
    v2 = {20200101: 700.0, 20200102: 800.0, 20200103: 850.0, 20200106: 60.0, 20200107: 70.0}
    rolls = C.detect_rolls(f1, f2, v1, v2, "CL")
    assert rolls == [20200106]
    adj = C.back_adjusted(f1, f2, rolls)
    assert [a for _, a, _ in adj] == [104.0, 105.0, 106.0, 107.0, 108.0]   # history shifted by 106 - 102
    assert [r for _, _, r in adj] == [100.0, 101.0, 102.0, 107.0, 108.0]


def test_no_roll_outside_the_roll_calendar():
    f1 = {20200203: 1.0, 20200204: 1.0}
    v1 = {20200203: 1.0, 20200204: 100.0}
    v2 = {20200203: 100.0, 20200204: 1.0}
    assert C.detect_rolls(f1, f1, v1, v2, "ES") == []        # ES rolls only in Mar/Jun/Sep/Dec
    assert C.detect_rolls(f1, f1, v1, v2, "CL") == [20200204]
