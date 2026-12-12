#!/usr/bin/env python3
"""Build tradingview/pine/arca_h1_overnight_gap_v1.pine (H1-OVERNIGHT-GAP-v1) and its run copies.

    .venv/bin/python scripts/tradingview/build_h1_overnight_gap.py

The base file and each run copy differ only in the strategy title and the From/To defaults. The NYSE non-full-day list
is generated from src/research/c1_hist_calendar.py (holiday and early-close rules), plus the literal unscheduled
closures. Spec: docs/research/H1_OVERNIGHT_GAP_DATA_CHECKS_AND_DRAFT_SPEC.md (owner-approved 2026-11-17).
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research.c1_hist_calendar import rule_early_closes, rule_holidays  # noqa: E402

LITERAL_CLOSURES = ('20121029', '20121030', '20181205', '20250109')
PINE_DIR = ROOT/'tradingview/pine'
BASE = PINE_DIR/'arca_h1_overnight_gap_v1.pine'
RUNS = {   # file suffix: (title, from, to)
    'mnq_check': ('ARCA H1 gap check MNQ', '17 Mar 2025 00:00 -0400', '01 Jan 2026 00:00 -0500'),
    'nq_disc_a': ('ARCA H1 gap discovery NQ A', '01 Nov 2019 00:00 -0400', '01 Nov 2022 00:00 -0400'),
    'nq_disc_b': ('ARCA H1 gap discovery NQ B', '02 Jan 2025 00:00 -0500', '01 Jan 2026 00:00 -0500'),
    'nq_val': ('ARCA H1 gap validation NQ', '21 Nov 2011 00:00 -0500', '01 Nov 2019 00:00 -0400'),
}


def holidays() -> list[str]:
    """NYSE full closures (no cash session at all): the rule holidays plus the literal unscheduled closures."""
    s: set[str] = set(LITERAL_CLOSURES)
    for y in range(2011, 2027):
        s |= {d.strftime('%Y%m%d') for d in rule_holidays(y)}
    return sorted(s)


def non_full_days() -> list[str]:
    """Closures plus NYSE early closes: days that are not full cash sessions."""
    s: set[str] = set(holidays())
    for y in range(2011, 2027):
        s |= {d.strftime('%Y%m%d') for d in rule_early_closes(y, rule_holidays(y))}
    return sorted(s)


TEMPLATE = r'''//@version=6
// ARCA H1-OVERNIGHT-GAP-v1 (2026-11-17). Overnight-gap inventory unwind at the NQ cash open. Owner-approved draft spec:
// docs/research/H1_OVERNIGHT_GAP_DATA_CHECKS_AND_DRAFT_SPEC.md. This script only RECORDS simulated trades as marker
// orders (one long marker per record, closed on the next bar); the markers' own P/L is meaningless.
// Run on the ELECTRONIC (extended-hours) 5-minute chart, back-adjustment OFF. Cash window 09:30-16:15 ET.
//   NYSE closures (HOL) have no cash session: their Globex bars are ignored, so the prior session is the previous NYSE day.
//   Eligible session: today and the prior session full NYSE days (not in NFD), prior session 81 cash bars ending 16:10,
//     no contract roll between the prior cash close and today's 09:30 bar (raw minus back-adjusted offset unchanged),
//     14 prior full sessions for ATR14 (mean cash-session range).
//   g = (09:30 open - prior cash close) / ATR14. Candidate sessions: |g| >= gMin.
//   Decision at the close of the 09:40 bar (OR15 = 09:30-09:45). Entry at the 09:45 bar open +1 tick adverse.
//   FADE: d = -sign(gap), stop = far side of OR15 +-1 tick, target = prior cash close.
//   FOLLOW: d = sign(gap), stop = far side of OR15 +-1 tick, target = entry + d x |open - prior close|.
//   Skips (recorded): SKIP_FILLED (prior close touched 09:30-09:45), SKIP_GAP_STOP, SKIP_GAP_TARGET, SKIP_SMALL_RISK
//     (|entry - stop| < minRisk x ATR14).
//   Held bars from the entry bar: STOP_GAP (n>1, open through stop: open -1 tick), STOP (touch: stop -1 tick), TARGET
//     (traded through by 1 tick), TIME (close of the 11:55 bar -1 tick). Stop first when both in one bar.
//   R = (d x (exit - entry) - cost) / |entry - stop|.
//   Twins: for each entered candidate, entry at the open of a seeded random bar starting 09:50..11:00 in the same
//     session, same direction, same stop and target distances from its own entry, same exits.
strategy("ARCA H1 overnight gap v1", overlay=true, initial_capital=50000, currency=currency.USD, pyramiding=500, close_entries_rule="ANY",
     default_qty_type=strategy.fixed, default_qty_value=1, commission_type=strategy.commission.cash_per_contract,
     commission_value=0, slippage=0, backtest_fill_limits_assumption=1, calc_on_order_fills=false,
     calc_on_every_tick=false, process_orders_on_close=false, use_bar_magnifier=false, margin_long=0, margin_short=0)

execute  = input.bool(true, "Emit records (approved range only)")
fromDate = input.time(timestamp("__FROM__"), "From")
toDate   = input.time(timestamp("__TO__"), "To (exclusive)")
costPts  = input.float(0.225, "Round-turn cost (points)")
gMin     = input.float(0.25, "Minimum |gap| (ATR14) for a candidate")
minRisk  = input.float(0.10, "Minimum risk (ATR14)")

string NFD = "__NFD__"
string HOL = "__HOL__"
string ET = "America/New_York"
float TK = syminfo.mintick
bool validChart = timeframe.isminutes and timeframe.multiplier == 5
int d8 = year(time, ET) * 10000 + month(time, ET) * 100 + dayofmonth(time, ET)
bool protectedDay = (d8 >= 20221101 and d8 <= 20241031) or d8 >= 20260105
bool canEmit = execute and validChart and time >= fromDate and time < toDate and not protectedDay
int m = hour(time, ET) * 60 + minute(time, ET)
int dow = dayofweek(time, ET)
bool weekday = dow != dayofweek.saturday and dow != dayofweek.sunday
bool inCash = weekday and m >= 570 and m < 975 and not str.contains(HOL, str.tostring(d8))

float rawC = request.security(ticker.modify(syminfo.tickerid, backadjustment = backadjustment.off), timeframe.period, close)
float adjC = request.security(ticker.modify(syminfo.tickerid, backadjustment = backadjustment.on), timeframe.period, close)
float off = rawC - adjC

f_t(int t) => str.format_time(t, "yyyyMMddHHmm", ET)
f_full(int d) => not str.contains(NFD, str.tostring(d))

var array<int> ctr = array.from(0)
var array<string> openMarks = array.new<string>()
if array.size(openMarks) > 0
    for id in openMarks
        strategy.close(id, comment="M_EXIT")
    array.clear(openMarks)
f_emit(string rec) =>
    if canEmit
        array.set(ctr, 0, array.get(ctr, 0) + 1)
        string id = "M" + str.tostring(array.get(ctr, 0))
        strategy.entry(id, strategy.long, qty=1, comment="H1G|N=" + str.tostring(array.get(ctr, 0)) + "|" + rec + "|E")
        array.push(openMarks, id)

// ------------------------------------------------------------------ session bookkeeping
var int curBars = 0
var int curD8 = 0
var int lastM = -1
var float curOpen = na
var float curHi = na
var float curLo = na
var float lastClose = na
var float lastOff = na
var float orHi = na
var float orLo = na
var float orVol = 0.0
var bool touched = false
var array<float> rng = array.new<float>()
var array<float> orv = array.new<float>()
// today's decision state
var float pc = na
var float pOpen = na
var float atr = na
var float g = na
var string elig = ""
var float orMed = na
var float rollStep = na

type Exec
    string kind
    string pat
    int dir
    int sigT
    float stop
    float tgt
    float gapAbs
    string pair
    string feat
    int state = 0
    float entry = na
    int entryT = 0
    int n = 0
    int startM = -1
    float sd = na
    float td = na

var array<Exec> execs = array.new<Exec>()

if inCash and m == 570
    // finalise the previous cash session
    bool prevFull = curBars == 81 and lastM == 970 and curD8 != 0 and f_full(curD8)
    if prevFull
        array.push(rng, curHi - curLo)
        if array.size(rng) > 14
            array.shift(rng)
        array.push(orv, orVol)
        if array.size(orv) > 20
            array.shift(orv)
    pc := prevFull ? lastClose : na
    pOpen := prevFull ? curOpen : na
    rollStep := na(lastOff) ? na : off - lastOff
    atr := array.size(rng) >= 14 ? array.avg(rng) : na
    orMed := array.size(orv) >= 20 ? array.median(orv) : na
    elig := not f_full(d8) ? "TODAY_NOT_FULL" : not prevFull ? "PRIOR_NOT_FULL" : na(atr) ? "WARMUP" : (na(rollStep) or math.abs(rollStep) > TK / 2) ? "ROLL" : "OK"
    g := na(pc) or na(atr) ? na : (open - pc) / atr
    curBars := 0
    curD8 := d8
    curOpen := open
    curHi := high
    curLo := low
    orHi := high
    orLo := low
    orVol := 0.0
    touched := false
    if array.size(execs) > 0
        array.clear(execs)

if inCash
    curBars += 1
    lastM := m
    curHi := math.max(curHi, high)
    curLo := math.min(curLo, low)
    lastClose := close
    lastOff := off
    if m < 585 and curD8 == d8
        orHi := math.max(orHi, high)
        orLo := math.min(orLo, low)
        orVol += volume
        if not na(pc)
            touched := touched or (low <= pc and high >= pc)

// ------------------------------------------------------------------ simulated execution
f_xrec(Exec e, string reason, float xp, int xt) =>
    float risk = math.abs(e.entry - e.stop)
    float r = na(e.entry) or na(xp) or risk <= 0 ? na : (e.dir * (xp - e.entry) - costPts) / risk
    f_emit("K=" + e.kind + "|P=" + e.pat + "|D=" + str.tostring(e.dir) + "|S=" + f_t(e.sigT) + "|EN=" + (e.entryT == 0 ? "na" : f_t(e.entryT)) + "|EP=" + str.tostring(e.entry) + "|SP=" + str.tostring(e.stop) + "|TP=" + str.tostring(e.tgt) + "|XT=" + f_t(xt) + "|XP=" + str.tostring(xp) + "|XR=" + reason + "|n=" + str.tostring(e.n) + "|R=" + str.tostring(r, "#.####") + "|Q=" + e.pair + "|F=" + e.feat)

if inCash and array.size(execs) > 0
    for k = array.size(execs) - 1 to 0
        Exec e = array.get(execs, k)
        bool done = false
        if e.state == 0 and e.kind == "C" and m > 585
            f_xrec(e, "SKIP_SESSION", na, time_close)
            done := true
        else if e.state == 0 and e.kind == "C" and m == 585
            float ent = open + e.dir * TK
            if e.pat == "FOLLOW"
                e.tgt := ent + e.dir * e.gapAbs
            e.entry := ent
            if e.dir * (ent - e.stop) <= 0
                f_xrec(e, "SKIP_GAP_STOP", na, time_close)
                done := true
            else if e.dir * (e.tgt - ent) <= 0
                f_xrec(e, "SKIP_GAP_TARGET", na, time_close)
                done := true
            else if math.abs(ent - e.stop) < minRisk * atr
                f_xrec(e, "SKIP_SMALL_RISK", na, time_close)
                done := true
            else
                e.state := 1
                e.entryT := time
                int km = 590 + 5 * int(math.floor(math.random(0, 15, 20261117)))
                array.push(execs, Exec.new("T", e.pat, e.dir, 0, na, na, na, e.pat + "@" + f_t(e.sigT), e.feat, 0, na, 0, 0, km, math.abs(ent - e.stop), math.abs(e.tgt - ent)))
        if not done and e.state == 0 and e.kind == "T" and m >= e.startM
            float ent = open + e.dir * TK
            e.entry := ent
            e.stop := ent - e.dir * e.sd
            e.tgt := ent + e.dir * e.td
            e.sigT := time
            e.entryT := time
            e.state := 1
        if not done and e.state == 1
            e.n += 1
            bool gapStop = e.n > 1 and e.dir * (open - e.stop) <= 0
            bool stopHit = e.dir == 1 ? low <= e.stop : high >= e.stop
            bool tgtHit = e.dir == 1 ? high >= e.tgt + TK : low <= e.tgt - TK
            if gapStop
                f_xrec(e, "STOP_GAP", open - e.dir * TK, time_close)
                done := true
            else if stopHit
                f_xrec(e, "STOP", e.stop - e.dir * TK, time_close)
                done := true
            else if tgtHit
                f_xrec(e, "TARGET", e.tgt, time_close)
                done := true
            else if m >= 715
                f_xrec(e, "TIME", close - e.dir * TK, time_close)
                done := true
        if done
            array.remove(execs, k)

// ------------------------------------------------------------------ decision at the close of the 09:40 bar
if inCash and m == 580 and curD8 == d8
    int s = na(g) ? 0 : g > 0 ? 1 : g < 0 ? -1 : 0
    int pdir = na(pOpen) ? 0 : pc > pOpen ? 1 : pc < pOpen ? -1 : 0
    string feat = "g" + str.tostring(g, "#.####") + ",pd" + str.tostring(pdir) + ",ov" + str.tostring(orVol, "#") + ",om" + (na(orMed) ? "na" : str.tostring(orMed, "#.#")) + ",a" + str.tostring(atr, "#.####") + ",oh" + str.tostring(orHi) + ",ol" + str.tostring(orLo)
    f_emit("K=E|D8=" + str.tostring(d8) + "|EL=" + elig + "|PC=" + str.tostring(pc) + "|O=" + str.tostring(curOpen) + "|RS=" + str.tostring(rollStep) + "|F=" + feat)
    if elig == "OK" and s != 0 and math.abs(g) >= gMin
        float gapAbs = math.abs(curOpen - pc)
        float hiStop = orHi + TK
        float loStop = orLo - TK
        for p = 0 to 1
            string pat = p == 0 ? "FADE" : "FOLLOW"
            int d = p == 0 ? -s : s
            float stp = d == -1 ? hiStop : loStop
            float tg = p == 0 ? pc : na
            Exec e = Exec.new("C", pat, d, time_close, stp, tg, gapAbs, pat + "@" + f_t(time_close), feat)
            if touched
                e.entry := na
                f_xrec(e, "SKIP_FILLED", na, time_close)
            else
                array.push(execs, e)

plot(array.get(ctr, 0), "Records", display=display.data_window)
'''


def render(title: str, frm: str, to: str) -> str:
    s = TEMPLATE.replace('__NFD__', ','.join(non_full_days())).replace('__HOL__', ','.join(holidays())).replace('__FROM__', frm).replace('__TO__', to)
    return s.replace('strategy("ARCA H1 overnight gap v1"', f'strategy("{title}"')


if __name__ == '__main__':
    base = render('ARCA H1 overnight gap v1', '01 Nov 2019 00:00 -0400', '01 Nov 2022 00:00 -0400')
    BASE.write_text(base)
    print(BASE.relative_to(ROOT), hashlib.sha256(base.encode()).hexdigest())
    for suf, (title, frm, to) in RUNS.items():
        p = PINE_DIR/f'arca_h1_overnight_gap_v1_{suf}.pine'
        txt = render(title, frm, to)
        p.write_text(txt)
        print(p.relative_to(ROOT), hashlib.sha256(txt.encode()).hexdigest())
