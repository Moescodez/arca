"""MNQ-SWEEP-IFVG-v2-TV: Python twin of tradingview/pine/src/sweep_ifvg_core_v2.pine (docs/research/sweep_ifvg/SPEC_v2_TV.json).

One `step` per 5-minute bar of an extended-hours chart (d8 = ET calendar date, t = bar start minute ET, roll = rollId).
Causal: each record uses bars up to that bar's close only. Pine and Python must agree record for record (self-test).
Records (comma separated):
  SS,d8,rthBars,roll,rollChanged,tercile,levels            session summary (emitted when the next RTH session starts / finish)
  SG,arm,d8,t,seq,level,stop,limit,ctx,liqTarget,vol,cell   arm signal geometry (outcome-blind)
  SO,arm,d8,seq,exit,fk,ft,fref,ek,et,eref                  arm outcome per exit (RESEARCH only)
  CG,arm,stream,d8,t,seq,stop,limit,vol                     control twin geometry (RESEARCH only)
  CO,arm,stream,d8,seq,fk,ft,fref,ek,et,eref                control twin outcome at 1.5R (RESEARCH only)
fk: O at open, T through, N expired. ek: T target, S stop, A stop with target also in range, G gap stop, F flat 15:45, M missing.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

TICK = 0.25
OPENM, LASTM, FLATM = 570, 955, 945
SIG_FIRST_END, SIG_LAST_END = 575, 900
RECLAIM_BARS, FVG_LOOKBACK, INVERSION_BARS = 6, 12, 12
EQ_TICKS = 2
ASIA_MIN, LONDON_MIN = 24, 18
WARMUP = 20
STREAMS = 10
EXITS = (("R1", 1.0), ("R15", 1.5), ("R2", 2.0))
SELL = ("PDL", "ASIA_LOW", "LONDON_LOW")
BUY = ("PDH", "ASIA_HIGH", "LONDON_HIGH")
ARMS = ("A", "B")


def ffloor(x: float) -> float:
    return math.floor(x / TICK + 1e-9) * TICK


def f6(x) -> str:
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "na"
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s


def px(x) -> str:
    return "na" if x is None else f6(x)


@dataclass
class Bar:
    d8: int
    t: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    roll: int


@dataclass
class Acc:
    """High/low accumulator for one window, plus whether all its bars share one rollId."""
    n: int = 0
    hi: float = float("nan")
    lo: float = float("nan")
    d8: int = 0
    roll: int = -1
    mixed: bool = False
    after_hi: float = float("-inf")
    after_lo: float = float("inf")

    def add(self, b: Bar):
        if self.n == 0:
            self.hi, self.lo, self.roll = b.high, b.low, b.roll
        else:
            self.hi, self.lo = max(self.hi, b.high), min(self.lo, b.low)
            self.mixed = self.mixed or b.roll != self.roll
        self.n += 1
        self.d8 = b.d8

    def after(self, b: Bar):
        self.after_hi, self.after_lo = max(self.after_hi, b.high), min(self.after_lo, b.low)


@dataclass
class Seq:
    name: str
    idx: int
    level: float
    state: str = "ARMED"
    first: int = -1
    reclaim: int = -1
    sweep_low: float = float("nan")


@dataclass
class Trk:
    """One order: entry on the next RTH bar, then one exit tracker per target."""
    kind: str          # "SO" or "CO"
    head: str          # record prefix after kind
    d8: int
    limit: float
    stop: float
    targets: list      # [(exit name, target price)]
    state: str = "PEND"
    fk: str = ""
    ft: int = -1
    fref: float = float("nan")
    done: dict = field(default_factory=dict)


class Engine:
    def __init__(self, rec_from: int = 0, rec_until: int = 99999999, research: bool = True):
        self.rec_from, self.rec_until, self.research = rec_from, rec_until, research
        self.log: list[str] = []
        self.d8 = None                   # current RTH session
        self.in_rth = False
        self.sess_roll = -1
        self.prev_roll = None
        self.roll_changed = False
        self.rth_bars = 0
        self.rth_hi = self.rth_lo = float("nan")
        self.prev = None                 # (hi, lo, roll) of the previous RTH session
        self.on = Acc()                  # all overnight bars since the last RTH close (PD "after")
        self.asia = Acc()
        self.london = Acc()
        self.ranges: list[float] = []
        self.regimes: list[float] = []
        self.regime = float("nan")
        self.tercile = -1
        self.sessions_seen = 0
        self.level_names = ""
        self.trk: list[Trk] = []
        self.seq_n = {a: 0 for a in ARMS}
        self.twin_n = {a: 0 for a in ARMS}
        self.twin_busy = {(a, s): False for a in ARMS for s in range(STREAMS)}
        self.cell_sig = {a: [0] * 36 for a in ARMS}
        self.cell_bars = [0] * 36
        self.day_sig = {a: [0] * 36 for a in ARMS}
        self.day_bars = [0] * 36
        self.norm_hist = {a: [] for a in ARMS}
        self.day_norm = {a: [] for a in ARMS}
        self._reset_day()

    # ---------------------------------------------------------------------------------------------- records
    def _rec(self, d8: int, s: str):
        if self.rec_from <= d8 <= self.rec_until:
            self.log.append(s)

    # ---------------------------------------------------------------------------------------------- sessions
    def _reset_day(self):
        self.bars: list[tuple] = []      # (i, o, h, l, c, v, t)
        self.seqs = {a: [] for a in ARMS}
        self.buy: list[list] = []        # [name, price, taken, order]
        self.fvgs: list[list] = []       # [end, top, bottom, first_inv]
        self.pivots: list[tuple] = []

    def _end_session(self):
        if self.d8 is None:
            return
        for k in list(self.trk):
            if k.d8 == self.d8:
                self._close_missing(k)
        self._rec(self.d8, f"SS,{self.d8},{self.rth_bars},{self.sess_roll},{1 if self.roll_changed else 0},{self.tercile},{self.level_names}")
        self.ranges.append(self.rth_hi - self.rth_lo)
        if not math.isnan(self.regime):
            self.regimes.append(self.regime)
        for a in ARMS:
            for c in range(36):
                self.cell_sig[a][c] += self.day_sig[a][c]
            self.norm_hist[a].extend(self.day_norm[a])
        for c in range(36):
            self.cell_bars[c] += self.day_bars[c]
        self.prev = (self.rth_hi, self.rth_lo, self.sess_roll)

    def _start_session(self, b: Bar):
        self._end_session()
        self.sessions_seen += 1
        self.d8 = b.d8
        self.roll_changed = self.prev_roll is not None and b.roll != self.prev_roll
        self.prev_roll = b.roll
        self.sess_roll = b.roll
        self.rth_bars = 0
        self.rth_hi, self.rth_lo = b.high, b.low
        last = self.ranges[-14:]
        self.regime = sum(last) / 14 if len(last) == 14 else float("nan")
        self.tercile = -1
        if not math.isnan(self.regime) and len(self.regimes) >= 20:
            s = sorted(self.regimes)
            a, c = s[len(s) // 3], s[(2 * len(s)) // 3]
            self.tercile = 0 if self.regime <= a else 1 if self.regime <= c else 2
        self.day_sig = {a: [0] * 36 for a in ARMS}
        self.day_bars = [0] * 36
        self.day_norm = {a: [] for a in ARMS}
        self._reset_day()
        sell, buy = [], []
        r = b.roll
        if self.prev is not None and self.prev[2] == r and self.on.after_lo > self.prev[1] - TICK + 1e-9 and (self.on.n == 0 or not self.on.mixed and self.on.roll == r):
            sell.append(("PDL", 0, self.prev[1]))
        if self.prev is not None and self.prev[2] == r and self.on.after_hi < self.prev[0] + TICK - 1e-9 and (self.on.n == 0 or not self.on.mixed and self.on.roll == r):
            buy.append(("PDH", 0, self.prev[0]))
        for name_lo, name_hi, acc, need, order in (("ASIA_LOW", "ASIA_HIGH", self.asia, ASIA_MIN, 1), ("LONDON_LOW", "LONDON_HIGH", self.london, LONDON_MIN, 2)):
            if acc.n >= need and not acc.mixed and acc.roll == r:
                if acc.after_lo > acc.lo - TICK + 1e-9:
                    sell.append((name_lo, order, acc.lo))
                if acc.after_hi < acc.hi + TICK - 1e-9:
                    buy.append((name_hi, order, acc.hi))
        sell.sort(key=lambda x: (x[2], x[1]))
        self.level_names = "+".join(n for n, _, _ in sell + buy) or "-"
        for a in ARMS:
            self.seqs[a] = [Seq(n, o, p) for n, o, p in sell]
        self.buy = [[n, p, False, o] for n, o, p in buy]
        self.on, self.asia, self.london = Acc(), Acc(), Acc()

    def _overnight(self, b: Bar):
        self.on.add(b)
        self.on.after(b)
        if b.t >= 1200:                                    # Asia window: keep only the latest evening
            if self.asia.n and b.d8 != self.asia.d8:
                self.asia = Acc()
            self.asia.add(b)
        elif self.asia.n and b.d8 != self.asia.d8:
            self.asia.after(b)
        if 120 <= b.t < 300:
            if self.london.n and b.d8 != self.london.d8:
                self.london = Acc()
            self.london.add(b)
        elif self.london.n and b.d8 == self.london.d8 and 300 <= b.t < OPENM:
            self.london.after(b)

    # ---------------------------------------------------------------------------------------------- execution
    def _close_missing(self, k: Trk):
        if k.state == "PEND":
            self._out(k, None, "N", -1, None, "", -1, None)
        elif k.state == "OPEN":
            for name, tgt in k.targets:
                if name not in k.done:
                    self._out(k, name, k.fk, k.ft, k.fref, "M", self.bars[-1][6], self.bars[-1][4])
        self.trk.remove(k)

    def _out(self, k: Trk, name, fk, ft, fref, ek, et, eref):
        if name is not None:
            k.done[name] = True
        if k.kind == "SO":
            self._rec(k.d8, f"SO,{k.head},{name or 'ALL'},{fk},{ft},{px(fref)},{ek},{et},{px(eref)}")
        else:
            self._rec(k.d8, f"CO,{k.head},{fk},{ft},{px(fref)},{ek},{et},{px(eref)}")
        if k.kind == "CO" and (fk == "N" or ek):
            a, s = k.head.split(",")[0], int(k.head.split(",")[1])
            self.twin_busy[(a, s)] = False

    def _manage(self, b: Bar):
        for k in list(self.trk):
            fill_bar = False
            if k.state == "PEND":
                if b.t >= FLATM:
                    self._out(k, None, "N", -1, None, "", -1, None)
                    self.trk.remove(k)
                    continue
                if b.open <= k.limit + 1e-9:
                    k.fk, k.fref = "O", b.open
                elif b.low <= k.limit - TICK + 1e-9:
                    k.fk, k.fref = "T", k.limit
                else:
                    self._out(k, None, "N", -1, None, "", -1, None)
                    self.trk.remove(k)
                    continue
                k.state, k.ft, fill_bar = "OPEN", b.t, True
            for name, tgt in k.targets:
                if name in k.done:
                    continue
                res = self._exit(k, tgt, b, fill_bar)
                if res:
                    self._out(k, name, k.fk, k.ft, k.fref, res[0], b.t, res[1])
            if len(k.done) == len(k.targets):
                self.trk.remove(k)

    def _exit(self, k: Trk, tgt: float, b: Bar, fill_bar: bool):
        stop_hit = b.low <= k.stop + 1e-9
        if fill_bar and k.fk == "T":
            if not stop_hit and b.close >= tgt + TICK - 1e-9:
                return ("T", tgt)
            return ("S", k.stop) if stop_hit else None
        if b.t >= FLATM:
            return ("F", b.open)
        if b.open >= tgt + TICK - 1e-9:
            return ("T", tgt)
        if b.open <= k.stop + 1e-9:
            return ("G", b.open)
        if stop_hit:
            return ("A" if b.high >= tgt + TICK - 1e-9 else "S", k.stop)
        if b.high >= tgt + TICK - 1e-9:
            return ("T", tgt)
        return None

    # ---------------------------------------------------------------------------------------------- rules
    def _bar_rules(self, b: Bar, i: int):
        t = TICK
        bs = self.bars
        for lv in self.buy:
            if b.high >= lv[1] + t - 1e-9:
                lv[2] = True
        if i >= 2 and b.high <= bs[i - 2][3] - t + 1e-9:
            self.fvgs.append([i, bs[i - 2][3], b.high, -1])
        for f in self.fvgs:
            if f[3] < 0 and f[0] < i and b.close >= f[1] + t - 1e-9:
                f[3] = i
        if i >= 4:
            j = i - 2
            hj = bs[j][2]
            if all(hj > bs[x][2] for x in (j - 2, j - 1, j + 1, j + 2)):
                for pj, ph in self.pivots:
                    if abs(ph - hj) <= EQ_TICKS * t + 1e-9:
                        lvl = max(ph, hj)
                        if not any(bs[x][2] >= lvl + t - 1e-9 for x in range(pj + 1, i + 1)):
                            self.buy.append([f"EQH{pj}-{j}", lvl, False, 3])
                self.pivots.append((j, hj))

    def _advance(self, arm: str, s: Seq, i: int, o, h, l, c):
        t = TICK
        if s.state == "ARMED":
            if l <= s.level - t + 1e-9:
                s.state, s.first, s.sweep_low = "SWEPT", i, l
            else:
                return None
        if s.state == "SWEPT":
            if i != s.first:
                s.sweep_low = min(s.sweep_low, l)
            if c >= s.level + t - 1e-9:
                s.state, s.reclaim = "RECLAIMED", i
                if arm == "A":
                    s.state = "DONE"
                    return (s, None)
            elif i - s.first >= RECLAIM_BARS - 1:
                s.state = "DONE"
                return None
            else:
                return None
        if s.state == "RECLAIMED":
            if i > s.reclaim and l < s.sweep_low - 1e-9:
                s.state = "DONE"
                return None
            if i - s.reclaim > INVERSION_BARS:
                s.state = "DONE"
                return None
            if c < s.level + t - 1e-9:
                return None
            best = None
            for f in self.fvgs:
                if f[0] >= s.first - FVG_LOOKBACK and f[0] < i and (f[3] < 0 or f[3] >= s.first) and c >= f[1] + t - 1e-9:
                    if best is None or f[1] > best[1]:
                        best = f
            if best is not None:
                s.state = "DONE"
                return (s, best)
        return None

    def _rth(self, b: Bar):
        if b.d8 != self.d8:
            self._start_session(b)
        self.rth_bars += 1
        self.rth_hi, self.rth_lo = max(self.rth_hi, b.high), min(self.rth_lo, b.low)
        self._manage(b)
        i = len(self.bars)
        self.bars.append((i, b.open, b.high, b.low, b.close, b.volume, b.t))
        self._bar_rules(b, i)
        end = b.t + 5
        if end > SIG_LAST_END:
            for a in ARMS:
                for s in self.seqs[a]:
                    if s.state in ("SWEPT", "RECLAIMED"):
                        s.state = "DONE"
            return
        evaluated = self.sessions_seen > WARMUP and not self.roll_changed
        cell = -1 if self.tercile < 0 else ((end - OPENM) // 30) * 3 + self.tercile
        if evaluated and cell >= 0 and end >= SIG_FIRST_END:
            self.day_bars[cell] += 1
        for a in ARMS:
            fired = None
            for s in self.seqs[a]:
                got = self._advance(a, s, i, b.open, b.high, b.low, b.close)
                if got and fired is None:
                    fired = got
            if fired and evaluated:
                self._signal(a, b, fired, cell)
        if evaluated and self.research and cell >= 0 and end >= SIG_FIRST_END:
            for a_id, a in enumerate(ARMS):
                self._twins(a, a_id, b, cell)

    def _signal(self, arm: str, b: Bar, fired, cell: int):
        s, fvg = fired
        t = TICK
        limit = b.close + t
        stop = ffloor(s.sweep_low - t)
        risk = limit - stop
        above = sorted([lv for lv in self.buy if not lv[2] and lv[1] - t > limit + 1e-9], key=lambda lv: (lv[1], lv[3]))
        pick = None
        for lv in above:
            rr = ((lv[1] - t) - limit) / risk
            if rr >= 1 - 1e-9:
                pick = (lv[1], rr)
                break
        ctx = "NONE" if pick is None else "IN" if pick[1] <= 2 + 1e-9 else "ABOVE"
        liq = pick[0] - t if ctx == "IN" else None
        self.seq_n[arm] += 1
        q = self.seq_n[arm]
        self._rec(self.d8, f"SG,{arm},{self.d8},{b.t},{q},{s.name},{px(stop)},{px(limit)},{ctx},{px(liq)},{f6(b.volume)},{cell}")
        if cell >= 0:
            self.day_sig[arm][cell] += 1
        if not math.isnan(self.regime) and self.regime > 0:
            self.day_norm[arm].append(risk / self.regime)
        if self.research:
            targets = [(n, ffloor(limit + r * risk)) for n, r in EXITS]
            if liq is not None:
                targets.append(("LIQ", liq))
            self.trk.append(Trk("SO", f"{arm},{self.d8},{q}", self.d8, limit, stop, targets))

    def _twins(self, arm: str, a_id: int, b: Bar, cell: int):
        hist = self.norm_hist[arm]
        bars_c = self.cell_bars[cell]
        if len(hist) < 20 or bars_c == 0 or math.isnan(self.regime):
            return
        p = self.cell_sig[arm][cell] / bars_c
        srt = sorted(hist)
        n = len(srt)
        med = srt[n // 2] if n % 2 == 1 else (srt[n // 2 - 1] + srt[n // 2]) / 2
        dist = max(TICK, ffloor(med * self.regime))
        for st in range(STREAMS):
            u = (b.d8 * 1440.0 + b.t + 7919.0 * (st + 1) + 104729.0 * a_id) * 0.6180339887
            u = u - math.floor(u)
            if u < p and not self.twin_busy[(arm, st)]:
                limit = b.close + TICK
                stop = ffloor(limit - dist)
                tgt = ffloor(limit + 1.5 * (limit - stop))
                self.twin_n[arm] += 1
                q = self.twin_n[arm]
                self._rec(self.d8, f"CG,{arm},{st},{self.d8},{b.t},{q},{px(stop)},{px(limit)},{f6(b.volume)}")
                self.twin_busy[(arm, st)] = True
                self.trk.append(Trk("CO", f"{arm},{st},{self.d8},{q}", self.d8, limit, stop, [("R15", tgt)]))

    # ---------------------------------------------------------------------------------------------- api
    def step(self, b: Bar):
        if OPENM <= b.t <= LASTM:
            self._rth(b)
            self.in_rth = True
        else:
            if self.in_rth:                                # first overnight bar after an RTH session: new overnight window
                self.on = Acc()
                self.on.roll = b.roll
                self.asia, self.london = Acc(), Acc()
                self.in_rth = False
            self._overnight(b)

    def finish(self):
        self._end_session()
        self.d8 = None
        return self.log
