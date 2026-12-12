"""QQQ-LEVEL-ATLAS code v2 against the detector pinned by AMENDMENT-2: synthetic data only.

Every audit fix to level_atlas_v2.py must name the definitions it changes in ALLOWED_TO_DIFFER (with the audit item).
All other top-level code must stay AST-identical to level_atlas.py, which must keep its pinned hash.
"""
import ast
import hashlib
import random
from pathlib import Path

import pytest

from src.research import level_atlas as V1
from src.research import level_atlas_v2 as V2

ROOT = Path(__file__).resolve().parents[1]
FROZEN_SHA = "14f857189be60640b80609b0247e920067ff4408c26adf69e823cfb7470ee2bf"   # AMENDMENT-2 detector_sha256
ALLOWED_TO_DIFFER = {
    "lifecycle": "audit items 2 and 14: only an approach open at the break is BROKE; the first approach needs price away first",
    "Zone": "audit item 3: retired_utc field (and in to_dict)",
    "detect_zones": "audit item 3: records retired_utc and a RETIRED timeline event for STALE; item 4: session_counts "
                    "(STALE clock); item 13: rejections within 0.25 ATR of each other; item 15: broken candidates retire; "
                    "seam pivots (extra_pivots)",
    "session_clock": "audit item 4: 4h exchange sessions per bar, early closes included; 1W one per weekly bar",
    "active_at": "audit item 3: excludes zones retired by time t",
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


def test_frozen_detector_is_untouched():
    assert hashlib.sha256((ROOT / "src/research/level_atlas.py").read_bytes()).hexdigest() == FROZEN_SHA


def test_only_listed_code_differs_from_frozen():
    old, new = _top_level(ROOT / "src/research/level_atlas.py"), _top_level(ROOT / "src/research/level_atlas_v2.py")
    allowed = set(ALLOWED_TO_DIFFER)
    assert set(old) - allowed == set(new) - allowed
    changed = {k for k in set(old) & set(new) if old[k] != new[k]}
    assert changed <= allowed, f"unlisted changes: {sorted(changed - allowed)}"


# ---- synthetic market: a 5m random walk, aggregated to 4h bars (48 x 5m) ----

def market(seed, n4h=260):
    rng, px, b5 = random.Random(seed), 100.0, []
    for i in range(n4h * 48):
        o = px
        c = max(1.0, o + rng.gauss(0, 0.12))
        b5.append({"session": f"S{i // 78}", "date": f"D{i // 78:04d}", "minute": 570 + 5 * (i % 78), "end_utc": (i + 1) * 300_000,
                   "open": o, "high": max(o, c) + abs(rng.gauss(0, 0.05)), "low": min(o, c) - abs(rng.gauss(0, 0.05)), "close": c,
                   "volume": 100.0})
        px = c
    b4 = []
    for k in range(n4h):
        g = b5[k * 48:(k + 1) * 48]
        b4.append({"session": "ALL", "date": g[-1]["date"], "minute": -1, "end_utc": g[-1]["end_utc"], "open": g[0]["open"],
                   "high": max(x["high"] for x in g), "low": min(x["low"] for x in g), "close": g[-1]["close"], "volume": 100.0 * 48})
    return b4, b5


def _run(mod, seed):
    b4, b5 = market(seed)
    zones, tl = mod.detect_zones(b4, "4h")
    atr = mod.atr14(b4)
    htf_atr = {b["end_utc"]: a for b, a in zip(b4, atr) if a}
    lcs = [mod.lifecycle(z, zones, b5, htf_atr) for z in zones]
    probes = [b4[i]["end_utc"] for i in range(0, len(b4), 13)]
    act = [[z.zid for z in mod.active_at(zones, t)] for t in probes]
    return zones, tl, lcs, act


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_synthetic_market_exercises_the_atlas(seed):
    zones, tl, lcs, _ = _run(V1, seed)
    assert sum(z.state != "CANDIDATE" for z in zones) >= 3 and any(z.breaks for z in zones)
    assert any(lc["approaches"] for lc in lcs)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_matches_frozen_detector_where_unchanged(seed):
    z1, t1, l1, a1 = _run(V1, seed)
    z2, t2, l2, a2 = _run(V2, seed)
    if not {"detect_zones", "Zone"} & set(ALLOWED_TO_DIFFER):
        assert [z.to_dict() for z in z1] == [z.to_dict() for z in z2] and t1 == t2
    if not {"lifecycle", "detect_zones", "Zone", "active_at"} & set(ALLOWED_TO_DIFFER):
        assert l1 == l2
    if not {"active_at", "detect_zones", "Zone"} & set(ALLOWED_TO_DIFFER):
        assert a1 == a2


# ---- audit item 2: an approach that ended before the break is not relabelled BROKE ----

def flat(n, p=100.0):
    return [(p, p + 0.5, p - 0.5, p)] * n


def bars4h(rows):
    return [{"session": "ALL", "date": f"2025-{1 + i // 40:02d}-{1 + (i // 2) % 20:02d}", "minute": -1, "end_utc": (i + 1) * 4 * 3600_000,
             "open": o, "high": h, "low": l, "close": c, "volume": 100.0} for i, (o, h, l, c) in enumerate(rows)]


def resistance_then_break():
    """ACTIVE resistance [103, 103.1] from swing highs at bars 20 and 32, broken upward at bar 43 (frozen test fixture)."""
    rows = flat(20) + [(100, 103, 99.6, 100)] + flat(11) + [(100, 103.1, 99.6, 100)] + flat(10)
    rows += [(100, 105, 100, 104.8)] + [(104.8, 105, 104.5, 104.9)] * 3
    return bars4h(rows)


def _zone(mod, b):
    zones, _ = mod.detect_zones(b, "4h")
    return zones, [x for x in zones if x.state != "CANDIDATE" and x.origin == "RESISTANCE"][0]


def _b5(rows):
    return [{"session": "S", "date": "2025-02-01", "minute": 600, "end_utc": t, "open": o, "high": h, "low": l, "close": c, "volume": 1}
            for t, o, h, l, c in rows]


def test_ended_approach_stays_rejected_when_a_later_gap_breaks_the_level():
    b = resistance_then_break()
    zones, z = _zone(V2, b)
    t = z.breaks[0]["end_utc"]
    b5 = _b5([(t - 1_200_000, 102.2, 102.4, 101.9, 102.2),   # 0.6 below the zone: away (item 14)
              (t - 900_000, 102.4, 103.05, 102.3, 102.9),     # enters the zone: approach
              (t - 600_000, 102.4, 102.4, 102.2, 102.3),      # high 0.6 below the bottom (>= 0.5 ATR, ATR 1): approach over
              (t - 300_000, 104.9, 105.0, 104.7, 104.8)])     # gaps over the zone without entering it
    for mod, want in ((V1, "BROKE"), (V2, "REJECTED")):        # v1 shows the defect
        lc = mod.lifecycle(z, zones, b5, {z.active_from_utc: 1.0})
        assert [a["outcome"] for a in lc["approaches"]] == [want], mod.__name__
        assert lc["break"] is not None


def test_approach_open_at_the_break_is_still_broke():
    b = resistance_then_break()
    zones, z = _zone(V2, b)
    t = z.breaks[0]["end_utc"]
    b5 = _b5([(t - 600_000, 102, 102.5, 101.9, 102.4), (t - 300_000, 102.4, 103.2, 102.3, 103.15),   # still inside at the break
              (t + 300_000, 104.8, 104.9, 104.5, 104.6)])
    lc = V2.lifecycle(z, zones, b5, {z.active_from_utc: 1.0})
    assert [a["outcome"] for a in lc["approaches"]] == ["BROKE"]


# Item 13 changes zones wherever v1 chained a zone wider than 0.25 ATR, so v1-vs-v2 comparisons of items 2, 3 and 14 use
# synthetic markets where it does not bind (checked by _item_13_neutral).
NEUTRAL_SEEDS = [5, 6, 8]


def _item_13_neutral(seed):
    b4, _ = market(seed)
    atr = V1.atr14(b4)
    return all(z.top - z.bottom <= V1.TOL_ATR * max(atr[i] for i, _, _ in z.rejections) + 1e-12 for z in V1.detect_zones(b4, "4h")[0])


def test_neutral_seeds_are_neutral_and_exercise_the_atlas():
    for seed in NEUTRAL_SEEDS:
        assert _item_13_neutral(seed)
        zones, _, lcs, _ = _run(V2, seed)
        assert sum(z.state != "CANDIDATE" for z in zones) >= 3 and any(z.breaks for z in zones)
        assert any(lc["approaches"] for lc in lcs)
    assert not all(_item_13_neutral(s) for s in (1, 2, 3))                 # item 13 does bind on ordinary markets


@pytest.mark.parametrize("seed", NEUTRAL_SEEDS)
def test_items_2_and_14_only_change_approaches(seed):
    """On the same zones (v2's: items 13 and 15 change zones), breaks, retests and runs are unchanged; v2's approaches are
    v1's, minus at most v1's first (item 14); a v2 BROKE is always a v1 BROKE (item 2 only turns BROKE into REJECTED).
    v1's lifecycle uses v1's active_at for the next level, so zones retired STALE are left out of this comparison."""
    b4, b5 = market(seed)
    zones, _ = V2.detect_zones(b4, "4h")
    htf_atr = {b["end_utc"]: a for b, a in zip(b4, V2.atr14(b4)) if a}
    if any(z.retired_reason == "STALE" for z in zones):
        zones_cmp = [z for z in zones if z.retired_reason != "STALE"]
    else:
        zones_cmp = zones
    l1 = [V1.lifecycle(z, zones_cmp, b5, htf_atr) for z in zones_cmp]
    l2 = [V2.lifecycle(z, zones_cmp, b5, htf_atr) for z in zones_cmp]
    assert any(lc["approaches"] for lc in l2) and any(lc["break"] for lc in l2)
    for a, b in zip(l1, l2):
        assert {k: v for k, v in a.items() if k != "approaches"} == {k: v for k, v in b.items() if k != "approaches"}
        s1, s2 = [x["start_index"] for x in a["approaches"]], [x["start_index"] for x in b["approaches"]]
        assert s2 == s1 or s2 == s1[1:]
        by1 = {x["start_index"]: x["outcome"] for x in a["approaches"]}
        assert all(x["outcome"] == "REJECTED" or by1[x["start_index"]] == "BROKE" for x in b["approaches"])


# ---- audit item 3: a STALE zone stops being active when it retires ----

def stale_market(untouched_days=125, per_day=2):
    """ACTIVE support [97, 97.1] from swing lows at bars 20 and 32, then price far above it for `untouched_days` dates."""
    rows = flat(20) + [(100, 100.4, 97, 100)] + flat(11) + [(100, 100.4, 97.1, 100)] + flat(10)
    rows += [(110, 110.5, 109.5, 110)] * (untouched_days * per_day)
    b = []
    for i, (o, h, l, c) in enumerate(rows):
        b.append({"session": "ALL", "date": f"D{i // per_day:04d}", "minute": -1, "end_utc": (i + 1) * 4 * 3600_000,
                  "open": o, "high": h, "low": l, "close": c, "volume": 100.0})
    return b


def _support(zones):
    return [z for z in zones if z.origin == "SUPPORT" and z.active_from is not None][0]


def test_stale_retirement_is_timed_and_ends_activity():
    b = stale_market()
    zones, tl = V2.detect_zones(b, "4h")
    z = _support(zones)
    assert z.state == "RETIRED" and z.retired_reason == "STALE" and z.retired_utc is not None
    i = next(k for k, x in enumerate(b) if x["end_utc"] == z.retired_utc)
    assert {"t": z.retired_utc, "event": "RETIRED", "zid": z.zid, "reason": "STALE"} in tl
    assert z in V2.active_at(zones, b[i - 1]["end_utc"]) and z not in V2.active_at(zones, z.retired_utc)
    z1 = _support(V1.detect_zones(stale_market(), "4h")[0])
    assert z1.state == "RETIRED" and z1 in V1.active_at([z1], b[-1]["end_utc"])          # v1: the defect


def test_stale_zone_is_not_the_next_level_after_it_retires():
    zones, _ = V2.detect_zones(stale_market(), "4h")
    z = _support(zones)
    late = z.retired_utc + 1
    assert all(o.zid != z.zid for o in V2.active_at(zones, late))


def test_broken_back_retirement_is_timed_too():
    rows = flat(20) + [(100, 103, 99.6, 100)] + flat(11) + [(100, 103.1, 99.6, 100)] + flat(10)
    rows += [(100, 105, 100, 104.8)] + [(104.8, 105, 104.5, 104.9)] * 3 + [(104.9, 104.9, 102, 102.2)] + flat(3, 102.2)
    zones, _ = V2.detect_zones(bars4h(rows), "4h")
    z = [x for x in zones if x.origin == "RESISTANCE" and x.active_from is not None][0]
    assert z.retired_reason == "BROKEN_BACK" and z.retired_utc == z.breaks[1]["end_utc"]


@pytest.mark.parametrize("seed", NEUTRAL_SEEDS)
def test_every_retirement_is_timed(seed):
    """Item 3 (with items 13 and 15 changing zones, v1 is no longer a reference): every retired zone has retired_utc,
    matching a RETIRED event (STALE, CANDIDATE_BROKEN) or its second BREAK (BROKEN_BACK); live zones have none."""
    zones, tl, _, _ = _run(V2, seed)
    assert any(z.retired_reason == "CANDIDATE_BROKEN" for z in zones)
    for z in zones:
        if z.state != "RETIRED":
            assert z.retired_utc is None and z.retired_reason is None
        elif z.retired_reason == "BROKEN_BACK":
            assert len(z.breaks) == 2 and z.retired_utc == z.breaks[1]["end_utc"]
        else:
            assert {"t": z.retired_utc, "event": "RETIRED", "zid": z.zid, "reason": z.retired_reason} in tl


# ---- audit item 14: the first approach needs price to have been away first ----

def test_first_bar_inside_after_activation_is_not_an_approach():
    b = resistance_then_break()
    zones, z = _zone(V2, b)
    t = z.breaks[0]["end_utc"]
    b5 = _b5([(t - 900_000, 103.0, 103.05, 102.95, 103.0),    # already inside the zone when it is active: not an approach
              (t - 600_000, 103.0, 103.05, 102.8, 102.9),     # still near (high inside)
              (t - 300_000, 102.9, 102.95, 102.6, 102.7)])    # 0.05 below the bottom: not yet 0.5 away
    assert [a["start_index"] for a in V1.lifecycle(z, zones, b5, {z.active_from_utc: 1.0})["approaches"]] == [0]   # v1: the defect
    assert V2.lifecycle(z, zones, b5, {z.active_from_utc: 1.0})["approaches"] == []


def test_first_approach_counts_after_price_was_away():
    b = resistance_then_break()
    zones, z = _zone(V2, b)
    t = z.breaks[0]["end_utc"]
    b5 = _b5([(t - 1_200_000, 103.0, 103.05, 102.95, 103.0),  # inside at activation: ignored
              (t - 900_000, 102.4, 102.4, 102.2, 102.3),      # 0.6 below: away
              (t - 600_000, 102.3, 103.02, 102.2, 102.9),     # enters: the first approach
              (t - 300_000, 102.9, 103.1, 102.8, 103.0)])     # still inside at the break
    lc = V2.lifecycle(z, zones, b5, {z.active_from_utc: 1.0})
    assert [(a["start_index"], a["outcome"]) for a in lc["approaches"]] == [(2, "BROKE")]


# ---- audit item 13: a zone's rejections stay within 0.25 ATR of each other (owner ruling 2026-11-29) ----

def chained_highs():
    """Swing highs at 103.0, 103.2, 103.4 (bars 20, 32, 44) with ATR about 1: each is within 0.25 ATR of the last zone edge,
    but the third is 0.4 from the first."""
    rows = flat(20)
    for h in (103.0, 103.2, 103.4):
        rows += [(100, h, 99.6, 100)] + flat(11)
    return bars4h(rows + flat(10))


def test_zone_cannot_widen_by_chaining():
    b = chained_highs()
    atr = V2.atr14(b)
    assert all(0.8 < atr[i] < 1.4 for i in (20, 32, 44))
    r1 = [z for z in V1.detect_zones(b, "4h")[0] if z.origin == "RESISTANCE"]
    r2 = [z for z in V2.detect_zones(b, "4h")[0] if z.origin == "RESISTANCE"]
    assert [(z.bottom, z.top, len(z.rejections)) for z in r1] == [(103.0, 103.4, 3)]           # v1: the defect
    assert [(z.bottom, z.top, len(z.rejections)) for z in r2] == [(103.0, 103.2, 2), (103.4, 103.4, 1)]
    assert all(z.top - z.bottom <= 0.25 * min(atr[i] for i in (20, 32, 44)) for z in r2)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_every_zone_fits_its_tolerance(seed):
    b4, _ = market(seed)
    atr = V2.atr14(b4)
    for z in V2.detect_zones(b4, "4h")[0]:
        assert z.top - z.bottom <= V2.TOL_ATR * max(atr[i] for i, _, _ in z.rejections) + 1e-12


# ---- audit item 4: the weekly session clock counts sessions, not weeks ----

def weekly(n, active_rows, sessions_per_week=5):
    """Weekly bars dated on the Friday of consecutive ISO weeks from 2020-01-03, and their exchange session dates."""
    from datetime import date as _d, timedelta
    rows = flat(20) + active_rows + [(110, 110.5, 109.5, 110)] * n
    fri = [_d(2020, 1, 3) + timedelta(weeks=i) for i in range(len(rows))]
    w = [{"session": "ALL", "date": f.isoformat(), "minute": -1, "end_utc": (i + 1) * 7 * 86_400_000,
          "open": o, "high": h, "low": l, "close": c, "volume": 1.0} for i, ((o, h, l, c), f) in enumerate(zip(rows, fri))]
    days = [(f - timedelta(days=k)).isoformat() for f in fri for k in range(sessions_per_week)]
    return w, days


def weekly_support(n):
    """ACTIVE weekly support [97, 97.1] from 2/2 swing lows at bars 20 and 26, then price far above it for n weeks."""
    return weekly(n, [(100, 100.4, 97, 100)] + flat(5) + [(100, 100.4, 97.1, 100)] + flat(5))


def test_session_clock_weekly_counts_weekly_bars():
    """Owner ruling 2026-11-30 (DEFINITIONS_v2): weekly levels retire after 120 weekly bars, holidays or not."""
    w, days = weekly_support(3)
    assert V2.session_clock(w, "1W", days) == [1] * len(w)
    assert V2.session_clock(w, "1W", [d for d in days if d != w[3]["date"]]) == [1] * len(w)


def test_session_clock_four_hour_counts_refused_days_at_the_next_bar():
    b = [{"date": d} for d in ("2025-01-02", "2025-01-02", "2025-01-03", "2025-01-03", "2025-01-07", "2025-01-07")]
    days = ["2025-01-02", "2025-01-03", "2025-01-06", "2025-01-07"]                          # 01-06 refused: no bars
    assert V2.session_clock(b, "4h", days) == [1, 0, 1, 0, 2, 0]


def test_weekly_level_retires_after_120_weekly_bars():
    for weeks, retired in ((40, False), (130, True)):
        w, d = weekly_support(weeks)
        z = _support(V2.detect_zones(w, "1W", session_counts=V2.session_clock(w, "1W", d))[0])
        assert (z.state == "RETIRED") == retired
        assert _support(V2.detect_zones(w, "1W")[0]).to_dict() == z.to_dict()                # default clock is the same
        if retired:
            i = next(k for k, x in enumerate(w) if x["end_utc"] == z.retired_utc)
            assert i - (z.rejections[-1][0] + V2.PIVOT["1W"][1]) == V2.STALE_SESSIONS + 1


def test_four_hour_clock_unchanged_by_item_4():
    """With no refused days, the 4h session clock is v1's date counter."""
    b = stale_market()
    z_default = _support(V2.detect_zones(b, "4h")[0])
    counts = V2.session_clock(b, "4h", sorted({x["date"] for x in b}))
    assert counts == [1 if i == 0 or x["date"] != b[i - 1]["date"] else 0 for i, x in enumerate(b)]
    z_counts = _support(V2.detect_zones(b, "4h", session_counts=counts)[0])
    assert z_default.to_dict() == z_counts.to_dict()


# ---- audit item 15: a broken candidate retires (owner ruling 2026-11-30) ----

def candidate_broken_then_retested():
    """A single swing high at 103 (bar 20), a close at 104 (> 103 + 0.25 ATR) at bar 30, then a second swing high at 103.1
    (bar 40): v1 makes the broken candidate a level; v2 retires it and the second swing starts a new candidate."""
    rows = flat(20) + [(100, 103, 99.6, 100)] + flat(9) + [(100, 104.2, 100, 104.0)] + [(104, 104.2, 103.9, 104.0)] * 3
    rows += flat(6) + [(100, 103.1, 99.6, 100)] + flat(10)        # equal highs at 104.2: no swing high at the break
    return bars4h(rows)


def test_broken_candidate_retires_and_never_becomes_a_level():
    b = candidate_broken_then_retested()
    r1 = [z for z in V1.detect_zones(b, "4h")[0] if z.origin == "RESISTANCE"]
    zones, tl = V2.detect_zones(b, "4h")
    r2 = [z for z in zones if z.origin == "RESISTANCE"]
    assert [(z.state, len(z.rejections)) for z in r1] == [("ACTIVE", 2)]                    # v1: the defect
    assert [(z.state, z.retired_reason, len(z.rejections)) for z in r2] == [("RETIRED", "CANDIDATE_BROKEN", 1), ("CANDIDATE", None, 1)]
    assert {"t": b[30]["end_utc"], "event": "RETIRED", "zid": r2[0].zid, "reason": "CANDIDATE_BROKEN"} in tl
    assert r2[0].retired_utc == b[30]["end_utc"] and not r2[0].breaks


def test_unbroken_candidate_still_activates():
    rows = flat(20) + [(100, 103, 99.6, 100)] + flat(9) + [(100, 103.05, 100, 103.0)] * 2 + flat(8) + [(100, 103.1, 99.6, 100)] + flat(10)
    z = [z for z in V2.detect_zones(bars4h(rows), "4h")[0] if z.origin == "RESISTANCE"]
    assert [(x.state, len(x.rejections)) for x in z] == [("ACTIVE", 2)]                       # close 103.1 < 103 + 0.25 ATR


# ---- seam pivots: swings at the first bars, supplied by TradingView ----

def test_seam_pivot_joins_a_later_swing():
    """A seam swing high at index -1 (103.0, ATR 1) plus a found swing high at bar 20 (103.1) make an ACTIVE level."""
    b = bars4h(flat(20) + [(100, 103.1, 99.6, 100)] + flat(10))
    without = [z for z in V2.detect_zones(b, "4h", atr_seed=1.0)[0] if z.origin == "RESISTANCE"]
    zones, _ = V2.detect_zones(b, "4h", atr_seed=1.0, extra_pivots=[(-1, True, 103.0, 1.0)])
    r = [z for z in zones if z.origin == "RESISTANCE"]
    assert [(z.state, len(z.rejections)) for z in without] == [("CANDIDATE", 1)]
    assert [(z.state, z.bottom, z.top) for z in r] == [("ACTIVE", 103.0, 103.1)]
    assert r[0].rejections[0] == (-1, "seam before first bar", 103.0)


def test_seam_pivot_index_is_checked():
    b = bars4h(flat(30))
    for q in (-6, 5):
        with pytest.raises(ValueError):
            V2.detect_zones(b, "4h", extra_pivots=[(q, True, 101.0, 1.0)])
    V2.detect_zones(b, "4h", extra_pivots=[(-5, True, 101.0, 1.0), (4, False, 99.0, 1.0)])
