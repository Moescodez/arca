"""MOMVOL-CONTINUATION-v1 self-test (Python reference): causal thresholds, causal random arm, exit rules."""
import copy
import math
import random

import pytest

from src.research import momvol as M


def synthetic(sessions=24, seed=3, start=20200102):
    rng = random.Random(seed)
    bars, px, d = [], 3000.0, start
    for s in range(sessions):
        d8 = d + s                       # synthetic dates: ordering is all that matters
        for k in range(78):
            t = M.OPENM + 5 * k
            o = px
            c = round((o + rng.gauss(0, 2.0)) * 4) / 4
            h = max(o, c) + round(abs(rng.gauss(0, 1.0)) * 4) / 4
            l = min(o, c) - round(abs(rng.gauss(0, 1.0)) * 4) / 4
            v = 1000 * (1.5 if k < 6 or k > 70 else 1.0) * math.exp(rng.gauss(0, 0.4))
            bars.append(M.Bar(d8, t, o, h, l, c, round(v), nonfull=(s == 7)))
            px = c
    return bars


def run(bars):
    e = M.Engine()
    for b in bars:
        e.step(b)
    e.finish()
    return e


def features(bars):
    """Independent per-bar features (no engine code): ATR, m, rv, eligibility, by session."""
    out, atr, pc, trs = [], None, None, []
    sess = {}
    for b in bars:
        sess.setdefault(b.d8, []).append(b)
    v_hist = {s: [] for s in range(78)}
    for d8 in sorted(sess):
        day = sess[d8]
        cl = {(b.minute - 570) // 5: b.close for b in day}
        vo = {(b.minute - 570) // 5: b.volume for b in day}
        v15_today = {}
        for b in day:
            tr = b.high - b.low if pc is None else max(b.high - b.low, abs(b.high - pc), abs(b.low - pc))
            trs.append(tr)
            atr = (sum(trs[:14]) / 14 if len(trs) == 14 else None) if len(trs) <= 14 else (atr * 13 + tr) / 14
            pc = b.close
            k = (b.minute - 570) // 5
            v15 = b.volume + vo[k - 1] + vo[k - 2] if k >= 2 else None
            v15_today[k] = v15
            if day[0].nonfull or not (595 <= b.minute <= 860) or not atr:
                continue
            m = (b.close - cl[k - 3]) / atr if k >= 3 else None
            base = sorted(v_hist[k][-20:])
            med = None if len(base) < 10 else (base[len(base) // 2] if len(base) % 2 else (base[len(base) // 2 - 1] + base[len(base) // 2]) / 2)
            rv = None if v15 is None or med is None else v15 / med
            out.append((d8, b.minute, m, rv, atr))
        for k, v in v15_today.items():
            if v is not None:
                v_hist[k].append(v)
    return out


def test_thresholds_equal_an_independent_computation_from_prior_sessions_only():
    bars = synthetic()
    e = run(bars)
    f = features(bars)
    days = sorted({b.d8 for b in bars})
    nf = {b.d8 for b in bars if b.nonfull}
    checked = 0
    for i, d8 in enumerate(days):
        prior = [d for d in days[:i] if d not in nf][-250:]
        mv = [abs(x[2]) for x in f if x[0] in prior and x[2] is not None]
        rvv = [x[3] for x in f if x[0] in prior and x[3] is not None]
        want_m = sorted(mv)[int(math.floor(2 * len(mv) / 3))] if len(mv) >= 200 else None
        want_v = sorted(rvv)[int(math.floor(2 * len(rvv) / 3))] if len(rvv) >= 200 else None
        assert e.thr_log[d8]["m"] == want_m and e.thr_log[d8]["rv"] == want_v
        checked += want_m is not None and want_v is not None
    assert checked >= 8


def test_future_bars_never_change_earlier_thresholds_or_decisions():
    bars = synthetic()
    base = run(bars)
    days = sorted({b.d8 for b in bars})
    k = days[15]
    rng = random.Random(99)
    pert = [b if b.d8 < k else M.Bar(b.d8, b.minute, b.open + 7, b.high + 9 + rng.random(), b.low - 3, b.close + rng.gauss(0, 5),
                                       b.volume * 3) for b in bars]
    alt = run(pert)
    for d in days:
        if d <= k:
            assert alt.thr_log[d] == base.thr_log[d]           # session k's thresholds come from sessions < k only
    key = lambda x: (x["arm"], x["session"], x["minute"], x["dir"])
    assert [key(x) for x in alt.decisions if x["session"] < k] == [key(x) for x in base.decisions if x["session"] < k]


def test_later_bars_in_the_same_session_never_change_a_decision():
    bars = synthetic()
    base = run(bars)
    d0 = sorted({x["session"] for x in base.decisions})[3]
    t0 = min(x["minute"] for x in base.decisions if x["session"] == d0)
    pert = [M.Bar(b.d8, b.minute, b.open, b.high + 20, b.low - 20, b.close - 11, b.volume * 5) if (b.d8 == d0 and b.minute > t0) else b
            for b in bars]
    alt = run(pert)
    first = lambda e: [x for x in e.decisions if x["session"] < d0 or (x["session"] == d0 and x["minute"] <= t0)]
    assert first(alt) == first(base)


def test_random_arm_draw_is_price_independent_and_uses_prior_session_frequencies():
    assert M.draw(20150105, 600) == M.frac((20150105 * 1440 + 600) * 0.6180339887)
    bars = synthetic()
    e = run(bars)
    rnd = [x for x in e.decisions if x["arm"] == "RND"]
    assert rnd and all(x["u"] < x["p"] for x in rnd)
    assert all(x["u"] == M.draw(x["session"], x["minute"]) for x in rnd)
    # every RND probability equals the session's frozen table, built before the session's first bar
    assert all(x["p"] == e.thr_log[x["session"]]["p"][x["cell"]] for x in rnd)


def test_arms_hold_one_position_at_a_time_and_enter_at_the_next_bar_open():
    bars = synthetic()
    e = run(bars)
    idx = {(b.d8, b.minute): b for b in bars}
    for arm in M.ARMS:
        tr = sorted((x for x in e.trades if x["arm"] == arm), key=lambda x: (x["session"], x["entry_minute"]))
        for a, b in zip(tr, tr[1:]):
            assert (b["session"], b["entry_minute"]) > (a["session"], a["exit_minute"]) or \
                   (b["session"] == a["session"] and b["decision_minute"] >= a["exit_minute"])
        for x in tr:
            assert x["entry_minute"] == x["decision_minute"] + 5 and x["entry"] == idx[(x["session"], x["entry_minute"])].open
    assert {x["why"] for x in e.trades} <= {"S", "T", "A", "TM", "EOD"}


def _book_after(entry_bar_and_after, d=1, atr=1.0):
    e = M.Engine()
    e.d8 = 1
    book = e.books["SIG"]
    book.pending = {"minute": 600, "dir": d, "atr": atr, "m": 1.0, "rv": 2.0, "cell": 0}
    for b in entry_bar_and_after:
        e.last = b
        e._manage(book, b)
        if book.pos is None:
            break
    return e.trades


B = lambda t, o, h, l, c: M.Bar(1, t, o, h, l, c, 100)


def test_exit_rules_target_stop_both_gap_and_time():
    assert _book_after([B(605, 100, 102.5, 99.5, 101)])[0]["why"] == "T"                       # target 102 hit
    assert _book_after([B(605, 100, 101, 97.5, 98)])[0]["exit"] == 98.0                        # stop at 98
    both = _book_after([B(605, 100, 102.25, 97.75, 100)])[0]
    assert both["why"] == "A" and both["exit"] == 98.0                                          # both touched: stop
    gap = _book_after([B(605, 100, 100.5, 99.5, 100), B(610, 97, 97.5, 96, 96.5)])[0]
    assert gap["why"] == "S" and gap["exit"] == 97.0                                            # gapped stop fills at open
    quiet = [B(605 + 5 * i, 100, 100.5, 99.5, 100.25) for i in range(20)]
    tm = _book_after(quiet)[0]
    assert tm["why"] == "TM" and tm["exit_minute"] == 605 + 5 * 17                              # 18th bar held
    late = [B(940 + 5 * i, 100, 100.5, 99.5, 100.25) for i in range(4)]
    assert _book_after(late)[0]["exit_minute"] == 950                                           # 15:55 close
    short = _book_after([B(605, 100, 102.25, 99, 99.5)], d=-1)[0]
    assert short["why"] == "S" and short["exit"] == 102.0
