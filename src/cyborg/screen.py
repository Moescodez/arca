"""Step 2: the morning screen. Point-in-time: every value dated session t uses bars up to the close of t, nothing later.

Rule (configs/cyborg_leader_v1.json, frozen; label RULE_SCREEN_UNTESTED):
- liquid: close >= $10 and the 20-session median of close x volume >= $100M;
- uptrend: close > SMA20 > SMA50, and both averages above their own value 5 sessions earlier;
- rank: 63-session price return, as a percentile among the liquid names; the top 10 uptrend names are shown;
- levels: the last session's high and low, ATR20 (simple mean of the true range) and 1.5 x ATR20.
While the store holds 20 to 63 sessions the interim warm-up rule ranks instead (owner, 2026-12-07; config
screen.interim_warmup, label INTERIM_20D_WARMUP): the same liquidity floor, uptrend = close > SMA10 > SMA20 with no
rising condition, rank = 20-session price return. From 64 sessions the full rule applies by itself. Which rule ranks
session t depends only on the number of sessions stored up to t (rule()). The interim rule is a different rule and
equally untested.
A name without a complete window is excluded, never filled. Prices are split-adjusted with splits executed on or before
t; dividends are not adjusted, so a large special dividend lowers a name's return slightly.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, Iterable, Mapping

import numpy as np


@dataclass
class Panel:
    """Daily bars, sessions x tickers. NaN where a ticker has no stored bar for a session."""

    days: list[date]
    tickers: list[str]
    o: np.ndarray
    h: np.ndarray
    l: np.ndarray
    c: np.ndarray
    v: np.ndarray

    def index(self, day: date) -> int:
        return self.days.index(day)

    def column(self, ticker: str) -> int:
        return self.tickers.index(ticker.upper())


def panel_from_rows(rows_by_day: Mapping[date, Iterable[Mapping[str, Any]]]) -> Panel:
    """Build a panel from {session: rows with T, o, h, l, c, v}. Rows that are not finite and positive are dropped."""
    days = sorted(rows_by_day)
    tickers = sorted({str(r["T"]).upper() for d in days for r in rows_by_day[d]})
    col = {t: k for k, t in enumerate(tickers)}
    arr = {f: np.full((len(days), len(tickers)), np.nan) for f in "ohlcv"}
    for i, d in enumerate(days):
        for r in rows_by_day[d]:
            vals = [r.get(f) for f in "ohlcv"]
            if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and np.isfinite(x) and x > 0 for x in vals):
                continue
            if not (r["l"] <= min(r["o"], r["c"]) and max(r["o"], r["c"]) <= r["h"]):
                continue
            for f, x in zip("ohlcv", vals):
                arr[f][i, col[str(r["T"]).upper()]] = float(x)
    return Panel(days, tickers, arr["o"], arr["h"], arr["l"], arr["c"], arr["v"])


def split_factor(splits: Iterable[Mapping[str, Any]], ticker: str, after: date, through: date) -> float:
    """Price factor for a bar dated `after`, from splits executed in (after, through]. 4-for-1 gives 0.25."""
    f = 1.0
    for s in splits:
        if str(s.get("ticker", "")).upper() != ticker.upper():
            continue
        ex = date.fromisoformat(str(s["execution_date"])[:10])
        if after < ex <= through and float(s["split_from"]) > 0 and float(s["split_to"]) > 0:
            f *= float(s["split_from"]) / float(s["split_to"])
    return f


def adjust_splits(panel: Panel, splits: Iterable[Mapping[str, Any]], t: int) -> Panel:
    """A copy adjusted for splits executed on or before session t. Later splits are ignored: they were not known."""
    out = Panel(panel.days, panel.tickers, panel.o.copy(), panel.h.copy(), panel.l.copy(), panel.c.copy(), panel.v.copy())
    as_of = panel.days[t]
    cols = {x: k for k, x in enumerate(panel.tickers)}
    for s in splits:
        k = cols.get(str(s.get("ticker", "")).upper())
        ex = date.fromisoformat(str(s["execution_date"])[:10])
        if k is None or ex > as_of or float(s["split_from"]) <= 0 or float(s["split_to"]) <= 0:
            continue
        before = np.array([d < ex for d in panel.days])
        f = float(s["split_from"]) / float(s["split_to"])
        for a in (out.o, out.h, out.l, out.c):
            a[before, k] *= f
        out.v[before, k] /= f
    return out


def _window(a: np.ndarray, end: int, n: int) -> np.ndarray:
    """Rows end-n+1..end. A window that starts before the first stored session is all NaN: no value, not a short one."""
    if end - n + 1 < 0:
        return np.full((n, a.shape[1]), np.nan)
    return a[end - n + 1:end + 1]


FULL_RULE, NO_RULE = "FULL_63D", "WARMUP_NO_RANKING"
RULE_KEYS = ("sma_fast", "sma_slow", "rising_lookback", "rs_lookback")


def rule(cfg: Mapping[str, Any], sessions: int) -> dict[str, Any]:
    """The ranking rule for a session that has `sessions` stored sessions up to and including it.

    64 or more (rs_lookback + 1): the full rule. From interim_warmup.min_sessions to 63: the interim warm-up rule, under
    its own label. Fewer: no ranking. Later bars never change the answer for an earlier session."""
    s = cfg["screen"]
    full = {k: int(s[k]) for k in RULE_KEYS}
    if sessions > full["rs_lookback"]:
        return {"mode": FULL_RULE, **full, "sessions": sessions}
    warm = s.get("interim_warmup")
    if warm and sessions >= int(warm["min_sessions"]):
        return {"mode": str(warm["label"]), **{k: int(warm[k]) for k in RULE_KEYS}, "sessions": sessions}
    return {"mode": NO_RULE, **full, "sessions": sessions}


def features(panel: Panel, t: int, cfg: Mapping[str, Any], params: Mapping[str, Any] | None = None) -> dict[str, np.ndarray]:
    """Per-ticker values as of the close of session t. NaN wherever a window is incomplete.
    `params` replaces the averages and the return lookback (rule()); the ATR and dollar-volume windows never change.
    With rising_lookback 0 the averages of an earlier session are not computed."""
    s = cfg["screen"]
    p = params or s
    fast, slow, back, rs_n = (int(p[k]) for k in RULE_KEYS)
    atr_n, dv_n = int(s["atr_window"]), int(s["dollar_volume_window"])
    c, h, l, v = panel.c, panel.h, panel.l, panel.v
    with np.errstate(invalid="ignore", divide="ignore"):
        out = {"close": c[t].copy(), "high": h[t].copy(), "low": l[t].copy()}
        out["sma_fast"] = _window(c, t, fast).mean(axis=0)
        out["sma_slow"] = _window(c, t, slow).mean(axis=0)
        if back > 0:
            out["sma_fast_prev"] = _window(c, t - back, fast).mean(axis=0) if t - back >= 0 else np.full(c.shape[1], np.nan)
            out["sma_slow_prev"] = _window(c, t - back, slow).mean(axis=0) if t - back >= 0 else np.full(c.shape[1], np.nan)
        dv = _window(c, t, dv_n) * _window(v, t, dv_n)
        out["median_dollar_volume"] = np.where(np.isfinite(dv).all(axis=0), np.nanmedian(np.where(np.isfinite(dv), dv, 0.0), axis=0), np.nan)
        out["rs_return"] = c[t] / c[t - rs_n] - 1.0 if t - rs_n >= 0 else np.full(c.shape[1], np.nan)
        if t - atr_n >= 0:
            hi, lo, prev = h[t - atr_n + 1:t + 1], l[t - atr_n + 1:t + 1], c[t - atr_n:t]
            tr = np.maximum(hi - lo, np.maximum(np.abs(hi - prev), np.abs(lo - prev)))
            out["atr"] = tr.mean(axis=0)
        else:
            out["atr"] = np.full(c.shape[1], np.nan)
    return out


def screen(panel: Panel, t: int, cfg: Mapping[str, Any], allowed: Iterable[str] | None = None) -> dict[str, Any]:
    """The watchlist as of the close of session t (for the next session). Rows beyond t are never read.
    The rule that ranks it (full, interim warm-up or none) follows from the sessions stored up to t: rule()."""
    s = cfg["screen"]
    how = rule(cfg, t + 1)
    rising = how["rising_lookback"] > 0
    f = features(panel, t, cfg, how)
    allow = None if allowed is None else {str(x).upper() for x in allowed}
    in_universe = np.array([allow is None or x in allow for x in panel.tickers])
    need = ("close", "high", "low", "sma_fast", "sma_slow", "median_dollar_volume", "rs_return", "atr") + (("sma_fast_prev", "sma_slow_prev") if rising else ())
    complete = np.all([np.isfinite(f[k]) for k in need], axis=0) & in_universe & (how["mode"] != NO_RULE)
    with np.errstate(invalid="ignore"):
        liquid = complete & (f["close"] >= float(s["min_close"])) & (f["median_dollar_volume"] >= float(s["min_median_dollar_volume_20"]))
        up = liquid & (f["close"] > f["sma_fast"]) & (f["sma_fast"] > f["sma_slow"])
        if rising:
            up = up & (f["sma_fast"] > f["sma_fast_prev"]) & (f["sma_slow"] > f["sma_slow_prev"])
    idx = np.flatnonzero(liquid)
    pct = np.full(len(panel.tickers), np.nan)
    if len(idx) > 1:
        order = np.argsort(np.argsort(f["rs_return"][idx], kind="stable"), kind="stable")
        pct[idx] = 100.0 * order / (len(idx) - 1)
    elif len(idx) == 1:
        pct[idx] = 100.0
    leaders = sorted(np.flatnonzero(up), key=lambda k: (-f["rs_return"][k], panel.tickers[k]))[:int(s["top_n"])]
    mult = float(cfg["baseline"]["atr_multiple"])
    rows = [{"rank": n, "ticker": panel.tickers[k], "close": round(float(f["close"][k]), 4),
             "rs_return_pct": round(100 * float(f["rs_return"][k]), 2), "rs_percentile": round(float(pct[k]), 1),
             f"sma{how['sma_fast']}": round(float(f["sma_fast"][k]), 4), f"sma{how['sma_slow']}": round(float(f["sma_slow"][k]), 4),
             "prior_day_high": round(float(f["high"][k]), 4), "prior_day_low": round(float(f["low"][k]), 4),
             "atr20": round(float(f["atr"][k]), 4), "atr20_pct_of_close": round(100 * float(f["atr"][k] / f["close"][k]), 2),
             "atr_trail_distance": round(mult * float(f["atr"][k]), 4),
             "median_dollar_volume_20_musd": round(float(f["median_dollar_volume"][k]) / 1e6, 1)}
            for n, k in enumerate(leaders, 1)]
    return {"as_of_session": panel.days[t].isoformat(), "evidence_label": cfg["evidence_label"], "ranking_mode": how["mode"], "rule": how,
            "rows": rows,
            "counts": {"tickers_in_store": int(in_universe.sum()), "with_complete_windows": int(complete.sum()),
                       "liquid": int(liquid.sum()), "in_uptrend": int(up.sum()), "shown": len(rows)}}


def levels(panel: Panel, t: int, ticker: str, cfg: Mapping[str, Any]) -> dict[str, Any] | None:
    """Prior-day high and low, close and ATR for one ticker as of the close of session t, or None if incomplete."""
    if ticker.upper() not in panel.tickers:
        return None
    k = panel.column(ticker)
    f = features(panel, t, cfg)
    vals = {"close": f["close"][k], "prior_day_high": f["high"][k], "prior_day_low": f["low"][k], "atr20": f["atr"][k]}
    if not all(np.isfinite(x) for x in vals.values()):
        return None
    return {"as_of_session": panel.days[t].isoformat(), **{a: round(float(b), 4) for a, b in vals.items()}}
