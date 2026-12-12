#!/usr/bin/env python3
"""Build tradingview/pine/arca_d1_longer_v1*.pine (H4-TREND-v1, H5-PULLBACK-v1, H6-TOM-v1) and their run copies.

    .venv/bin/python scripts/tradingview/build_d1_longer_horizon.py

Spec: docs/research/LONGER_HORIZON_HYPOTHESES_2026-11-17.md section 6 (owner-approved 2026-11-17). One script per market
simulates every trial of that market independently: NQ (H4 N=20, H4 N=55, H5, H6) and GC (H4 N=20, H4 N=55, H5).
Run copies differ only in title, dates and the audit flag. The turn-of-month schedule (NYSE calendar) and its seeded
benchmark windows are computed here and embedded, so the Pine needs no calendar logic.
"""
from __future__ import annotations

import hashlib
import random
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.research.c1_hist_calendar import rule_holidays  # noqa: E402

PINE_DIR = ROOT/'tradingview/pine'
LITERAL_CLOSURES = {'20010911', '20010912', '20010913', '20010914', '20040611', '20070102', '20121029', '20121030',
                    '20181205', '20250109'}
TOM_SEED = 20261127
MARKETS = {'NQ': {'cost': '0.225', 'roll': '0.725', 'settle': '4.0'},
           'GC': {'cost': '0.045', 'roll': '0.245', 'settle': '0.0'}}
# suffix: (title, market, from yyyymmdd, to yyyymmdd, audit)
# Discovery 'to' days are the last trading day TradingView includes when the tester range ends on Dec 31 (check runs
# 2025-12-31 -> last bar 2025-12-30), so WINDOW_END exits and the final year record fall inside the range.
RUNS = {
    'nq_check': ('ARCA D1 check NQ', 'NQ', '20241101', '20251231', 'true'),
    'gc_check': ('ARCA D1 check GC', 'GC', '20241101', '20251231', 'true'),
    'nq_disc': ('ARCA D1 discovery NQ', 'NQ', '19990701', '20121228', 'false'),
    'gc_disc': ('ARCA D1 discovery GC', 'GC', '19900101', '20071228', 'false'),
}


def nyse_days(y0=1998, y1=2026):
    hol = set(LITERAL_CLOSURES)
    for y in range(y0, y1 + 1):
        hol |= {d.strftime('%Y%m%d') for d in rule_holidays(y)}
    d, out = date(y0, 1, 1), []
    while d <= date(y1, 12, 31):
        k = d.strftime('%Y%m%d')
        if d.weekday() < 5 and k not in hol:
            out.append(k)
        d += timedelta(days=1)
    return out


def tom_schedule(y0=1998, y1=2026):
    """Per month: (last NYSE day, 3rd NYSE day of next month, benchmark start, benchmark exit). Benchmark start is a seeded
    random NYSE day from the month's 4th trading day to 6 trading days before its end; exit = 3 trading days later."""
    days = nyse_days(y0, y1)
    by = {}
    for i, k in enumerate(days):
        by.setdefault(k[:6], []).append(i)
    rng = random.Random(TOM_SEED)
    out = []
    months = sorted(by)
    for a, b in zip(months, months[1:]):
        ia, ib = by[a], by[b]
        if len(ib) < 3 or len(ia) < 10:
            continue
        lo, hi = ia[3], ia[-6]
        s = rng.randint(lo, hi)
        out.append((days[ia[-1]], days[ib[2]], days[s], days[s + 3]))
    return out


TEMPLATE = r'''//@version=6
// ARCA D1 longer-horizon trials (2026-11-17): H4-TREND-v1, H5-PULLBACK-v1, H6-TOM-v1 (NQ only). Owner-approved spec:
// docs/research/LONGER_HORIZON_HYPOTHESES_2026-11-17.md section 6. Records simulated trades as marker orders (their own
// P/L is meaningless). Daily chart (CME session); signals, stops and fills on the back-adjusted series; raw close only
// for the volatility percentile and roll detection. Trading-day keys from time_tradingday.
//   Fills: entry next open +1 tick adverse; close-based exits at the next open -1 tick; intrabar stop at stop -1 tick;
//     open beyond the stop (bar 2+) at open -1 tick; stop checked first. R = (d x (exit - entry) - cost - rolls x roll
//     cost) / |entry - initial stop|; rolls = roll days held through (raw minus adjusted close changes).
//   H4 (N = 20, 55): close beyond the prior N-day high/low; initial stop 2 x ATR20 (signal day); trailing stop = extreme
//     since entry -+ 3 x ATR20 (never loosens); exit when the close crosses the prior N/2-day opposite channel.
//   H5: trend = close vs SMA100 and SMA50 vs SMA100; trigger = close beyond the prior 5-day low (long) / high (short);
//     stop 2 x ATR20; exit when the close crosses SMA5, or after the 10th close.
//   H6 (NQ): long at the open of the last NYSE day of the month, exit at the close of the 3rd NYSE day of the next
//     month (-1 tick and -settle points), catastrophe stop 3 x ATR20. Schedule embedded (TOM).
//   Twins: H4/H5 one per real trade, entry at a seeded random open 1..20 bars after the real entry (H5: first bar from
//     there whose prior close is in the same trend state, within 40 bars, else DROPPED), stop 2 x ATR20 of its own
//     signal day, same exits. H6 twin: embedded seeded window in the same month (4-day hold, 3 x ATR20 stop).
strategy("__TITLE__", overlay=true, initial_capital=50000, currency=currency.USD, pyramiding=500, close_entries_rule="ANY",
     default_qty_type=strategy.fixed, default_qty_value=1, commission_type=strategy.commission.cash_per_contract,
     commission_value=0, slippage=0, backtest_fill_limits_assumption=1, calc_on_order_fills=false,
     calc_on_every_tick=false, process_orders_on_close=false, use_bar_magnifier=false, margin_long=0, margin_short=0)

execute = input.bool(true, "Emit records (approved range only)")
fromD   = input.int(__FROM__, "From (yyyymmdd)")
toD     = input.int(__TO__, "To (yyyymmdd, inclusive)")
market  = input.string("__MARKET__", "Market", options=["NQ", "GC"])
costPts = input.float(__COST__, "Round-turn cost (points)")
rollPts = input.float(__ROLL__, "Roll cost (points per roll held)")
settle  = input.float(__SETTLE__, "H6 close-exit settlement slippage (points)")
auditOn = input.bool(__AUDIT__, "Emit bar audit records (engineering check only)")

string TOM = "__TOM__"
float TK = syminfo.mintick
bool isNQ = market == "NQ"
int d8 = year(time_tradingday, "UTC") * 10000 + month(time_tradingday, "UTC") * 100 + dayofmonth(time_tradingday, "UTC")
bool prot = isNQ ? ((d8 >= 20221101 and d8 <= 20241031) or d8 >= 20260105) : d8 >= 20260701
bool inWin = d8 >= fromD and d8 <= toD and not prot
bool canEmit = execute and timeframe.isdaily and inWin
bool lastBar = d8 >= toD or barstate.islast

[ao, ah, al, ac] = request.security(ticker.modify(syminfo.tickerid, backadjustment = backadjustment.on), timeframe.period, [open, high, low, close], lookahead = barmerge.lookahead_off)
float rc = close
float tr = na(ac[1]) ? ah - al : math.max(ah - al, math.abs(ah - ac[1]), math.abs(al - ac[1]))
float atr = ta.rma(tr, 20)
float vp = ta.percentrank(atr / rc, 252)
int terc = na(vp) ? -1 : vp < 100.0 / 3 ? 0 : vp < 200.0 / 3 ? 1 : 2
float sma5 = ta.sma(ac, 5)
float sma50 = ta.sma(ac, 50)
float sma100 = ta.sma(ac, 100)
float hh20 = ta.highest(ah, 20)[1]
float ll20 = ta.lowest(al, 20)[1]
float hh55 = ta.highest(ah, 55)[1]
float ll55 = ta.lowest(al, 55)[1]
float hh10 = ta.highest(ah, 10)[1]
float ll10 = ta.lowest(al, 10)[1]
float hh27 = ta.highest(ah, 27)[1]
float ll27 = ta.lowest(al, 27)[1]
float hh5 = ta.highest(ah, 5)[1]
float ll5 = ta.lowest(al, 5)[1]
float spread = rc - ac
bool rollDay = not na(spread[1]) and math.abs(spread - spread[1]) > TK / 2
int trend = na(sma100) ? 0 : ac > sma100 and sma50 > sma100 ? 1 : ac < sma100 and sma50 < sma100 ? -1 : 0

f_d(int d) => str.tostring(d)

var array<int> ctr = array.from(0)
var array<string> openMarks = array.new<string>()
if array.size(openMarks) > 0
    for id in openMarks
        strategy.close(id, comment="M_EXIT")
    array.clear(openMarks)
f_emit(string rec) =>
    if canEmit or (execute and timeframe.isdaily and d8 >= fromD and not prot and str.startswith(rec, "K=Y"))
        array.set(ctr, 0, array.get(ctr, 0) + 1)
        string id = "M" + str.tostring(array.get(ctr, 0))
        strategy.entry(id, strategy.long, qty=1, comment="LH|N=" + str.tostring(array.get(ctr, 0)) + "|" + rec + "|E")
        array.push(openMarks, id)

type Pos
    string kind
    string pat
    int dir
    int sigD
    float atrS
    float stopMult
    string pair
    string feat
    int state = 0
    int entD = 0
    float entry = na
    float stop0 = na
    float stop = na
    float ext = na
    int n = 0
    int rolls = 0
    string pend = ""
    int exitD = 0

type Sched
    string pat
    int dir
    int at
    int sigTrend
    string pair
    string feat
    int exitD

var array<Pos> book = array.new<Pos>()
var array<Sched> sched = array.new<Sched>()
var array<bool> busy = array.from(false, false, false, false)    // H4N20, H4N55, H5, H6 real positions
var int yr = 0
var float yOpen = na
var float yClose = na
var int yBars = 0

f_idx(string pat) => pat == "H4N20" ? 0 : pat == "H4N55" ? 1 : pat == "H5" ? 2 : 3
f_rec(Pos p, string reason, float xp, int xd) =>
    float risk = math.abs(p.entry - p.stop0)
    float r = na(xp) or risk <= 0 ? na : (p.dir * (xp - p.entry) - costPts - p.rolls * rollPts) / risk
    f_emit("K=" + p.kind + "|P=" + p.pat + "|D=" + str.tostring(p.dir) + "|S=" + f_d(p.sigD) + "|EN=" + f_d(p.entD) + "|EP=" + str.tostring(p.entry) + "|SP=" + str.tostring(p.stop0) + "|XD=" + f_d(xd) + "|XP=" + str.tostring(xp) + "|XR=" + reason + "|n=" + str.tostring(p.n) + "|RL=" + str.tostring(p.rolls) + "|R=" + str.tostring(r, "#.####") + "|Q=" + p.pair + "|F=" + p.feat)
    if p.kind == "C"
        array.set(busy, f_idx(p.pat), false)

// ------------------------------------------------------------------ year records (buy-and-hold benchmark inputs)
if yr != 0 and year(time_tradingday, "UTC") != yr and yBars > 0
    f_emit("K=Y|Y=" + str.tostring(yr) + "|o=" + str.tostring(yOpen) + "|c=" + str.tostring(yClose) + "|b=" + str.tostring(yBars))
    yBars := 0
if year(time_tradingday, "UTC") != yr
    yr := year(time_tradingday, "UTC")
if inWin and not na(ao)
    if yBars == 0
        yOpen := ao
    yClose := ac
    yBars += 1

if auditOn and canEmit
    f_emit("K=B|d=" + f_d(d8) + "|o=" + str.tostring(ao) + "|h=" + str.tostring(ah) + "|l=" + str.tostring(al) + "|c=" + str.tostring(ac) + "|rc=" + str.tostring(rc))

// ------------------------------------------------------------------ H6 schedule (entries at this bar's open)
if isNQ and inWin and not na(atr[1])
    string key = f_d(d8)
    int p0 = str.pos(TOM, "L" + key + ":")
    if not na(p0) and not array.get(busy, 3)
        int xd = int(str.tonumber(str.substring(TOM, p0 + 10, p0 + 18)))
        array.push(book, Pos.new("C", "H6", 1, d8, atr[1], 3.0, "H6@" + key, "v" + str.tostring(terc[1]), 1, d8, na, na, na, na, 0, 0, "", xd))
        array.set(busy, 3, true)
    int p1 = str.pos(TOM, "T" + key + ":")
    if not na(p1)
        int xd = int(str.tonumber(str.substring(TOM, p1 + 10, p1 + 18)))
        array.push(book, Pos.new("T", "H6", 1, d8, atr[1], 3.0, "H6T@" + key, "v" + str.tostring(terc[1]), 1, d8, na, na, na, na, 0, 0, "", xd))

// ------------------------------------------------------------------ scheduled twins (H4/H5) entering at this open
if array.size(sched) > 0 and not na(atr[1])
    for k = array.size(sched) - 1 to 0
        Sched s = array.get(sched, k)
        if bar_index >= s.at
            bool okT = s.pat != "H5" or trend[1] == s.sigTrend
            if okT
                array.push(book, Pos.new("T", s.pat, s.dir, d8, atr[1], 2.0, s.pair, s.feat, 1, d8, na, na, na, na, 0, 0, "", 0))
                array.remove(sched, k)
            else if bar_index - s.at > 20
                f_emit("K=T|P=" + s.pat + "|D=" + str.tostring(s.dir) + "|S=na|XR=DROPPED|Q=" + s.pair + "|F=")
                array.remove(sched, k)

// ------------------------------------------------------------------ positions: entries, exits, close-time updates
if array.size(book) > 0
    for k = array.size(book) - 1 to 0
        Pos p = array.get(book, k)
        bool done = false
        if p.state == 0 or (p.state == 1 and na(p.entry))
            float ent = ao + p.dir * TK
            p.entry := ent
            p.entD := d8
            p.stop0 := math.round_to_mintick(ent - p.dir * p.stopMult * p.atrS)
            p.stop := p.stop0
            p.ext := p.dir == 1 ? ah : al
            p.state := 1
            if p.kind == "C" and (p.pat == "H4N20" or p.pat == "H4N55" or p.pat == "H5")
                int km = int(math.floor(math.random(1, 21, 20261128)))
                array.push(sched, Sched.new(p.pat, p.dir, bar_index + km, trend[1], p.pair, p.feat, 0))
        p.n += 1
        if p.n > 1 and rollDay
            p.rolls += 1
        if p.pend != ""
            f_rec(p, p.pend, ao - p.dir * TK, d8)
            done := true
        else if p.n > 1 and p.dir * (ao - p.stop) <= 0
            f_rec(p, "STOP_GAP", ao - p.dir * TK, d8)
            done := true
        else if p.dir == 1 ? al <= p.stop : ah >= p.stop
            f_rec(p, "STOP", p.stop - p.dir * TK, d8)
            done := true
        else if p.pat == "H6" and d8 >= p.exitD
            f_rec(p, "TOM_EXIT", ac - p.dir * TK - p.dir * settle, d8)
            done := true
        else if lastBar
            f_rec(p, "WINDOW_END", ac - p.dir * TK, d8)
            done := true
        else
            if p.pat == "H4N20" or p.pat == "H4N55"
                p.ext := p.dir == 1 ? math.max(p.ext, ah) : math.min(p.ext, al)
                float trail = math.round_to_mintick(p.ext - p.dir * 3 * atr)
                p.stop := p.dir == 1 ? math.max(p.stop, trail) : math.min(p.stop, trail)
                float lo = p.pat == "H4N20" ? ll10 : ll27
                float hi = p.pat == "H4N20" ? hh10 : hh27
                if p.dir == 1 ? ac < lo : ac > hi
                    p.pend := "CHANNEL"
            else if p.pat == "H5"
                if p.dir == 1 ? ac > sma5 : ac < sma5
                    p.pend := "SMA5"
                else if p.n >= 10
                    p.pend := "TIME"
        if done
            array.remove(book, k)

// ------------------------------------------------------------------ signals on this close (entry next open)
if inWin and not lastBar and not na(atr) and not na(hh55)
    if not array.get(busy, 0)
        int d = ac > hh20 ? 1 : ac < ll20 ? -1 : 0
        if d != 0
            array.push(book, Pos.new("C", "H4N20", d, d8, atr, 2.0, "H4N20" + str.tostring(d) + "@" + f_d(d8), "v" + str.tostring(terc)))
            array.set(busy, 0, true)
    if not array.get(busy, 1)
        int d = ac > hh55 ? 1 : ac < ll55 ? -1 : 0
        if d != 0
            array.push(book, Pos.new("C", "H4N55", d, d8, atr, 2.0, "H4N55" + str.tostring(d) + "@" + f_d(d8), "v" + str.tostring(terc)))
            array.set(busy, 1, true)
    if not array.get(busy, 2) and trend != 0
        int d = trend == 1 and ac < ll5 ? 1 : trend == -1 and ac > hh5 ? -1 : 0
        if d != 0
            array.push(book, Pos.new("C", "H5", d, d8, atr, 2.0, "H5" + str.tostring(d) + "@" + f_d(d8), "v" + str.tostring(terc)))
            array.set(busy, 2, true)
if lastBar and yBars > 0
    f_emit("K=Y|Y=" + str.tostring(yr) + "|o=" + str.tostring(yOpen) + "|c=" + str.tostring(yClose) + "|b=" + str.tostring(yBars))
    yBars := 0

plot(array.get(ctr, 0), "Records", display=display.data_window)
'''


def tom_string(frm='00000000', to='99999999'):
    parts = []
    for last, ex, ts, tx in tom_schedule():
        if not (frm <= ts and last <= to):      # keep only months inside the run's window
            continue
        parts.append(f'L{last}:{ex}')
        parts.append(f'T{ts}:{tx}')
    return ','.join(parts)


def render(title, market, frm, to, audit) -> str:
    m = MARKETS[market]
    return (TEMPLATE.replace('__TITLE__', title).replace('__MARKET__', market).replace('__FROM__', frm).replace('__TO__', to)
            .replace('__COST__', m['cost']).replace('__ROLL__', m['roll']).replace('__SETTLE__', m['settle']).replace('__AUDIT__', audit)
            .replace('__TOM__', tom_string(frm, to) if market == 'NQ' else ''))


if __name__ == '__main__':
    for suf, args in RUNS.items():
        p = PINE_DIR/f'arca_d1_longer_v1_{suf}.pine'
        txt = render(*args)
        p.write_text(txt)
        print(p.relative_to(ROOT), hashlib.sha256(txt.encode()).hexdigest())
