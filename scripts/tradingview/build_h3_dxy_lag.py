#!/usr/bin/env python3
"""Build tradingview/pine/arca_h3_dxy_lag_v1*.pine (H3-GOLD-DXY-LAG-v1) and its run copies.

    .venv/bin/python scripts/tradingview/build_h3_dxy_lag.py

Spec: docs/research/H3_GOLD_DOLLAR_LAG_DATA_CHECKS_AND_DRAFT_SPEC.md (owner-approved 2026-11-17). Chart OANDA:XAUUSD 5m,
partner TVC:DXY. Run copies differ only in title, dates and the audit flag.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PINE_DIR = ROOT/'tradingview/pine'
BASE = PINE_DIR/'arca_h3_dxy_lag_v1.pine'
# suffix: (title, from, to, audit)
RUNS = {
    'xau_check': ('ARCA H3 check XAU', '02 Mar 2025 00:00 -0500', '01 May 2025 00:00 -0400', 'true'),
    'xau_disc': ('ARCA H3 discovery XAU', '01 Jul 2018 00:00 -0400', '01 Jul 2024 00:00 -0400', 'false'),
}

TEMPLATE = r'''//@version=6
// ARCA H3-GOLD-DXY-LAG-v1 (2026-11-17). After a large 5-minute dollar-index move, trade spot gold in the implied direction
// when gold has not yet moved its share. Owner-approved spec: docs/research/H3_GOLD_DOLLAR_LAG_DATA_CHECKS_AND_DRAFT_SPEC.md.
// Records simulated trades as marker orders (markers' own P/L is meaningless).
//   Shock on closed bar t (bar start 08:00-15:55 ET, Mon-Fri): DXY bar present, |r| >= zMin x sigma, where r = DXY 5m log
//     return (partner context) and sigma = stdev of the previous 1,000 DXY returns (excluding t); no qualifying bar in the
//     previous 12 chart bars (qualifying bars counted inside the window only).
//   d = -sign(r). beta = OLS slope of gold 5m log returns on DXY returns over the previous 1,000 jointly present bars
//     (excluding t). implied = |beta x r|; g = gold's own log return on bar t, in direction d: dg = d x g.
//     LAG if dg < lagMax x implied; NOLAG if dg >= implied (benchmark); MID otherwise (descriptive only).
//   Trade: entry next bar open +1 tick adverse; stop = entry - d x stopAtr x ATR14(gold, bar t) (to tick); exits STOP_GAP
//     (n>1, open through stop), STOP (stop -1 tick), TIME (close of the 3rd bar held -1 tick), SESSION_END.
//     R = (d x (exit - entry) - cost) / |entry - stop|.
//   Catch-up (kill rule): CU = d x (close of the 3rd bar - open of the entry bar) in price, for every event.
//   Twins (LAG trades only): entry at the open of a seeded random bar 1..24 bars after the LAG entry bar, same session
//     (18:00 ET key), same direction and stop distance, same exits; DROPPED if the session ends first.
strategy("__TITLE__", overlay=true, initial_capital=50000, currency=currency.USD, pyramiding=500, close_entries_rule="ANY",
     default_qty_type=strategy.fixed, default_qty_value=1, commission_type=strategy.commission.cash_per_contract,
     commission_value=0, slippage=0, backtest_fill_limits_assumption=1, calc_on_order_fills=false,
     calc_on_every_tick=false, process_orders_on_close=false, use_bar_magnifier=false, margin_long=0, margin_short=0)

execute  = input.bool(true, "Emit records (approved range only)")
fromDate = input.time(timestamp("__FROM__"), "From")
toDate   = input.time(timestamp("__TO__"), "To (exclusive)")
partner  = input.symbol("TVC:DXY", "Partner (dollar index)")
costPts  = input.float(0.30, "Round-turn cost (USD/oz)")
zMin     = input.float(4.0, "Shock size (sigma)")
lagMax   = input.float(0.5, "Lag filter (share of implied move)")
stopAtr  = input.float(2.0, "Stop (gold ATR14)")
holdBars = input.int(3, "Bars held")
auditOn  = input.bool(__AUDIT__, "Emit bar audit records (engineering check only)")

string ET = "America/New_York"
float TK = syminfo.mintick
int N = 1000
bool validChart = timeframe.isminutes and timeframe.multiplier == 5
int d8 = year(time, ET) * 10000 + month(time, ET) * 100 + dayofmonth(time, ET)
int m = hour(time, ET) * 60 + minute(time, ET)
int dow = dayofweek(time, ET)
bool weekday = dow != dayofweek.saturday and dow != dayofweek.sunday
int st = time + 21600000
int gKey = year(st, ET) * 10000 + month(st, ET) * 100 + dayofmonth(st, ET)
bool protectedDay = d8 >= 20260701
bool canEmit = execute and validChart and time >= fromDate and time < toDate and not protectedDay
bool inWin = weekday and m >= 480 and m < 960

[qc, qr, qs] = request.security(partner, timeframe.period, [close, math.log(close / close[1]), ta.stdev(math.log(close / close[1]), 1000)[1]], gaps = barmerge.gaps_on, lookahead = barmerge.lookahead_off)
float g = math.log(close / close[1])
float atr = ta.atr(14)

f_t(int t) => str.format_time(t, "yyyyMMddHHmm", ET)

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
        strategy.entry(id, strategy.long, qty=1, comment="H3L|N=" + str.tostring(array.get(ctr, 0)) + "|" + rec + "|E")
        array.push(openMarks, id)

type Exec
    string kind
    string pat
    int dir
    int sigT
    float sd
    float atr
    string pair
    string feat
    int state = 0
    float entry = na
    float stop = na
    float o1 = na
    int entryT = 0
    int n = 0

type XTwin
    string pat
    int dir
    int at
    float sd
    string pair
    string feat

var array<Exec> execs = array.new<Exec>()
var array<XTwin> xtwins = array.new<XTwin>()
var array<float> bx = array.new<float>()
var array<float> gy = array.new<float>()
var float sx = 0.0
var float sy = 0.0
var float sxx = 0.0
var float sxy = 0.0
var int lastQ = -100000
var float lastClose = na
var int lastT = 0
var int curKey = 0

f_xrec(Exec e, string reason, float xp, int xt) =>
    float risk = math.abs(e.entry - e.stop)
    float r = na(e.entry) or na(xp) or risk <= 0 ? na : (e.dir * (xp - e.entry) - costPts) / risk
    f_emit("K=" + e.kind + "|P=" + e.pat + "|D=" + str.tostring(e.dir) + "|S=" + f_t(e.sigT) + "|EN=" + (e.entryT == 0 ? "na" : f_t(e.entryT)) + "|EP=" + str.tostring(e.entry) + "|SP=" + str.tostring(e.stop) + "|XT=" + f_t(xt) + "|XP=" + str.tostring(xp) + "|XR=" + reason + "|n=" + str.tostring(e.n) + "|R=" + str.tostring(r, "#.####") + "|Q=" + e.pair + "|F=" + e.feat)
f_cu(Exec e, float c3) =>
    if e.kind == "C"
        float cu = na(c3) or na(e.o1) ? na : e.dir * (c3 - e.o1)
        f_emit("K=U|P=" + e.pat + "|D=" + str.tostring(e.dir) + "|S=" + f_t(e.sigT) + "|CU=" + str.tostring(cu))

// ------------------------------------------------------------------ session change (18:00 ET): close everything open
bool newS = ta.change(gKey) != 0
if newS and curKey != 0
    if array.size(execs) > 0
        for k = array.size(execs) - 1 to 0
            Exec e = array.get(execs, k)
            if e.state == 0
                f_xrec(e, "SKIP_SESSION", na, lastT)
            else if e.state == 1
                f_xrec(e, "SESSION_END", lastClose - e.dir * TK, lastT)
            f_cu(e, na)
        array.clear(execs)
    for tw in xtwins
        f_emit("K=T|P=" + tw.pat + "|D=" + str.tostring(tw.dir) + "|S=na|XR=DROPPED|Q=" + tw.pair + "|F=")
    array.clear(xtwins)
curKey := gKey

if auditOn and canEmit
    f_emit("K=B|t=" + f_t(time) + "|o=" + str.tostring(open) + "|h=" + str.tostring(high) + "|l=" + str.tostring(low) + "|c=" + str.tostring(close) + "|a=" + str.tostring(atr, "#.########") + "|qc=" + str.tostring(qc) + "|qr=" + str.tostring(qr, "#.############") + "|qs=" + str.tostring(qs, "#.############"))

// ------------------------------------------------------------------ twins starting on this bar
if array.size(xtwins) > 0
    for k = array.size(xtwins) - 1 to 0
        XTwin tw = array.get(xtwins, k)
        if bar_index >= tw.at
            float ent = open + tw.dir * TK
            Exec e = Exec.new("T", tw.pat, tw.dir, time, tw.sd, na, tw.pair, tw.feat, 1, ent, ent - tw.dir * tw.sd, open, time, 0)
            array.push(execs, e)
            array.remove(xtwins, k)
// ------------------------------------------------------------------ simulated execution
if array.size(execs) > 0
    for k = array.size(execs) - 1 to 0
        Exec e = array.get(execs, k)
        bool done = false
        if e.state == 0
            float ent = open + e.dir * TK
            e.entry := ent
            e.o1 := open
            e.stop := math.round_to_mintick(ent - e.dir * stopAtr * e.atr)
            e.state := 1
            e.entryT := time
            if e.pat == "LAG"
                int km = int(math.floor(math.random(1, 25, 20261125)))
                array.push(xtwins, XTwin.new(e.pat, e.dir, bar_index + km, math.abs(ent - e.stop), e.pair, e.feat))
        if e.state == 1
            e.n += 1
            bool gapStop = e.n > 1 and e.dir * (open - e.stop) <= 0
            bool stopHit = e.dir == 1 ? low <= e.stop : high >= e.stop
            if gapStop
                f_xrec(e, "STOP_GAP", open - e.dir * TK, time_close)
                e.state := 2
            else if stopHit
                f_xrec(e, "STOP", e.stop - e.dir * TK, time_close)
                e.state := 2
            else if e.n >= holdBars
                f_xrec(e, "TIME", close - e.dir * TK, time_close)
                e.state := 2
        else if e.state == 2
            e.n += 1
        if e.state == 2 and e.n >= holdBars
            f_cu(e, close)
            done := true
        else if e.state == 2 and e.kind == "T"
            done := true
        if done
            array.remove(execs, k)

// ------------------------------------------------------------------ events on this bar's close
bool havePair = not na(qr) and not na(g)
float beta = array.size(bx) >= N ? (N * sxy - sx * sy) / (N * sxx - sx * sx) : na
if inWin and not na(qr) and not na(qs) and qs > 0 and math.abs(qr) >= zMin * qs
    bool firstQ = bar_index - lastQ >= 12
    lastQ := bar_index
    if firstQ and not na(beta) and not na(g) and not na(atr)
        int d = qr > 0 ? -1 : 1
        float implied = math.abs(beta * qr)
        float dg = d * g
        string pat = dg < lagMax * implied ? "LAG" : dg >= implied ? "NOLAG" : "MID"
        string feat = "z" + str.tostring(math.abs(qr) / qs, "#.###") + ",b" + str.tostring(beta, "#.####") + ",g" + str.tostring(dg / implied, "#.###") + ",m" + str.tostring(m)
        array.push(execs, Exec.new("C", pat, d, time, na, atr, pat + str.tostring(d) + "@" + f_t(time), feat))
// ------------------------------------------------------------------ rolling regression window (after the event check)
if havePair
    array.push(bx, qr)
    array.push(gy, g)
    sx += qr
    sy += g
    sxx += qr * qr
    sxy += qr * g
    if array.size(bx) > N
        float ox = array.shift(bx)
        float oy = array.shift(gy)
        sx -= ox
        sy -= oy
        sxx -= ox * ox
        sxy -= ox * oy
lastClose := close
lastT := time_close

plot(array.get(ctr, 0), "Records", display=display.data_window)
'''


def render(title, frm, to, audit) -> str:
    return TEMPLATE.replace('__TITLE__', title).replace('__FROM__', frm).replace('__TO__', to).replace('__AUDIT__', audit)


if __name__ == '__main__':
    base = render('ARCA H3 dxy lag v1', '01 Jul 2018 00:00 -0400', '01 Jul 2024 00:00 -0400', 'false')
    BASE.write_text(base)
    print(BASE.relative_to(ROOT), hashlib.sha256(base.encode()).hexdigest())
    for suf, args in RUNS.items():
        p = PINE_DIR/f'arca_h3_dxy_lag_v1_{suf}.pine'
        txt = render(*args)
        p.write_text(txt)
        print(p.relative_to(ROOT), hashlib.sha256(txt.encode()).hexdigest())
