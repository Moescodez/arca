"""MOMVOL-CONTINUATION-v1 reference engine (owner-approved spec and self-test, 2026-11-18). Python twin of
tradingview/pine/src/momvol_core_v1.pine; the two must agree record for record (self-test and parity).

One 5-minute RTH bar at a time, strictly causal. At each bar close:
- ATR14: Wilder, on unadjusted bars, across consecutive RTH bars (the first 14 true ranges averaged).
- m = (close - close 15 minutes earlier, same session) / ATR; rv = 15-minute volume / median of the same clock window's
  15-minute volume over the prior 20 sessions (>= 10 values).
- Eligible bars close 10:00-14:25 (bar start 595..860 ET minutes) on full sessions only (not early closes).
- Thresholds are fixed at a session's first bar from the previous 250 sessions' eligible values only (>= 200 values):
  thrM = sorted |m| at floor(2n/3); thrV the same for rv; ATR terciles at floor(n/3) and floor(2n/3).
- Arms, each with its own book, one position at a time:
  SIG |m| >= thrM and rv >= thrV;  MOM |m| >= thrM;
  RND u < p_cell, where u = frac((yyyymmdd x 1440 + minute) x 0.6180339887) (price-independent) and p_cell is SIG's
      signal frequency among feature-complete eligible bars of the same 30-minute clock bin x ATR tercile, prior 250 sessions.
  Direction sign(m) for every arm; m == 0 never trades.
- Entry at the next bar's open (same session). Stop and target 2.0 x decision ATR from the entry price. A bar touching
  both exits at the stop ('A'); a stop gapped through fills at the bar open. Otherwise exit at the close of the 18th bar
  held (entry bar = 1) or of the bar closing 15:55, whichever is first ('TM'); a session that ends first exits at its last
  bar's close ('EOD'). Costs are applied in the analysis, not here.
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

PHI = 0.6180339887
OPENM, LASTM = 570, 955
ELIG_FROM, ELIG_TO = 595, 860
TIME_EXIT_BAR = 950            # bar starting 15:50 closes 15:55
HOLD_BARS = 18
STOP_ATR = 2.0
LOOKBACK, MINHIST = 250, 200
RV_SESSIONS, RV_MIN = 20, 10
NBINS, NCELLS = 10, 30
ARMS = ("SIG", "MOM", "RND")


def f6(x) -> str:
    """Pine str.tostring(x, "#.######") (numbers are compared within 2e-6, so only the text form matters)."""
    if x is None:
        return "na"
    t = f"{round(x, 6):.6f}".rstrip("0").rstrip(".")
    return "0" if t in ("-0", "") else t


def px(x: float) -> str:
    t = f"{round(x, 2):.2f}".rstrip("0").rstrip(".")
    return "0" if t in ("-0", "") else t


def fmt_trade(p: dict) -> str:
    return ",".join(["T", p["arm"], str(p["session"]), str(p["decision_minute"]), str(p["entry_minute"]), str(p["dir"]), px(p["entry"]),
                     f6(p["dist"]), str(p["exit_minute"]), px(p["exit"]), p["why"]])


def fmt_decision(arm: str, d8: int, q: dict) -> str:
    return ",".join(["D", arm, str(d8), str(q["minute"]), str(q["dir"]), f6(q["m"]), f6(q["rv"])])


def frac(x: float) -> float:
    return x - math.floor(x)


def draw(d8: int, minute: int) -> float:
    return frac((d8 * 1440 + minute) * PHI)


@dataclass
class Bar:
    d8: int
    minute: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    nonfull: bool = False


class Rolling:
    """Per-session lists over the last LOOKBACK sessions."""
    def __init__(self):
        self.days: deque = deque()

    def push(self, vals: list):
        self.days.append(list(vals))
        if len(self.days) > LOOKBACK:
            self.days.popleft()

    def values(self) -> list:
        return [x for d in self.days for x in d]


def cut(vals: list, num: int, den: int):
    n = len(vals)
    if n < MINHIST:
        return None
    return sorted(vals)[int(math.floor(num * n / den))]


@dataclass
class Book:
    arm: str
    pending: dict | None = None
    pos: dict | None = None

    def flat(self) -> bool:
        return self.pending is None and self.pos is None


@dataclass
class Engine:
    record_from: int = 0
    record_until: int = 99999999
    trades: list = field(default_factory=list)
    decisions: list = field(default_factory=list)

    def __post_init__(self):
        self.atr = None
        self.pc = None
        self.n_tr = 0
        self.sum_tr = 0.0
        self.d8 = None
        self.nf = False
        self.cl, self.vo, self.v15 = {}, {}, {}
        self.m_hist, self.rv_hist, self.a_hist = Rolling(), Rolling(), Rolling()
        self.m_day, self.rv_day, self.a_day = [], [], []
        self.v_hist = {s: deque(maxlen=RV_SESSIONS) for s in range(78)}
        self.cell_sig, self.cell_n = deque(), deque()
        self.day_sig, self.day_n = [0] * NCELLS, [0] * NCELLS
        self.thr = {}
        self.books = {a: Book(a) for a in ARMS}
        self.last = None
        self.thr_log = {}
        self.log = []          # every record in Pine emission order

    # ------------------------------------------------------------------ session boundary
    def _end_session(self):
        for b in self.books.values():
            b.pending = None
            if b.pos is not None:
                self._close(b, self.last, self.last.close, "EOD")
        if not self.nf:
            self.m_hist.push(self.m_day)
            self.rv_hist.push(self.rv_day)
            self.a_hist.push(self.a_day)
            self.cell_sig.append(self.day_sig)
            self.cell_n.append(self.day_n)
            if len(self.cell_sig) > LOOKBACK:
                self.cell_sig.popleft()
                self.cell_n.popleft()
        for s, v in self.v15.items():
            if v is not None:
                self.v_hist[s].append(v)

    def _start_session(self, bar: Bar):
        self.d8, self.nf = bar.d8, bar.nonfull
        self.cl, self.vo, self.v15 = {}, {}, {}
        self.m_day, self.rv_day, self.a_day = [], [], []
        self.day_sig, self.day_n = [0] * NCELLS, [0] * NCELLS
        mv, rvv, av = self.m_hist.values(), self.rv_hist.values(), self.a_hist.values()
        sig_tot = [sum(d[c] for d in self.cell_sig) for c in range(NCELLS)]
        n_tot = [sum(d[c] for d in self.cell_n) for c in range(NCELLS)]
        self.thr = {"m": cut(mv, 2, 3), "rv": cut(rvv, 2, 3), "a_lo": cut(av, 1, 3), "a_hi": cut(av, 2, 3),
                    "p": [sig_tot[c] / n_tot[c] if n_tot[c] > 0 else None for c in range(NCELLS)]}
        self.thr_log[bar.d8] = self.thr

    # ------------------------------------------------------------------ trades
    def _close(self, book: Book, bar: Bar, px: float, why: str):
        p = book.pos
        if self.record_from <= p["session"] <= self.record_until:
            t = {**p, "exit_minute": bar.minute, "exit": px, "why": why}
            self.trades.append(t)
            self.log.append(fmt_trade(t))
        book.pos = None

    def _manage(self, book: Book, bar: Bar):
        if book.pending is not None:
            q = book.pending
            book.pending = None
            e = bar.open
            book.pos = {"arm": book.arm, "session": self.d8, "decision_minute": q["minute"], "entry_minute": bar.minute,
                        "dir": q["dir"], "entry": e, "dist": STOP_ATR * q["atr"], "atr": q["atr"], "m": q["m"],
                        "rv": q["rv"], "cell": q["cell"], "held": 0}
        p = book.pos
        if p is None:
            return
        d, stop, tgt = p["dir"], p["entry"] - p["dir"] * p["dist"], p["entry"] + p["dir"] * p["dist"]
        hit_s = bar.low <= stop if d == 1 else bar.high >= stop
        hit_t = bar.high >= tgt if d == 1 else bar.low <= tgt
        fill_s = min(bar.open, stop) if d == 1 else max(bar.open, stop)
        if hit_s and hit_t:
            return self._close(book, bar, fill_s, "A")
        if hit_s:
            return self._close(book, bar, fill_s, "S")
        if hit_t:
            return self._close(book, bar, tgt, "T")
        p["held"] += 1
        if p["held"] >= HOLD_BARS or bar.minute >= TIME_EXIT_BAR:
            self._close(book, bar, bar.close, "TM")

    # ------------------------------------------------------------------ one bar
    def step(self, bar: Bar):
        if bar.minute < OPENM or bar.minute > LASTM:
            return
        if self.d8 != bar.d8:
            if self.d8 is not None:
                self._end_session()
            self._start_session(bar)
        tr = bar.high - bar.low if self.pc is None else max(bar.high - bar.low, abs(bar.high - self.pc), abs(bar.low - self.pc))
        if self.n_tr < 14:
            self.sum_tr += tr
            self.n_tr += 1
            self.atr = self.sum_tr / 14 if self.n_tr == 14 else None
        else:
            self.atr = (self.atr * 13 + tr) / 14
        self.pc = bar.close
        for b in self.books.values():
            self._manage(b, bar)
        slot = (bar.minute - OPENM) // 5
        self.cl[slot], self.vo[slot] = bar.close, bar.volume
        v15 = bar.volume + self.vo[slot - 1] + self.vo[slot - 2] if slot >= 2 and slot - 1 in self.vo and slot - 2 in self.vo else None
        self.v15[slot] = v15
        self.last = bar
        if self.nf or not (ELIG_FROM <= bar.minute <= ELIG_TO) or self.atr is None or self.atr <= 0:
            return
        c15 = self.cl.get(slot - 3)
        m = None if c15 is None else (bar.close - c15) / self.atr
        base = list(self.v_hist[slot])
        if len(base) >= RV_MIN:
            sb = sorted(base)
            k = len(sb)
            med = sb[k // 2] if k % 2 else (sb[k // 2 - 1] + sb[k // 2]) / 2
        else:
            med = None
        rv = None if v15 is None or med is None or med <= 0 else v15 / med
        if m is not None:
            self.m_day.append(abs(m))
        if rv is not None:
            self.rv_day.append(rv)
        self.a_day.append(self.atr)
        t = self.thr
        terc = None if t["a_lo"] is None else (0 if self.atr < t["a_lo"] else 2 if self.atr >= t["a_hi"] else 1)
        cell = None if terc is None else ((bar.minute - OPENM) // 30) * 3 + terc
        if m is None or rv is None or t["m"] is None or t["rv"] is None:
            return
        sig = abs(m) >= t["m"] and rv >= t["rv"]
        mom = abs(m) >= t["m"]
        if cell is not None:
            self.day_n[cell] += 1
            self.day_sig[cell] += 1 if sig else 0
        u = draw(bar.d8, bar.minute)
        p = None if cell is None else t["p"][cell]
        rnd = p is not None and u < p
        if m == 0:
            return
        d = 1 if m > 0 else -1
        for arm, on in (("SIG", sig), ("MOM", mom), ("RND", rnd)):
            book = self.books[arm]
            if on and book.flat():
                q = {"minute": bar.minute, "dir": d, "atr": self.atr, "m": m, "rv": rv, "cell": cell}
                book.pending = q
                if self.record_from <= bar.d8 <= self.record_until:
                    self.decisions.append({"arm": arm, "session": bar.d8, **q, "thr_m": t["m"], "thr_rv": t["rv"],
                                           "u": u, "p": p})
                    self.log.append(fmt_decision(arm, bar.d8, q))

    def finish(self):
        if self.d8 is not None:
            self._end_session()
