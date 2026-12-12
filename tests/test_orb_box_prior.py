"""ORB-BOX-PRIOR v1 reference engine on synthetic bars only (no market data)."""
import math

from src.research import orb_box_prior as E


def _flat_day(d8, base=100.0, n=78, vol=100.0):
    """A quiet session: 5m bars 09:30..15:55, tiny alternating moves."""
    rows = []
    for k in range(n):
        o = base + (0.25 if k % 2 else 0.0)
        c = base + (0.0 if k % 2 else 0.25)
        rows.append([d8, 570 + 5 * k, o, max(o, c) + 0.25, min(o, c) - 0.25, c, vol])
    return rows


def _warm(days=25):
    rows = []
    for i in range(days):
        rows += _flat_day(20150101 + i)
    return rows


def _session(d8, bars):
    """bars: list of (o, h, l, c) for 09:30 onwards; the rest of the day is filled flat at the last close."""
    rows = [[d8, 570 + 5 * k, o, h, l, c, 100.0] for k, (o, h, l, c) in enumerate(bars)]
    last = bars[-1][3]
    for k in range(len(bars), 78):
        rows.append([d8, 570 + 5 * k, last, last + 0.25, last - 0.25, last, 100.0])
    return rows


BOX = [(100, 101, 99, 100.5), (100.5, 101, 99.5, 100), (100, 100.75, 99, 100.25)]   # box 99..101


def _run(day_rows, **kw):
    rows = _warm() + day_rows + _flat_day(20160101)
    out = E.run_bars([tuple(r) for r in rows], emit_from=20151201, **kw)
    return [o for o in out if o["date"] == day_rows[0][0]]


def test_erf_matches_math_erf():
    for x in (-3, -1.2, -0.3, 0, 0.4, 1.0, 2.5):
        assert abs(E.erf(x) - math.erf(x)) < 2e-7


def test_long_break_retest_signal_and_exits():
    day = 20151215
    bars = BOX + [(100.5, 102, 100.5, 101.75),      # 09:45 break: close >= 101.25
                  (101.75, 102, 100.9, 101.5),       # 09:50 retest: low <= 101.25, close > 101
                  (101.6, 104, 101.5, 103.8),        # 09:55 entry at 101.6, runs
                  (103.8, 108, 103.5, 107.9)]              # 2R target 107.30 reached
    out = _run(_session(day, bars))
    assert len(out) == 1 and out[0]["d"] == 1 and out[0]["status"] == "OK"
    s = out[0]
    assert s["entry"] == 101.6 and s["stop"] == 99 - 0.25
    risk = 101.6 - 98.75
    assert abs(s["risk"] - risk) < 1e-9
    assert s["X1_why"] == "TARGET" and abs(s["X1_px"] - (101.6 + 2 * risk)) < 1e-9
    assert s["X3_why"] == "TARGET" and abs(s["X3_px"] - (101.6 + 2.0)) < 1e-9      # box height 2.0
    assert s["X5_why"] == "CLOSE"
    assert s["tn"] == 100 and s["X1_tw"] is not None


def test_close_back_inside_cancels():
    day = 20151216
    bars = BOX + [(100.5, 102, 100.5, 101.75), (101.75, 101.8, 100.2, 100.5),   # closes back inside: cancel
                  (100.5, 101.5, 100.9, 101.3)]                                   # would-be retest ignored
    assert _run(_session(day, bars)) == []


def test_retest_expires_after_six_bars():
    day = 20151217
    bars = BOX + [(100.5, 102, 100.5, 101.75)] + [(102, 103, 101.9, 102.5)] * 6 + [(102.5, 102.6, 101.0, 101.5)]
    assert _run(_session(day, bars)) == []


def test_stop_wins_when_stop_and_target_share_a_bar():
    day = 20151218
    bars = BOX + [(100.5, 102, 100.5, 101.75), (101.75, 102, 100.9, 101.5),
                  (101.6, 200, 90, 101)]                                          # one bar spans stop and every target
    s = _run(_session(day, bars))[0]
    assert all(s[f"{x}_why"] == "STOP" for x in E.EXITS)


def test_prior_high_fallback_when_already_broken():
    prev = _session(20151221, [(100, 101.5, 99, 100)] * 3)                       # prior high 101.75
    day = _session(20151222, BOX + [(100.5, 102, 100.5, 101.75), (101.75, 102, 100.9, 101.5), (101.6, 101.9, 101.4, 101.7)])
    rows = _warm() + prev + day + _flat_day(20160101)
    s = [o for o in E.run_bars([tuple(r) for r in rows], emit_from=20151201) if o["date"] == 20151222][0]
    assert s["X2_fallback"] is True and s["X2_why"] in ("CLOSE", "STOP")


def test_short_side_mirrors():
    day = 20151223
    bars = BOX + [(99.5, 99.5, 98, 98.25), (98.25, 99.1, 98, 98.5), (98.4, 98.5, 95, 95.2)]
    s = _run(_session(day, bars))[0]
    assert s["d"] == -1 and s["stop"] == 101.25 and s["entry"] == 98.4


def test_twins_are_deterministic():
    day = 20151215
    bars = BOX + [(100.5, 102, 100.5, 101.75), (101.75, 102, 100.9, 101.5), (101.6, 104, 101.5, 103.8)]
    a, b = _run(_session(day, bars)), _run(_session(day, bars))
    assert a[0]["X1_tw"] == b[0]["X1_tw"] and a[0]["X4_tw"] == b[0]["X4_tw"]


def test_export_round_trip_and_score():
    day = 20151215
    bars = BOX + [(100.5, 102, 100.5, 101.75), (101.75, 102, 100.9, 101.5), (101.6, 104, 101.5, 103.8)]
    s = _run(_session(day, bars))[0]
    fmt = lambda x: "na" if x is None else f"{x:.4f}"
    code = {"STOP": "S", "TARGET": "T", "FLOW": "F", "CLOSE": "C"}
    x = (f"X|st=OK|en={fmt(s['entry'])}|sp={fmt(s['stop'])}|rk={fmt(s['risk'])}|best={fmt(s['best'])}|x2f={int(s['X2_fallback'])}|tn={s['tn']}"
         + "".join(f"|r{i}={fmt(s[f'{k}_r'])}" for i, k in enumerate(E.EXITS, 1))
         + "".join(f"|t{i}={fmt(s[f'{k}_tw'])}" for i, k in enumerate(E.EXITS, 1))
         + "".join(f"|w{i}={code[s[f'{k}_why']]}" for i, k in enumerate(E.EXITS, 1)))
    rows = [{"Trade number": "1", "Type": "Entry long", "Signal": f"S|d8={day}|dir=1|bh=101|bl=99|j=4|a=1", "Date and time": "2015-12-15 09:55", "Price USD": "101.6"},
            {"Trade number": "1", "Type": "Exit long", "Signal": x, "Date and time": "2015-12-16 09:30", "Price USD": "100"}]
    ev = E.events_from_export(rows)[0]
    for k in E.EXITS:
        assert abs(ev[f"{k}_r"] - s[f"{k}_r"]) < 1e-4
        assert abs(ev[f"{k}_g"] - s[f"{k}_g"]) < 1e-3 and abs(ev[f"{k}_rs"] - s[f"{k}_rs"]) < 1e-3
    sc = E.score([ev])
    assert sc["counts"]["traded"] == 1 and sc["promote_to_confirmation"] is False
