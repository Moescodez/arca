"""QQQ-LEVEL-ATLAS stage 2 comparison helpers: synthetic data only."""
import random
from zoneinfo import ZoneInfo

import pytest

from src.research import level_atlas_stage2 as S
from src.research import level_atlas_v2 as A


def test_htf_rvol_uses_same_slot_history_only():
    bars = []
    for i in range(44):
        bars.append({"start_utc": 0, "volume": 100.0 if i % 2 == 0 else 1000.0, "slot": i % 2})
    bars[-2]["volume"] = 300.0                                  # slot 0, three times its slot average
    rv = S.htf_rvol(bars, lambda b: b["slot"])
    assert rv[:40] == [None] * 40                               # 20 prior bars per slot needed
    assert rv[40] == 1.0 and rv[41] == 1.0 and rv[42] == 3.0 and rv[43] == 1.0


def test_et_slot_reads_new_york_time():
    slot = S.et_slot(ZoneInfo("America/New_York"))
    assert slot({"start_utc": 1_730_730_600_000}) == "09:30"     # 2024-11-04 14:30 UTC


def flat(n, p=100.0):
    return [(p, p + 0.5, p - 0.5, p)] * n


def bars4h(rows):
    return [{"session": "ALL", "date": f"D{i // 2:04d}", "minute": -1, "end_utc": (i + 1) * 4 * 3600_000,
             "open": o, "high": h, "low": l, "close": c, "volume": 100.0} for i, (o, h, l, c) in enumerate(rows)]


def test_touch_bars_label_breaks_and_holds_after_activation():
    rows = flat(20) + [(100, 103, 99.6, 100)] + flat(11) + [(100, 103.1, 99.6, 100)] + flat(10)
    rows += [(101, 103.05, 100.5, 102)] + flat(3) + [(100, 105, 100, 104.8)] + [(104.8, 105, 104.5, 104.9)] * 3
    b = bars4h(rows)
    z = [x for x in A.detect_zones(b, "4h")[0] if x.active_from and x.origin == "RESISTANCE"][0]
    t = S.touch_bars(z, b)
    assert [x["outcome"] for x in t] == ["HELD", "BREAK"]
    assert t[0]["index"] == 43 and t[1]["index"] == z.breaks[0]["index"]
    assert all(b[x["index"]]["end_utc"] > z.active_from_utc for x in t) and t[0]["role"] == "RESISTANCE"


def test_fingerprint_is_expressed_in_the_break_direction():
    bars5 = [{"close": 100.0}] * 4
    ind = {"rsi": [None, None, None, 70.0], "vwap": [None, None, None, 99.0], "ema200": [None, None, None, 101.0],
           "sma20": [None] * 4}
    rv = [1.0, 2.0, 3.0, 4.0]
    up = S.fingerprint(3, 1, bars5, ind, rv)
    dn = S.fingerprint(3, -1, bars5, ind, rv)
    assert up["rsi_break_dir"] == 70.0 and dn["rsi_break_dir"] == 30.0
    assert up["vwap_beyond"] is True and dn["vwap_beyond"] is False
    assert up["ema200_beyond"] is False and dn["ema200_beyond"] is True and up["sma20_beyond"] is None
    assert up["rvol_entry"] == 4.0 and up["rvol_4bar"] == 2.5 and S.direction("SUPPORT") == -1


def _b5(hl):
    return [{"high": h, "low": l, "close": (h + l) / 2} for h, l in hl]


def test_first_passage_order_and_conservative_ties():
    b = _b5([(101, 99), (103, 100), (104, 96)])
    assert S.first_passage(b, 0, 1, 103, 97) == "REACH"
    assert S.first_passage(b, 2, 1, 103, 97) == "STOP"                     # both in one bar: STOP
    assert S.first_passage(b, 0, -1, 96, 103.5) == "STOP"
    assert S.first_passage(b, 0, 1, 110, 90, horizon=2) == "NEITHER"


def test_baseline_reach_is_seeded_and_symmetric_on_a_random_walk():
    rng = random.Random(1)
    px, hl = 100.0, []
    for _ in range(20000):
        px += rng.gauss(0, 0.2)
        hl.append((px + 0.05, px - 0.05))
    b = _b5(hl)
    p1 = S.baseline_reach(b, 1, 2.0, 2.0, 2000, random.Random(7), draws=400)
    p2 = S.baseline_reach(b, 1, 2.0, 2.0, 2000, random.Random(7), draws=400)
    assert p1 == p2 and 0.3 < p1 < 0.7
    assert S.baseline_reach(b[:10], 1, 1, 1, 50, random.Random(1)) is None


def test_poisson_binomial_p():
    rng = random.Random(3)
    assert S.poisson_binomial_p(5, [0.5] * 10, rng, sims=4000) > 0.9
    assert S.poisson_binomial_p(10, [0.2] * 10, rng, sims=4000) < 0.001


def test_wilson_median_quantiles_terciles():
    p, lo, hi = S.wilson(5, 10)
    assert p == 0.5 and lo == pytest.approx(0.2366, abs=1e-3) and hi == pytest.approx(0.7634, abs=1e-3)
    assert S.wilson(0, 0) == (None, None, None)
    assert S.median([3, 1, 2]) == 2 and S.median([1, 2, 3, 4]) == 2.5 and S.median([]) is None
    assert S.quantiles([1, 2, 3, 4])["q50"] == 3
    e = S.tercile_edges([1, 2, 3, 4, 5, 6])
    assert [S.tercile(x, e) for x in (1, 3, 6)] == ["low", "mid", "high"]


def test_holm_and_small_group_refusals():
    h = S.holm({"a": 0.01, "b": 0.04, "c": None, "d": 0.03})
    assert h == {"a": 0.03, "b": 0.06, "c": None, "d": 0.06}
    assert S.mwu_p([1, 2, 3, 4], [1, 2, 3, 4, 5]) is None
    assert S.fisher_p(1, 4, 2, 9) is None
    assert S.mwu_p([10, 11, 12, 13, 14], [1, 2, 3, 4, 5]) < 0.05


def test_cluster_bootstrap_median_difference():
    rows = [(f"L{i}", True, 3.0 + 0.1 * i) for i in range(6)] + [(f"L{i}", False, 1.0 + 0.1 * i) for i in range(6)]
    r = S.cluster_boot_median_diff(rows, random.Random(5), n=500)
    assert r["diff"] == pytest.approx(2.0) and r["lo"] <= 2.0 <= r["hi"]
    assert S.cluster_boot_median_diff(rows[:3] + rows[6:], random.Random(5))["diff"] is None
