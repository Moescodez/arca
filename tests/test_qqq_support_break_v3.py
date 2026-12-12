"""QQQ-SUPPORT-BREAK-v3 against the frozen v1/v2-TV module: synthetic data only.

Every audit fix to v3 must name the functions it changes in ALLOWED_TO_DIFFER (with the audit item). All other
top-level code must stay AST-identical to the frozen module, and the frozen module must keep its pinned hash.
"""
import ast
import hashlib
import random
from pathlib import Path

import pytest

from src.research import qqq_support_break as V2
from src.research import qqq_support_break_v3 as V3

ROOT = Path(__file__).resolve().parents[1]
FROZEN_SHA = "76394cd2885be2fa86bcae549eaea7ac9aad25af054c9b60926cfbccb3f270ed"   # SPEC_v2_TV.json
ALLOWED_TO_DIFFER = {
    "outcome": "audit item 1: outcome window t+1..t+24; the touch bar is never its own break or reject",
    "level_schedule": "audit item 5: an INTRA swing low is a level only from the bar after its confirming bar",
    "entry_trade": "audit item 19: SWING/POSITION horizon counts from the signal bar (70/40 bars from entry)",
    "twins": "audit item 19: twins use the same horizon as the trades",
}


def _top_level(path):
    tree = ast.parse(path.read_text())
    out = {}
    for i, node in enumerate(tree.body):
        if i == 0 and isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            continue                                                       # module docstring
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            key = node.name
        elif isinstance(node, ast.Assign):
            key = ",".join(ast.unparse(t) for t in node.targets)
        else:
            key = f"_stmt_{ast.unparse(node)}"
        out[key] = ast.dump(node)
    return out


def test_frozen_module_is_untouched():
    assert hashlib.sha256((ROOT / "src/research/qqq_support_break.py").read_bytes()).hexdigest() == FROZEN_SHA


def test_only_listed_code_differs_from_frozen():
    old, new = _top_level(ROOT / "src/research/qqq_support_break.py"), _top_level(ROOT / "src/research/qqq_support_break_v3.py")
    allowed = set(ALLOWED_TO_DIFFER) | {"STUDY_ID"}
    assert set(old) - allowed == set(new) - allowed
    changed = {k for k in set(old) & set(new) if old[k] != new[k]}
    assert changed <= allowed, f"unlisted changes: {sorted(changed - allowed)}"
    assert V3.STUDY_ID == "QQQ-SUPPORT-BREAK-v3" and V2.STUDY_ID == "QQQ-SUPPORT-BREAK-v1"


def _walk(seed, n_sess=6, per=78):
    rng, px, rows = random.Random(seed), 100.0, []
    for i in range(n_sess * per):
        o = px
        c = max(1.0, o + rng.gauss(0, 0.4))
        h, l = max(o, c) + abs(rng.gauss(0, 0.2)), min(o, c) - abs(rng.gauss(0, 0.2))
        rows.append({"session": f"S{i // per}", "date": f"2026-03-{2 + i // per:02d}", "minute": 570 + 5 * (i % per),
                     "end_utc": (i + 1) * 300_000, "open": o, "high": h, "low": l, "close": c, "volume": 100 + i % 7})
        px = c
    return rows


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_levels_and_entries_match_frozen(seed):
    b = _walk(seed)
    atr = V2.atr14(b)
    lv2, lv3 = V2.level_schedule("INTRA", b, [], []), V3.level_schedule("INTRA", b, [], [])
    if "level_schedule" not in ALLOWED_TO_DIFFER:
        assert lv2 == lv3
    breaks = [x for x in V2.touches("INTRA", b, lv2, atr) if x["break"] == "BREAK"]
    assert breaks
    for e in breaks:                                    # item 19 changes SWING/POSITION only; INTRA is identical
        args = (b, e["break_index"], e["L"], e["atr"], e["next_support"])
        assert V2.entry_trade("INTRA", *args) == V3.entry_trade("INTRA", *args)
    pools = V2.twin_pools("INTRA", b, atr)
    for e in breaks[:5]:
        args = (b, atr, e["break_index"], 0.5, 2.0)
        assert V2.twins("INTRA", *args, random.Random(7), pools) == V3.twins("INTRA", *args, random.Random(7), pools)


# ---- audit item 1: the touch bar is never its own outcome ----

def _bars(rows):
    return [{"session": "S", "date": "2026-03-02", "minute": 570 + 5 * i, "end_utc": (i + 1) * 300_000,
             "open": o, "high": h, "low": l, "close": c, "volume": 100} for i, (o, h, l, c) in enumerate(rows)]


WARM = [(105, 105.5, 104.5, 105)] * 20                                          # touch at index 20, ATR 1, L = 100


def _event(mod, rows):
    b = _bars(rows)
    ev = mod.touches("INTRA", b, [[("TEST", 100.0)] for _ in b], [1.0] * len(b))
    return [x for x in ev if x["level"] == "TEST"][0]


def test_touch_bar_that_closes_through_is_not_its_own_break():
    rows = WARM + [(105, 105, 99.5, 99.6)] + [(99.6, 101.6, 99.6, 101.5)] + [(101.5, 101.6, 101.4, 101.5)] * 30
    v2, v3 = _event(V2, rows), _event(V3, rows)
    assert v2["break"] == "BREAK" and v2["touch_to_break_bars"] == 0                      # the defect
    assert v3["break"] == "REJECT" and v3["rearm_index"] == 21                            # judged on bar t+1


def test_break_on_the_bar_after_a_through_close_counts_from_t_plus_1():
    rows = WARM + [(105, 105, 99.5, 99.6), (99.6, 99.7, 99.3, 99.4)] + [(99.4, 99.5, 99.3, 99.4)] * 30
    v3 = _event(V3, rows)
    assert v3["break"] == "BREAK" and v3["break_index"] == 21 and v3["touch_to_break_bars"] == 1
    assert v3["touch_to_break_minutes"] == 5


def test_touch_bar_that_closes_high_is_not_its_own_reject():
    rows = WARM + [(105, 105, 100.05, 101.2)] + [(101.2, 101.3, 99.0, 99.2)] + [(99.2, 99.3, 99.1, 99.2)] * 30
    v2, v3 = _event(V2, rows), _event(V3, rows)
    assert v2["break"] == "REJECT" and v2["rearm_index"] == 20
    assert v3["break"] == "BREAK" and v3["break_index"] == 21


def test_window_is_the_24_bars_after_the_touch():
    flat = (100.2, 100.3, 100.1, 100.2)                                             # neither break nor reject
    late = (100.2, 100.3, 99.5, 99.6)
    hit = _event(V3, WARM + [(105, 105, 100.05, 100.5)] + [flat] * 23 + [late] + [flat] * 5)   # bar t+24
    miss = _event(V3, WARM + [(105, 105, 100.05, 100.5)] + [flat] * 24 + [late] + [flat] * 5)  # bar t+25
    assert hit["break"] == "BREAK" and hit["touch_to_break_bars"] == 24
    assert miss["break"] == "NONE"


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_no_break_or_reject_on_the_touch_bar_in_random_walks(seed):
    b = _walk(seed)
    atr = V3.atr14(b)
    ev = V3.touches("INTRA", b, V3.level_schedule("INTRA", b, [], []), atr)
    assert ev and all(e.get("touch_to_break_bars", 1) >= 1 for e in ev)
    assert all(e.get("rearm_index", e["touch_index"] + 1) > e["touch_index"] for e in ev)


# ---- audit item 5: a swing low is not a level on the bar that confirms it ----

def test_swing_low_is_not_a_level_on_its_confirming_bar():
    lows = [105, 104, 103, 102, 101, 100, 101, 102, 103, 104, 100.05, 103, 103]     # pivot at 5, confirmed by bar 10
    b = _bars([(l + 0.5, l + 1, l, l + 0.5) for l in lows])
    v2, v3 = V2.level_schedule("INTRA", b, [], []), V3.level_schedule("INTRA", b, [], [])
    swing = lambda lv: [p for n, p in lv if n == "SESSION_SWING_LOW"]
    assert swing(v2[10]) == [100] and swing(v3[10]) == []                         # v2: the defect
    assert swing(v3[11]) == [100] and all(swing(v3[i]) == [] for i in range(11))


def test_confirming_bar_touch_is_no_longer_an_event():
    lows = [105, 104, 103, 102, 101, 100, 101, 102, 103, 104, 100.05] + [101.5] * 30
    b = _bars([(l + 0.5, l + 1, l, l + 0.5) for l in lows])
    atr = [1.0] * len(b)
    sw = lambda mod: [e for e in mod.touches("INTRA", b, mod.level_schedule("INTRA", b, [], []), atr)
                      if e["level"] == "SESSION_SWING_LOW"]
    assert [e["touch_index"] for e in sw(V2)] == [10] and sw(V3) == []


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_intraday_levels_are_the_frozen_ones_one_bar_later_for_swing_lows(seed):
    b = _walk(seed)
    v2, v3 = V2.level_schedule("INTRA", b, [], []), V3.level_schedule("INTRA", b, [], [])
    shifted = 0
    for j in range(len(b)):
        other = lambda lv: [x for x in lv if x[0] != "SESSION_SWING_LOW"]
        swing = lambda lv: [x for x in lv if x[0] == "SESSION_SWING_LOW"]
        assert other(v3[j]) == other(v2[j])
        expect = swing(v2[j - 1]) if j > 0 and b[j - 1]["session"] == b[j]["session"] else []
        assert swing(v3[j]) == expect
        shifted += swing(v3[j]) != swing(v2[j])
    assert shifted > 0


# ---- audit item 19: SWING/POSITION trades and twins hold the window's 70/40 bars, not 71/41 ----

def _drift(n):
    """Bars that never reach a stop or target; each close identifies its bar index."""
    return [{"session": f"D{i}", "date": "2025-01-02", "minute": 0, "end_utc": (i + 1) * 3_600_000,
             "open": 100.0, "high": 100.2, "low": 99.8, "close": 100.0 - i * 1e-4, "volume": 100} for i in range(n)]


def _exit_bar(close):
    return round((100.0 - close) / 1e-4)


@pytest.mark.parametrize("fam,h", [("SWING", 70), ("POSITION", 40)])
def test_trade_time_exit_is_the_last_bar_of_the_window(fam, h):
    b, sig = _drift(200), 10
    t2 = V2.entry_trade(fam, b, sig, 100.0, 1.0, 90.0)                     # stop 100.5, target 90: neither hit
    t3 = V3.entry_trade(fam, b, sig, 100.0, 1.0, 90.0)
    assert t2["reason"] == t3["reason"] == "TIME"
    assert _exit_bar(t2["exit"]) == sig + h + 1                             # v2: one bar beyond the window
    assert _exit_bar(t3["exit"]) == sig + h == V3._horizon_last(fam, b, sig)
    assert _exit_bar(t3["exit"]) - (sig + 1) + 1 == h                       # h bars held from entry


@pytest.mark.parametrize("fam,h", [("SWING", 70), ("POSITION", 40)])
def test_twins_use_the_same_horizon_as_trades(fam, h):
    b, i = _drift(200), 20
    atr = [1.0] * len(b)
    pools = {V3._group(fam, b[i]): [i]}                                     # the twin draw is forced to bar i
    o, st = b[i + 1]["open"], b[i + 1]["open"] + 0.5
    r = lambda last: ((o - b[last]["close"]) - 2 * V3.SLIP) / (st - o)
    assert V2.twins(fam, b, atr, i, 0.5, 20.0, random.Random(1), pools)[0] == pytest.approx(r(i + h + 1))
    assert V3.twins(fam, b, atr, i, 0.5, 20.0, random.Random(1), pools) == pytest.approx([r(i + h)] * V3.TWINS)


def test_horizon_clamps_at_the_end_of_data():
    b = _drift(50)
    t3 = V3.entry_trade("SWING", b, 30, 100.0, 1.0, 90.0)
    assert t3["reason"] == "TIME" and _exit_bar(t3["exit"]) == 49
