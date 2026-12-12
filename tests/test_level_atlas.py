"""QQQ-LEVEL-ATLAS: synthetic data only."""
import pytest

from src.research import level_atlas as A


def bars(rows, start_utc=0, step=4 * 3600_000):
    out = []
    for i, (o, h, l, c) in enumerate(rows):
        out.append({"session": "ALL", "date": f"2025-{1 + i // 40:02d}-{1 + (i // 2) % 20:02d}", "minute": -1,
                    "end_utc": start_utc + (i + 1) * step, "open": o, "high": h, "low": l, "close": c, "volume": 100.0})
    return out


def flat(n, p=100.0):
    return [(p, p + 0.5, p - 0.5, p)] * n


def test_pivots_strict():
    rows = flat(6) + [(100, 103, 99.5, 100)] + flat(6)
    b = bars(rows)
    assert A.pivots(b, 5, 5, True) == [6]
    assert A.pivots(b, 5, 5, False) == []


def resistance_then_break():
    # warm-up, swing high 103 at bar 20, swing high 103.1 at bar 32 (>=5 bars apart) -> ACTIVE resistance [103, 103.1]
    rows = flat(20) + [(100, 103, 99.6, 100)] + flat(11) + [(100, 103.1, 99.6, 100)] + flat(10)
    rows += [(100, 105, 100, 104.8)]                     # close 104.8 >= 103.1 + 0.25*ATR -> break up, flips to support
    rows += [(104.8, 105, 104.5, 104.9)] * 3
    return bars(rows)


def test_zone_activation_break_and_flip():
    b = resistance_then_break()
    zones, tl = A.detect_zones(b, "4h")
    act = [z for z in zones if z.state != "CANDIDATE" and z.origin == "RESISTANCE"]
    assert len(act) == 1
    z = act[0]
    assert [r[2] for r in z.rejections] == [103, 103.1] and z.top == 103.1 and z.bottom == 103
    assert z.active_from == b[37]["date"]                # confirmed 5 bars after the 2nd pivot (index 32)
    assert z.flipped and z.role == "SUPPORT" and z.breaks[0]["index"] == 43 and z.breaks[0]["direction"] == 1
    assert [e["event"] for e in tl if e["zid"] == z.zid] == ["ACTIVE", "BREAK"]
    assert A.role_at(z, b[42]["end_utc"]) == "RESISTANCE" and A.role_at(z, b[43]["end_utc"]) == "SUPPORT"


def test_no_activation_without_two_rejections_and_separation():
    rows = flat(20) + [(100, 103, 99.6, 100)] + flat(2) + [(100, 103.05, 99.6, 100)] + flat(10)   # 3 bars apart only
    zones, _ = A.detect_zones(bars(rows), "4h")
    assert all(z.state == "CANDIDATE" for z in zones)


def test_same_time_rvol():
    b5 = [{"minute": 570 + 5 * (i % 2), "volume": 100.0 if i < 40 else 300.0} for i in range(42)]
    rv = A.same_time_rvol(b5, lookback=20)
    assert rv[39] is None and rv[40] == pytest.approx(3.0) and rv[41] == pytest.approx(3.0) and rv[0] is None   # 20 prior same-minute values needed


def test_lifecycle_retest_and_run():
    b = resistance_then_break()
    zones, _ = A.detect_zones(b, "4h")
    z = [x for x in zones if x.state != "CANDIDATE" and x.origin == "RESISTANCE"][0]
    # next resistance above at 108-108.2 (made ACTIVE before the break)
    nz = A.Zone("next", "4h", "RESISTANCE", 108.2, 108.0, "RESISTANCE", [(0, "x", 108.0), (10, "y", 108.2)], "ACTIVE",
                active_from="2025-01-01", active_from_utc=1)
    t_brk = z.breaks[0]["end_utc"]
    b5 = []
    def add(t, o, h, l, c):
        b5.append({"session": "S", "date": "2025-02-01", "minute": 600, "end_utc": t, "open": o, "high": h, "low": l, "close": c, "volume": 1})
    add(t_brk - 600_000, 102, 102.5, 101.9, 102.4)     # approach from below? dist large: start away
    add(t_brk - 300_000, 102.4, 103.2, 102.3, 103.15)   # enters zone -> approach
    add(t_brk + 300_000, 104.8, 104.9, 104.5, 104.6)
    add(t_brk + 600_000, 104.6, 104.6, 103.05, 103.4)   # back inside zone -> retest 10 minutes after break
    add(t_brk + 900_000, 103.4, 106.0, 103.3, 105.9)    # leaves upward (>= top + 0.5 ATR) -> held
    add(t_brk + 1_200_000, 105.9, 108.1, 105.8, 108.0)  # reaches next resistance bottom 108.0
    lc = A.lifecycle(z, zones + [nz], b5, {z.active_from_utc: 1.0})
    assert lc["approaches"][-1]["outcome"] == "BROKE"
    assert lc["retest"]["minutes_after_break"] == 10 and lc["retest"]["held"] is True
    assert lc["run"]["reached"] and lc["run"]["next"] == "next" and lc["run"]["minutes_after_break"] == 20 and lc["run"]["retest_before"]


def test_atr_continuation_and_candidate_seed_activation():
    """AMENDMENT-2: ATR continues from a seed (no 14-bar blind spot) and a seeded CANDIDATE activates on its 2nd rejection."""
    from src.research import level_atlas as A
    bars = []
    for i in range(12):
        h = 110.0 if i == 6 else 100.0 + (i % 2)
        bars.append({"date": f"2025-01-{i + 1:02d}", "end_utc": i, "open": 99.0, "high": h, "low": 98.0, "close": 99.5, "volume": 1})
    atr = A.atr14_continued(bars, 2.0)
    assert atr[0] is not None and abs(atr[0] - (2.0 * 13 + 2.0) / 14) < 1e-9
    cand = A.Zone("1W-SEED-0-cand", "1W", "RESISTANCE", 110.2, 110.2, "RESISTANCE", [(-9, "before", 110.2)], "CANDIDATE")
    cand.last_touch_session = -8
    zones, _ = A.detect_zones(bars, "1W", seed=[cand], atr_seed=2.0)
    assert cand.state == "ACTIVE" and len(cand.rejections) == 2 and cand.bottom == 110.0
    assert A.atr14(bars)[0] is None   # without a seed the first bars have no ATR, which is what hid the Dec-2024 pivot
