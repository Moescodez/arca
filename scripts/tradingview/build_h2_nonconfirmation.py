#!/usr/bin/env python3
"""Build tradingview/pine/arca_h2_nonconfirmation_v1*.pine (H2-NONCONFIRMATION-v1) and its run copies.

    .venv/bin/python scripts/tradingview/build_h2_nonconfirmation.py

Spec: docs/research/H2_NONCONFIRMATION_DATA_CHECKS_AND_DRAFT_SPEC.md (owner-approved 2026-11-17). One template, two
families: index (NQ vs ES, cash 09:30-16:15 ET, electronic chart) and gold (XAUUSD vs XAGUSD, session 18:00-17:00 ET).
Run copies differ only in title, dates, partner, family, cost and the audit flag.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts/tradingview'))
from build_h1_overnight_gap import holidays, non_full_days  # noqa: E402

PINE_DIR = ROOT/'tradingview/pine'
BASE = PINE_DIR/'arca_h2_nonconfirmation_v1.pine'
# suffix: (title, from, to, partner, family, cost, audit)
RUNS = {
    'mnq_check': ('ARCA H2 check MNQ', '17 Mar 2025 00:00 -0400', '01 Jan 2026 00:00 -0500', 'CME_MINI:MES1!', 'index', '0.225', 'false'),
    'xau_check': ('ARCA H2 check XAU', '02 Mar 2025 00:00 -0500', '12 Apr 2025 00:00 -0400', 'OANDA:XAGUSD', 'gold', '0.30', 'true'),
    'nq_disc_a': ('ARCA H2 discovery NQ A', '01 Nov 2019 00:00 -0400', '01 Nov 2022 00:00 -0400', 'CME_MINI:ES1!', 'index', '0.225', 'false'),
    'nq_disc_b': ('ARCA H2 discovery NQ B', '02 Jan 2025 00:00 -0500', '01 Jan 2026 00:00 -0500', 'CME_MINI:ES1!', 'index', '0.225', 'false'),
    'xau_disc': ('ARCA H2 discovery XAU', '01 Jul 2018 00:00 -0400', '01 Jul 2024 00:00 -0400', 'OANDA:XAGUSD', 'gold', '0.30', 'false'),
}

TEMPLATE = r'''//@version=6
// ARCA H2-NONCONFIRMATION-v1 (2026-11-17). Fade a new session extreme in the primary market that the partner market does
// not confirm. Owner-approved spec: docs/research/H2_NONCONFIRMATION_DATA_CHECKS_AND_DRAFT_SPEC.md. Records simulated
// trades as marker orders (markers' own P/L is meaningless).
//   index: chart NQ (electronic chart), partner ES; session = NYSE cash window 09:30-16:15 ET on full NYSE days;
//          events on bars starting 10:00-14:55 ET; full session for ATR = 81 bars ending 16:10.
//   gold:  chart OANDA:XAUUSD, partner OANDA:XAGUSD; session 18:00-17:00 ET; events on bars starting 03:00-11:55 ET,
//          partner bar present on the event bar and the previous 12 bars, at least 100 session bars before the event;
//          full session for ATR = at least 200 bars.
//   ATR14 = mean of the last 14 full-session ranges (each market its own). Session extremes are over earlier bars.
//   NC event: primary bar high > session high, and partner session high - partner bar high >= yMin x partner ATR14
//     (lows mirrored). CF benchmark: primary new extreme and the partner also makes a new extreme on the same bar.
//     Only the first NC and the first CF per side per session.
//   Trade (fade): entry next bar open +1 tick adverse; stop = event bar extreme +- stopBuf x primary ATR14 (to tick);
//     target = entry + d x rr x |entry - stop| (to tick); skips SKIP_GAP_STOP, SKIP_SMALL_RISK (< minRisk x ATR14),
//     SKIP_SESSION. Exits: STOP_GAP (n>1), STOP (stop -1 tick), TARGET (1-tick trade-through), TIME (n = holdBars),
//     SESSION_END. R = (d x (exit - entry) - cost) / |entry - stop|.
//   Twins (NC trades only): entry at the open of a seeded random bar 1..24 bars after the NC entry bar, same session,
//     same direction and stop/target distances from its own entry, same exits; DROPPED if the session ends first.
strategy("__TITLE__", overlay=true, initial_capital=50000, currency=currency.USD, pyramiding=500, close_entries_rule="ANY",
     default_qty_type=strategy.fixed, default_qty_value=1, commission_type=strategy.commission.cash_per_contract,
     commission_value=0, slippage=0, backtest_fill_limits_assumption=1, calc_on_order_fills=false,
     calc_on_every_tick=false, process_orders_on_close=false, use_bar_magnifier=false, margin_long=0, margin_short=0)

execute  = input.bool(true, "Emit records (approved range only)")
fromDate = input.time(timestamp("__FROM__"), "From")
toDate   = input.time(timestamp("__TO__"), "To (exclusive)")
partner  = input.symbol("__PARTNER__", "Partner market")
family   = input.string("__FAMILY__", "Family", options=["index", "gold"])
costPts  = input.float(__COST__, "Round-turn cost (points)")
yMin     = input.float(0.10, "Partner shortfall (partner ATR14)")
stopBuf  = input.float(0.10, "Stop buffer (primary ATR14)")
rr       = input.float(1.5, "Target (R)")
holdBars = input.int(12, "Maximum bars held")
minRisk  = input.float(0.05, "Minimum risk (primary ATR14)")
auditOn  = input.bool(__AUDIT__, "Emit bar audit records (engineering check only)")

string NFD = "__NFD__"
string HOL = "__HOL__"
string ET = "America/New_York"
float TK = syminfo.mintick
bool isIdx = family == "index"
bool validChart = timeframe.isminutes and timeframe.multiplier == 5
int d8 = year(time, ET) * 10000 + month(time, ET) * 100 + dayofmonth(time, ET)
int m = hour(time, ET) * 60 + minute(time, ET)
int dow = dayofweek(time, ET)
bool weekday = dow != dayofweek.saturday and dow != dayofweek.sunday
int st = time + 21600000
int gKey = year(st, ET) * 10000 + month(st, ET) * 100 + dayofmonth(st, ET)
bool protectedDay = isIdx ? ((d8 >= 20221101 and d8 <= 20241031) or d8 >= 20260105) : d8 >= 20260701
bool canEmit = execute and validChart and time >= fromDate and time < toDate and not protectedDay
bool inSess = isIdx ? (weekday and m >= 570 and m < 975 and not str.contains(HOL, str.tostring(d8))) : true
bool newS = isIdx ? (inSess and m == 570) : ta.change(gKey) != 0
int sKey = isIdx ? d8 : gKey
bool inWin = isIdx ? (m >= 600 and m < 900) : (m >= 180 and m < 720)

[qh, ql] = request.security(partner, timeframe.period, [high, low], gaps = barmerge.gaps_on)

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
        strategy.entry(id, strategy.long, qty=1, comment="H2N|N=" + str.tostring(array.get(ctr, 0)) + "|" + rec + "|E")
        array.push(openMarks, id)

type Exec
    string kind
    string pat
    int dir
    int sigT
    int sess
    float stop
    float tgt
    float atr
    string pair
    string feat
    int state = 0
    float entry = na
    int entryT = 0
    int n = 0

type XTwin
    string pat
    int dir
    int at
    int sess
    float sd
    float td
    string pair
    string feat

var array<Exec> execs = array.new<Exec>()
var array<XTwin> xtwins = array.new<XTwin>()
var int curKey = 0
var int nb = 0
var int lastM = -1
var float lastClose = na
var int lastT = 0
var float pHi = na
var float pLo = na
var float qHi = na
var float qLo = na
var array<float> pR = array.new<float>()
var array<float> qR = array.new<float>()
var int qRun = 0
var bool ncH = false
var bool ncL = false
var bool cfH = false
var bool cfL = false
var bool sessOK = false

f_xrec(Exec e, string reason, float xp, int xt) =>
    float risk = math.abs(e.entry - e.stop)
    float r = na(e.entry) or na(xp) or risk <= 0 ? na : (e.dir * (xp - e.entry) - costPts) / risk
    f_emit("K=" + e.kind + "|P=" + e.pat + "|D=" + str.tostring(e.dir) + "|S=" + f_t(e.sigT) + "|EN=" + (e.entryT == 0 ? "na" : f_t(e.entryT)) + "|EP=" + str.tostring(e.entry) + "|SP=" + str.tostring(e.stop) + "|TP=" + str.tostring(e.tgt) + "|XT=" + f_t(xt) + "|XP=" + str.tostring(xp) + "|XR=" + reason + "|n=" + str.tostring(e.n) + "|R=" + str.tostring(r, "#.####") + "|Q=" + e.pair + "|F=" + e.feat)

// ------------------------------------------------------------------ new session: close out the previous one
if newS
    bool prevFull = isIdx ? (nb == 81 and lastM == 970 and curKey != 0 and f_full(curKey)) : nb >= 200
    if prevFull and not na(pHi) and not na(qHi)
        array.push(pR, pHi - pLo)
        array.push(qR, qHi - qLo)
        if array.size(pR) > 14
            array.shift(pR)
            array.shift(qR)
    if array.size(execs) > 0
        for k = array.size(execs) - 1 to 0
            Exec e = array.get(execs, k)
            if e.state == 0
                f_xrec(e, "SKIP_SESSION", na, lastT)
            else
                f_xrec(e, "SESSION_END", lastClose - e.dir * TK, lastT)
        array.clear(execs)
    for tw in xtwins
        f_emit("K=T|P=" + tw.pat + "|D=" + str.tostring(tw.dir) + "|S=na|XR=DROPPED|Q=" + tw.pair + "|F=")
    array.clear(xtwins)
    curKey := sKey
    nb := 0
    pHi := na
    pLo := na
    qHi := na
    qLo := na
    qRun := 0
    ncH := false
    ncL := false
    cfH := false
    cfL := false
    sessOK := isIdx ? f_full(d8) : true

if auditOn and canEmit
    f_emit("K=B|t=" + f_t(time_close) + "|o=" + str.tostring(open) + "|h=" + str.tostring(high) + "|l=" + str.tostring(low) + "|c=" + str.tostring(close) + "|qh=" + str.tostring(qh) + "|ql=" + str.tostring(ql))

if inSess and curKey == sKey and curKey != 0
    qRun := na(qh) ? 0 : qRun + 1
    // twins starting on this bar (entry at this bar's open)
    if array.size(xtwins) > 0
        for k = array.size(xtwins) - 1 to 0
            XTwin tw = array.get(xtwins, k)
            if bar_index >= tw.at
                float ent = open + tw.dir * TK
                Exec e = Exec.new("T", tw.pat, tw.dir, time, curKey, ent - tw.dir * tw.sd, ent + tw.dir * tw.td, na, tw.pair, tw.feat, 1, ent, time, 0)
                array.push(execs, e)
                array.remove(xtwins, k)
    // simulated execution
    if array.size(execs) > 0
        for k = array.size(execs) - 1 to 0
            Exec e = array.get(execs, k)
            bool done = false
            if e.state == 0
                float ent = open + e.dir * TK
                e.entry := ent
                e.tgt := math.round_to_mintick(ent + e.dir * rr * math.abs(ent - e.stop))
                if e.dir * (ent - e.stop) <= 0
                    f_xrec(e, "SKIP_GAP_STOP", na, time_close)
                    done := true
                else if math.abs(ent - e.stop) < minRisk * e.atr
                    f_xrec(e, "SKIP_SMALL_RISK", na, time_close)
                    done := true
                else
                    e.state := 1
                    e.entryT := time
                    if e.pat == "NC"
                        int km = int(math.floor(math.random(1, 25, 20261123)))
                        array.push(xtwins, XTwin.new(e.pat, e.dir, bar_index + km, curKey, math.abs(ent - e.stop), math.abs(e.tgt - ent), e.pair, e.feat))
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
                else if e.n >= holdBars
                    f_xrec(e, "TIME", close - e.dir * TK, time_close)
                    done := true
                else if isIdx and m >= 970
                    f_xrec(e, "SESSION_END", close - e.dir * TK, time_close)
                    done := true
            if done
                array.remove(execs, k)
    // events on this bar's close
    float pA = array.size(pR) >= 14 ? array.avg(pR) : na
    float qA = array.size(qR) >= 14 ? array.avg(qR) : na
    bool ok = sessOK and inWin and not na(pA) and not na(qA) and not na(pHi) and not na(qHi) and not na(qh) and qRun >= (isIdx ? 1 : 13) and (isIdx or nb >= 100)
    if ok
        string base = "pa" + str.tostring(pA, "#.####") + ",qa" + str.tostring(qA, "#.####") + ",m" + str.tostring(m)
        if high > pHi
            float gapH = qHi - qh
            if gapH >= yMin * qA and not ncH
                ncH := true
                array.push(execs, Exec.new("C", "NC", -1, time_close, curKey, math.round_to_mintick(high + stopBuf * pA), na, pA, "NC-1@" + f_t(time_close), base + ",y" + str.tostring(gapH / qA, "#.####")))
            if qh > qHi and not cfH
                cfH := true
                array.push(execs, Exec.new("C", "CF", -1, time_close, curKey, math.round_to_mintick(high + stopBuf * pA), na, pA, "CF-1@" + f_t(time_close), base + ",y" + str.tostring(gapH / qA, "#.####")))
        if low < pLo
            float gapL = ql - qLo
            if gapL >= yMin * qA and not ncL
                ncL := true
                array.push(execs, Exec.new("C", "NC", 1, time_close, curKey, math.round_to_mintick(low - stopBuf * pA), na, pA, "NC1@" + f_t(time_close), base + ",y" + str.tostring(gapL / qA, "#.####")))
            if ql < qLo and not cfL
                cfL := true
                array.push(execs, Exec.new("C", "CF", 1, time_close, curKey, math.round_to_mintick(low - stopBuf * pA), na, pA, "CF1@" + f_t(time_close), base + ",y" + str.tostring(gapL / qA, "#.####")))
    // update session state
    nb += 1
    lastM := m
    lastClose := close
    lastT := time_close
    pHi := na(pHi) ? high : math.max(pHi, high)
    pLo := na(pLo) ? low : math.min(pLo, low)
    if not na(qh)
        qHi := na(qHi) ? qh : math.max(qHi, qh)
        qLo := na(qLo) ? ql : math.min(qLo, ql)

plot(array.get(ctr, 0), "Records", display=display.data_window)
'''


def render(title, frm, to, partner, family, cost, audit) -> str:
    return (TEMPLATE.replace('__TITLE__', title).replace('__FROM__', frm).replace('__TO__', to).replace('__PARTNER__', partner)
            .replace('__FAMILY__', family).replace('__COST__', cost).replace('__AUDIT__', audit)
            .replace('__NFD__', ','.join(non_full_days())).replace('__HOL__', ','.join(holidays())))


if __name__ == '__main__':
    base = render('ARCA H2 nonconfirmation v1', '01 Nov 2019 00:00 -0400', '01 Nov 2022 00:00 -0400', 'CME_MINI:ES1!', 'index', '0.225', 'false')
    BASE.write_text(base)
    print(BASE.relative_to(ROOT), hashlib.sha256(base.encode()).hexdigest())
    for suf, args in RUNS.items():
        p = PINE_DIR/f'arca_h2_nonconfirmation_v1_{suf}.pine'
        txt = render(*args)
        p.write_text(txt)
        print(p.relative_to(ROOT), hashlib.sha256(txt.encode()).hexdigest())
