"""QQQ-PATTERNS-MTF: synthetic data only."""
import gzip
import json
import random
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from src.research import qqq_mtf_data as D
from src.research import qqq_patterns_mtf as Q

ET = ZoneInfo("America/New_York")


def minute_rows(days, seed=1, drop=None):
    rng = random.Random(seed)
    rows, p = [], 400.0
    for day in days:
        for m in range(D.OPEN - 30, D.CLOSE + 30):            # include pre/post market (must be dropped)
            if drop and (day, m) in drop:
                continue
            t = datetime(*map(int, day.split("-")), m // 60, m % 60, tzinfo=ET).astimezone(timezone.utc)
            o = p
            p = round(p + rng.choice((-1, 1)) * rng.random() * 0.2, 2)
            rows.append({"t": int(t.timestamp() * 1000), "o": o, "h": max(o, p) + 0.02, "l": min(o, p) - 0.02, "c": p, "v": 100})
    return rows


DAYS = ["2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05", "2026-03-06", "2026-03-09"]


def test_admission_and_aggregation_counts():
    rows = minute_rows(DAYS, drop={("2026-03-04", m) for m in range(700, 720)})          # 20 minutes missing -> refused
    s = D.minutes_by_session(rows, "2026-03-01", "2026-03-31")
    adm, ref = D.admit(s)
    assert adm == ["2026-03-02", "2026-03-03", "2026-03-05", "2026-03-06", "2026-03-09"]
    assert ref == [{"session": "2026-03-04", "rth_minutes": 370, "has_0930": True}]
    bars = D.aggregate(s, adm)
    n = len(adm)
    assert len(bars["5m"]) == 78 * n and len(bars["15m"]) == 26 * n and len(bars["1h"]) == 7 * n
    assert len(bars["4h"]) == 2 * n and len(bars["1D"]) == n and len(bars["1W"]) == 2      # weeks of 03-02 and 03-09
    d0 = [r for r in rows if datetime.fromtimestamp(r["t"] / 1000, timezone.utc).astimezone(ET).date().isoformat() == "2026-03-02"]
    rth = [r for r in d0 if D.OPEN <= (lambda t: t.hour * 60 + t.minute)(datetime.fromtimestamp(r["t"] / 1000, timezone.utc).astimezone(ET)) < D.CLOSE]
    day = bars["1D"][0]
    assert day["open"] == rth[0]["o"] and day["close"] == rth[-1]["c"] and day["high"] == max(r["h"] for r in rth)
    last1h = bars["1h"][6]
    assert last1h["minute"] == 930 and last1h["end_utc"] - last1h["start_utc"] == 30 * 60_000
    assert bars["4h"][0]["end_utc"] - bars["4h"][0]["start_utc"] == 240 * 60_000
    assert {b["session"] for b in bars["1D"]} == {"ALL"} and bars["5m"][0]["session"] == "2026-03-02"


def test_conflicting_duplicates_refused():
    rows = minute_rows(DAYS[:1])
    bad = dict(rows[40]); bad["c"] += 1
    with pytest.raises(ValueError):
        D.minutes_by_session(rows + [bad], "2026-01-01", "2026-12-31")


def bars_from(prices, session="S"):
    out = []
    for i, (o, h, l, c) in enumerate(prices):
        out.append({"session": session, "date": "2026-03-02", "minute": 570 + 5 * i, "end_utc": i * 300_000 + 300_000,
                    "open": o, "high": h, "low": l, "close": c})
    return out


def test_simulate_stop_target_time_and_gap():
    b = bars_from([(10, 10, 10, 10), (10, 10.5, 9.9, 10.4), (10.4, 11.2, 10.3, 11), (11, 11, 11, 11)])
    s = Q.simulate(b, 1, 1, 9.5, 11.0, 24, True)
    assert s["reason"] == "TARGET" and s["exit"] == 11.0 and s["entry"] == 10
    s = Q.simulate(b, 1, -1, 10.45, 9.0, 24, True)                  # short: high 10.5 >= stop
    assert s["reason"] == "STOP" and s["exit"] == 10.45
    both = bars_from([(10, 10, 10, 10), (10, 12, 9, 10)])
    assert Q.simulate(both, 1, 1, 9.5, 11, 24, True)["reason"] == "STOP"        # both touched -> stop
    t = Q.simulate(b, 1, 1, 5, 50, 2, True)
    assert t["reason"] == "TIME" and t["exit"] == 11 and t["exit_index"] == 2
    assert Q.simulate(b, 1, 1, 10.2, 12, 24, True) is None                    # opens through the stop
    gap = bars_from([(10, 10, 10, 10), (9, 9.2, 8.8, 9)])
    assert Q.simulate(gap, 1, 1, 9.5, 11, 24, True) is None


def test_session_end_bounds_intraday_only():
    b = bars_from([(10, 10, 10, 10), (10, 10.1, 9.95, 10.05)]) + bars_from([(10.05, 12, 10, 11.9)], session="T")
    s = Q.simulate(b, 1, 1, 9.5, 11.5, 24, True)
    assert s["reason"] == "TIME" and s["exit_index"] == 1
    assert Q.simulate(b, 1, 1, 9.5, 11.5, 24, False)["reason"] == "TARGET"


def test_trade_r_costs():
    sim = {"entry": 10.0, "exit": 11.0}
    assert Q.trade_r(sim, 1, 0.5, 0.01) == pytest.approx(2 - 0.04)
    assert Q.trade_r({"entry": 10.0, "exit": 11.0}, -1, 0.5, 0.03) == pytest.approx(-2 - 0.12)


def test_detection_is_causal_prefix_invariant():
    rows = minute_rows(DAYS * 1, seed=3)
    s = D.minutes_by_session(rows, "2026-01-01", "2026-12-31")
    adm, _ = D.admit(s)
    bars = D.aggregate(s, adm)["5m"]
    full = Q.detect(bars)["events"]
    cut = len(bars) * 2 // 3
    part = Q.detect(bars[:cut])["events"]
    early = [e for e in full if e["confirm_index"] < cut]
    assert [(e["pattern"], e["confirm_index"], e["direction"]) for e in part] == [(e["pattern"], e["confirm_index"], e["direction"]) for e in early]
    assert not any(e["pattern"] in Q.LEVEL_EVENTS for e in full)


def test_measure_twins_and_stats_on_planted_edge():
    # Planted edge: price always drifts up, so long events should beat random twins on hit rate.
    rng = random.Random(9)
    rows = []
    for k, day in enumerate([f"2026-03-{d:02d}" for d in (2, 3, 4, 5, 6, 9, 10, 11, 12, 13)]):
        p = 400.0
        for m in range(D.OPEN, D.CLOSE):
            t = datetime(2026, 3, int(day[-2:]), m // 60, m % 60, tzinfo=ET).astimezone(timezone.utc)
            o = p
            p = round(p + rng.choice((-1, 1)) * 0.05 + 0.01, 2)
            rows.append({"t": int(t.timestamp() * 1000), "o": o, "h": max(o, p) + 0.03, "l": min(o, p) - 0.03, "c": p, "v": 1})
    s = D.minutes_by_session(rows, "2026-01-01", "2026-12-31")
    bars = D.aggregate(s, D.admit(s)[0])["5m"]
    ev = [{"pattern": "TEST", "direction": 1, "confirm_index": i, "date": bars[i]["date"],
           "stop": bars[i]["close"] - 0.5, "target": bars[i]["close"] + 0.5} for i in range(20, len(bars) - 30, 7)]
    m = Q.measure(bars, ev, "5m")
    trades = [x for x in m if x["status"] == "TRADE"]
    assert trades and all(x["twin_n"] > 0 for x in trades)
    st = Q.cell_stats(m)
    assert st["events"] == len(trades) and st["exits"]["TARGET"] + st["exits"]["STOP"] + st["exits"]["TIME"] == len(trades)
    assert 0 <= st["target_first_rate"] <= 1 and st["p_excess_net_R"] is not None


def test_holm_and_verdicts():
    assert Q.holm({"a": .01, "b": .04, "c": .03}) == {"a": .03, "c": .06, "b": .06}
    base = {"events": 50, "excess_net_R": .1, "mean_net_R": .05, "excess_hit": .05}
    assert Q.verdict({**base, "events": 10}, .001, .001) == "INSUFFICIENT_SAMPLE"
    assert Q.verdict(base, .01, .5) == "CANDIDATE"
    assert Q.verdict({**base, "mean_net_R": -.02}, .01, .01) == "ACCURACY_ONLY"
    assert Q.verdict(base, .2, .3) == "NO_INFORMATION"
