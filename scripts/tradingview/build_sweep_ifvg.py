#!/usr/bin/env python3
"""Generate the MNQ-SWEEP-IFVG-v2-TV Pine scripts from tradingview/pine/src/sweep_ifvg_core_v2.pine.

    OMP_NUM_THREADS=1 python3 scripts/tradingview/build_sweep_ifvg.py           # writes the generated scripts
    OMP_NUM_THREADS=1 python3 scripts/tradingview/build_sweep_ifvg.py --check   # exit 1 if any generated file is stale

Outputs (do not edit by hand):
- arca_sweep_ifvg_selftest_v2.pine: runs the core over embedded synthetic extended-hours bars and compares every record with
  the Python twin (src/research/sweep_ifvg_tv.py); emits one SXST record (PASS/FAIL) as a marker trade. No market data.
- run copies of the recorder (NQ1! 5-minute, extended hours): census (outcome-blind: SS and SG only), discovery and replication
  (RESEARCH, registered only), each split into ARMS (SS, SG, SO) and CONTROLS (CG, CO) record parts.
Spec: docs/research/sweep_ifvg/SPEC_v2_TV.json.
"""
from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research import sweep_ifvg_tv as X  # noqa: E402

PINE = ROOT / "tradingview/pine"
CORE = PINE / "src/sweep_ifvg_core_v2.pine"


def synthetic(sessions: int = 50, seed: int = 21) -> list[X.Bar]:
    """Scripted extended-hours sessions in 0.25 ticks: each forces a sweep of the overnight lows, a reclaim through a bearish
    FVG (so both arms fire after warm-up), then a random tail with occasional wide and gap bars; flat runs fill the rest.
    One session changes rollId (roll session). Asia/London coverage and 'taken before the open' vary."""
    rng = random.Random(seed)
    bars: list[X.Bar] = []
    x = 80000                                   # ticks (20000.00)
    roll = 0
    for s in range(sessions):
        d8 = 20200002 + 2 * s
        if s == 30:
            roll = 1
        vol = 1000.0
        def add(d, t, o, h, l, c, v=vol):
            bars.append(X.Bar(d, t, o / 4, h / 4, l / 4, c / 4, v, roll))
        # 16:00-16:10 after the previous RTH close
        for k in range(3):
            add(d8 - 2, 960 + 5 * k, x + 40, x + 40, x + 40, x + 40)
        asia_n = 24 if rng.random() < .8 else 20             # sometimes too thin
        for k in range(asia_n):
            t = 1200 + 5 * k
            lo = x + 30 if k == 5 else x + 40
            hi = x + 60 if k == 9 else x + 40
            add(d8 - 1, t, x + 40, hi, lo, x + 40)
        lon_lo = x + rng.randint(20, 36)
        for k in range(18):
            t = 120 + 5 * k
            lo = lon_lo if k == 4 else x + 40
            hi = x + rng.randint(50, 70) if k == 11 else x + 40
            add(d8, t, x + 40, hi, lo, x + 40)
        taken = rng.random() < .2                            # pre-open trade through the Asia low
        for k in range(4):
            lo = x + 29 if (taken and k == 2) else x + 40
            add(d8, 300 + 5 * k, x + 40, x + 40, lo, x + 40)
        # RTH
        t = 570
        p = x + 40
        script = [(p, p + 2, p - 2, p), (p, p, p - 8, p - 8),                 # a: low p-8 (FVG top)
                  (p - 8, p - 8, p - 20, p - 18),                               # b displacement
                  (p - 18, p - 12, p - 26, p - 24),                             # c: high p-12 <= p-9 -> bearish FVG [p-12, p-8]
                  (p - 24, p - 22, p - 40, p - 30),                             # sweep below every overnight low (>= x+20)
                  (p - 30, p - 2, p - 31, p - 4 + rng.randint(-2, 3))]         # reclaim through the FVG top
        for o, h, l, c in script:
            add(d8, t, o, h, l, c)
            t += 5
        c = script[-1][3]
        entry_case = rng.random()                                              # next bar vs the limit (close + 1 tick)
        for k in range(14):
            o = c + (-rng.randint(30, 48) if rng.random() < .08 else 0)        # occasional large gap (gap stops)
            if k == 0 and entry_case < .35:
                o = c + rng.randint(3, 6)                                      # opens above the limit
            c2 = o + rng.randint(-10, 12)
            wide = 30 if rng.random() < .06 else 4
            h = max(o, c2) + rng.randint(0, wide)
            l = min(o, c2) - rng.randint(0, wide)
            if k == 0 and entry_case < .35:
                l = c if entry_case < .17 else c + 2                           # dips through the limit (THROUGH) or not (expired)
                l = min(l, o, c2)
            add(d8, t, o, h, l, c2, vol + rng.randint(-200, 400))
            c = c2
            t += 5
        while t <= 955:
            add(d8, t, c, c, c, c)
            t += 5
        x = c - 40 + rng.randint(-6, 6)
    return bars


def expected(bars: list[X.Bar]) -> list[str]:
    e = X.Engine()
    for b in bars:
        e.step(b)
    e.finish()
    return e.log


def encode(bars: list[X.Bar]) -> list[str]:
    """One string per RTH session (its overnight lead-in included). Tokens: Dd8, @t, Kroll, Vvol, Rn (flat at prev close), o,h,l,c deltas."""
    days, cur, prev_c, d8, t, roll, vol = [], [], None, None, None, None, None
    flat = 0

    def flush():
        nonlocal flat
        if flat:
            cur.append(f"R{flat}")
            flat = 0
    for k, b in enumerate(bars):
        o, h, l, c = (int(round(v * 4)) for v in (b.open, b.high, b.low, b.close))
        if prev_c is None:
            cur.append(f"P{o}")
            prev_c = o
        if b.d8 != d8:
            flush(); cur.append(f"D{b.d8}"); d8 = b.d8
        if b.t != t:
            flush(); cur.append(f"@{b.t}")
        if b.roll != roll:
            flush(); cur.append(f"K{b.roll}"); roll = b.roll
        if b.volume != vol:
            flush(); cur.append(f"V{int(b.volume)}"); vol = b.volume
        if o == h == l == c == prev_c:
            flat += 1
        else:
            flush()
            cur.append(f"{o - prev_c},{h - o},{o - l},{c - o}")
        prev_c, t = c, b.t + 5
        nxt = bars[k + 1] if k + 1 < len(bars) else None
        if b.t == 955 and (nxt is None or nxt.t != 960 or True):
            flush()
            days.append(";".join(cur))
            cur, d8, t, roll, vol = [], None, None, None, None
            cur.append(f"P{c}")
    if len(cur) > 1:
        flush()
        days.append(";".join(cur))
    return days


def str_array(name: str, items: list[str]) -> str:
    out = []
    for it in items:
        chunks = [it[i:i + 3500] for i in range(0, len(it), 3500)] or [""]
        out.append(" + ".join(f'"{c}"' for c in chunks))
    return f"var array<string> {name} = array.from(" + ", ".join(out) + ")"


SELFTEST = r'''//@version=6
// ARCA SWEEP-IFVG self-test v2 (generated by scripts/tradingview/build_sweep_ifvg.py; do not edit). Runs the SWEEP-IFVG core over the
// synthetic extended-hours bars below (one synthetic session per chart bar) and compares every record with the Python twin
// (src/research/sweep_ifvg_tv.py). Numbers must agree within 2e-6, text exactly. Emits one SXST record as a marker trade. No market data.
strategy("ARCA SWEEP-IFVG selftest", overlay = true, initial_capital = 1000000, currency = currency.USD, pyramiding = 10,
     default_qty_type = strategy.fixed, default_qty_value = 1, commission_value = 0, slippage = 0, calc_on_every_tick = false,
     process_orders_on_close = false, margin_long = 0, margin_short = 0)
CORE
DATA
var Sx eng = sx_new(0, 99999999, true)
var array<string> got = array.new_string()
var bool done = false
var int checked = 0
var int failed = 0
var string firstFail = ""
var float prevC = na
var int cd8 = 0
var int ct = 0
var int croll = 0
var float cvol = 1000
f_same(string a, string b) =>
    array<string> g = str.split(a, ",")
    array<string> w = str.split(b, ",")
    bool ok = array.size(g) == array.size(w)
    if ok
        for i = 0 to array.size(g) - 1
            string x = array.get(g, i)
            string y = array.get(w, i)
            float nx = str.tonumber(x)
            float ny = str.tonumber(y)
            ok := ok and (na(nx) or na(ny) ? x == y : math.abs(nx - ny) <= 2e-6)
    ok
int si = bar_index
if si < array.size(SYN)
    for tok in str.split(array.get(SYN, si), ";")
        string k = str.substring(tok, 0, 1)
        string rest = str.substring(tok, 1)
        if k == "P"
            prevC := str.tonumber(rest)
        else if k == "D"
            cd8 := int(str.tonumber(rest))
        else if k == "@"
            ct := int(str.tonumber(rest))
        else if k == "K"
            croll := int(str.tonumber(rest))
        else if k == "V"
            cvol := str.tonumber(rest)
        else
            int n = 1
            float o = prevC
            float h = prevC
            float l = prevC
            float c = prevC
            if k == "R"
                n := int(str.tonumber(rest))
            else
                array<string> f = str.split(tok, ",")
                o := prevC + str.tonumber(array.get(f, 0))
                h := o + str.tonumber(array.get(f, 1))
                l := o - str.tonumber(array.get(f, 2))
                c := o + str.tonumber(array.get(f, 3))
            for j = 1 to n
                for r in eng.sx_step(cd8, ct, o / 4, h / 4, l / 4, c / 4, cvol, croll)
                    array.push(got, r)
                ct += 5
            prevC := c
else if not done
    for r in eng.sx_finish()
        array.push(got, r)
    array<string> want = array.new_string()
    for g in WANT
        if g != ""
            for x in str.split(g, ";")
                array.push(want, x)
    int n = math.min(array.size(got), array.size(want))
    if n > 0
        for i = 0 to n - 1
            checked += 1
            if not f_same(array.get(got, i), array.get(want, i))
                failed += 1
                firstFail := firstFail == "" ? "#" + str.tostring(i) + " got " + array.get(got, i) + " want " + array.get(want, i) : firstFail
    if array.size(got) != array.size(want)
        failed += 1
        firstFail := firstFail == "" ? "count got " + str.tostring(array.size(got)) + " want " + str.tostring(array.size(want)) : firstFail
    string res = failed == 0 ? "PASS" : "FAIL"
    // qty also carries the verdict: 1 = PASS, 1000 + failures = FAIL
    strategy.entry("ST", strategy.long, qty = failed == 0 ? 1 : 1000 + failed, comment = "SXST|R=" + res + "|X=EXPECTED_N|C=" + str.tostring(checked) + "|F=" + str.tostring(failed) +
         "|G=" + str.tostring(array.size(got)) + "|FF=" + str.replace_all(str.replace_all(firstFail, "|", "/"), ";", "/") + "|E")
    done := true
else
    strategy.close("ST", comment = "X")
'''

RECORDER = r'''//@version=6
// TITLE_LINE (generated by scripts/tradingview/build_sweep_ifvg.py; do not edit).
// NOT a trading strategy. A Deep Backtesting vehicle: every SWEEP-IFVG record becomes a 1-contract marker trade closed on the next bar; the
// entry comment carries the record, so the exported List of trades is the record table (P&L is meaningless; ignore it).
// Chart: CME_MINI:NQ1! 5-minute, EXTENDED hours. Records: SS session, SG signal geometry (outcome-blind), SO arm outcome, CG/CO control
// twin (RESEARCH only). CENSUS mode never computes an outcome. Protected windows emit nothing and reset the engine.
strategy("TITLE", overlay = true, initial_capital = 1000000, currency = currency.USD, pyramiding = 1000,
     close_entries_rule = "ANY", default_qty_type = strategy.fixed, default_qty_value = 1,
     commission_type = strategy.commission.cash_per_contract, commission_value = 0, slippage = 0, backtest_fill_limits_assumption = 1,
     calc_on_order_fills = false, calc_on_every_tick = false, process_orders_on_close = false, use_bar_magnifier = false, margin_long = 0, margin_short = 0)
CORE
string ET = "America/New_York"
if not (timeframe.isminutes and timeframe.multiplier == 5)
    runtime.error("SWEEP-IFVG runs on 5-minute charts only")
if syminfo.root != "NQ"
    runtime.error("SWEEP-IFVG v2 is defined for NQ continuous futures only")
// Unadjusted prices whatever the chart's B-ADJ setting; the raw-minus-adjusted offset changes only at a roll.
[rO, rH, rL, rC, rV] = request.security(ticker.modify(syminfo.tickerid, backadjustment = backadjustment.off), timeframe.period, [open, high, low, close, volume], lookahead = barmerge.lookahead_off)
float aC = request.security(ticker.modify(syminfo.tickerid, backadjustment = backadjustment.on), timeframe.period, close, lookahead = barmerge.lookahead_off)
var int rollId = 0
var float lastOff = na
float off = rC - aC
if not na(lastOff) and not na(off) and math.abs(off - lastOff) > SX_TICK / 2
    rollId += 1
lastOff := na(off) ? lastOff : off
int tMin = hour(time, ET) * 60 + minute(time, ET)
int d8 = year(time, ET) * 10000 + month(time, ET) * 100 + dayofmonth(time, ET)
// Extended hours are checked from the data, not syminfo.session (Deep Backtesting reported "regular" on an ETH chart, run
// d48fc7a5): stop if the first 2,000 bars (about a week of 5-minute bars) contain no bar outside 09:30-16:00 ET.
var int overnightBars = 0
if tMin < 570 or tMin >= 960
    overnightBars += 1
if bar_index == 2000 and overnightBars == 0
    runtime.error("SWEEP-IFVG needs EXTENDED trading hours (Asia/London levels): no overnight bars in the first 2,000 bars")
bool protectedDay = (d8 >= 20221101 and d8 <= 20241031) or d8 >= 20260103
string mode = input.string("MODE_DEFAULT", "Mode", options = ["CENSUS (outcome-blind)", "RESEARCH (outcomes; registered only)"])
string part = input.string("PART_DEFAULT", "Records", options = ["ARMS", "CONTROLS"])
int fromD = input.int(FROM_D, "Record from (yyyymmdd)")
int untilD = input.int(UNTIL_D, "Record until (yyyymmdd)")
bool research = str.startswith(mode, "RESEARCH")
var Sx eng = sx_new(fromD, untilD, research)
var array<int> seqA = array.from(0)
var array<string> openIds = array.new<string>()
f_emit(string rec) =>
    int n = array.get(seqA, 0) + 1
    array.set(seqA, 0, n)
    string id = "R" + str.tostring(n)
    strategy.entry(id, strategy.long, qty = 1, comment = "SX|" + rec + "|N=" + str.tostring(n) + "|E")
    id
for id in openIds
    strategy.close(id, comment = "X")
array.clear(openIds)
if protectedDay
    eng := sx_new(fromD, untilD, research)
else if not na(rC)
    array<string> recs = eng.sx_step(d8, tMin, rO, rH, rL, rC, rV, rollId)
    for r in recs
        bool ctl = str.startswith(r, "CG,") or str.startswith(r, "CO,")
        if (part == "CONTROLS") == ctl
            array.push(openIds, f_emit(r))
'''

RUNS = {   # file: (title, mode, part, from, until)
    "arca_sweep_ifvg_nq5_census_run_v2.pine": ("ARCA SWEEP-IFVG NQ5 census", "CENSUS (outcome-blind)", "ARMS", 20111121, 20181231),
    "arca_sweep_ifvg_nq5_discovery_arms_run_v2.pine": ("ARCA SWEEP-IFVG NQ5 discovery arms", "RESEARCH (outcomes; registered only)", "ARMS", 20111121, 20181231),
    "arca_sweep_ifvg_nq5_discovery_controls_run_v2.pine": ("ARCA SWEEP-IFVG NQ5 discovery controls", "RESEARCH (outcomes; registered only)", "CONTROLS", 20111121, 20181231),
    "arca_sweep_ifvg_nq5_replication_arms_run_v2.pine": ("ARCA SWEEP-IFVG NQ5 replication arms", "RESEARCH (outcomes; registered only)", "ARMS", 20190102, 20221031),
    "arca_sweep_ifvg_nq5_replication_controls_run_v2.pine": ("ARCA SWEEP-IFVG NQ5 replication controls", "RESEARCH (outcomes; registered only)", "CONTROLS", 20190102, 20221031),
}


def build() -> dict[str, str]:
    core = CORE.read_text()
    bars = synthetic()
    want = expected(bars)
    groups = [";".join(want[i:i + 40]) for i in range(0, len(want), 40)] or [""]
    data = str_array("SYN", encode(bars)) + "\n" + str_array("WANT", groups)
    out = {"arca_sweep_ifvg_selftest_v2.pine": SELFTEST.replace("CORE", core).replace("DATA", data).replace("EXPECTED_N", str(len(want)))}
    for name, (title, mode, part, a, b) in RUNS.items():
        out[name] = (RECORDER.replace("TITLE_LINE", f"{title} v2").replace("TITLE", title).replace("CORE", core).replace("MODE_DEFAULT", mode)
                     .replace("PART_DEFAULT", part).replace("FROM_D", str(a)).replace("UNTIL_D", str(b)))
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    stale = []
    for name, text in build().items():
        p = PINE / name
        if a.check:
            if not p.exists() or p.read_text() != text:
                stale.append(name)
        else:
            p.write_text(text)
            print(f"wrote {name} ({len(text)} chars)")
    if stale:
        print("stale:", stale)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
