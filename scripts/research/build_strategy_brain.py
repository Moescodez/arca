"""Build ARCA STRATEGY BRAIN: a local, private HTML trade browser for every saved engine backtest.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/build_strategy_brain.py

Reads only saved ledgers and the admitted development snapshots they were run on (hash-checked against their
bindings). Writes reports/research/strategy_brain_v1/index.html (gitignored). Nothing is sent anywhere, nothing is
re-run, and no sealed or validation file is opened (any path containing "validation" or "holdout" is refused).
Families: trade_first v1 (NQ, ES, M2K) and micro extension (MNQ, MES): A1-C2; HTF v2 (MNQ, MES); ORB owner A (MNQ);
gold round R1 (MGC).
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import json
import math
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / "reports/research/strategy_brain_v1"
TF1 = ROOT / "reports/futures/trade_first/v1"
TFM = ROOT / "reports/futures/trade_first/micro_extension_v1"
CR = ROOT / "reports/futures/claude_research"
TICK = {"MNQ": .25, "MES": .25, "NQ": .25, "ES": .25, "M2K": .1, "MGC": .1}

RULES = {
    "A1": {"family": "Opening range", "name": "OR15 breakout (1m)", "tf": 1, "steps": [
        "Opening range = high/low of 09:30-09:44 ET, known at 09:45.",
        "Signal: a completed 1-minute close at least 1 tick beyond the range, after a close inside it (09:46-11:30).",
        "Stop: 1 tick beyond the OPPOSITE side of the opening range.", "Target: 2R. Flat 15:55."]},
    "A2": {"family": "Opening range", "name": "OR15 breakout + retest (1m)", "tf": 1, "steps": [
        "Opening range = 09:30-09:44 ET.", "Breakout: 1-minute close beyond the range arms a setup.",
        "Retest: within the next 6 bars, a bar touches the broken edge and closes 1 tick beyond it.",
        "Cancels only on a close beyond the OPPOSITE edge (a close back inside the range does not cancel).",
        "Stop: beyond the opposite OR edge. Target: 2R."]},
    "A3": {"family": "Opening range", "name": "OR15 breakout + retest (5m)", "tf": 5, "steps": [
        "Same as A2 on completed 5-minute bars (6 bars = 30 minutes).", "Stop: beyond the opposite OR edge. Target: 2R."]},
    "B1": {"family": "Trend pullback", "name": "EMA20 pullback, structural stop, 2R", "tf": 5, "steps": [
        "Trend: 5m EMA20 > EMA50 and EMA50 rising (5 bars); 15m EMA20/50 agrees.",
        "Pullback: previous close above EMA20, this bar dips to EMA20 (+0.1 ATR) and closes 1 tick above it, green candle.",
        "Stop: beyond the extreme of the last 3 bars. Target: 2R."]},
    "B2": {"family": "Trend pullback", "name": "EMA20 pullback, 1.5 ATR stop, 2R", "tf": 5, "steps": [
        "Same setup as B1.", "Stop: 1.5 x ATR beyond the signal close. Target: 2R."]},
    "B3": {"family": "Trend pullback", "name": "EMA20 pullback, trailing exit", "tf": 5, "steps": [
        "Same setup and stop as B1, no fixed target.", "After +1R, trail 2 ATR behind the best 1-minute extreme."]},
    "C1": {"family": "Sweep & reclaim", "name": "Prior-session sweep & reclaim", "tf": 5, "steps": [
        "Level: the previous session's regular-hours high and low (same contract).",
        "Long: a 5m bar trades 1 tick below the prior low, then closes 1 tick back above it. Short mirrors at the high.",
        "Stop: 1 tick beyond the signal bar's extreme. Target: 2R."]},
    "C2": {"family": "Sweep & reclaim", "name": "Sweep & reclaim + 15m trend", "tf": 5, "steps": [
        "Same as C1, but only in the direction of the 15m EMA20/50 trend."]},
}
COMMON = ["Decisions 09:45-11:30 ET on completed bars; entry = IOC limit at the next minute (close +/- 0.25 ATR).",
          "Size from a $250 risk cap (also 0.5% of balance, daily budget, 1% of recent volume); at most 2 entries a session.",
          "Protective stop wins when stop and target fall in the same minute. Flat at 15:55 ET."]


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def guard(p: Path) -> Path:
    s = str(p).lower()
    if "validation" in s or "holdout" in s:
        raise SystemExit(f"refused: protected path {p}")
    return p


def load_engine():
    spec = importlib.util.spec_from_file_location("tf_engine", TF1 / "engine.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def snapshot(market: str) -> Path:
    base = TFM if market in ("MNQ", "MES") else TF1
    info = json.loads((base / "DATA_BINDINGS.json").read_text())[market]
    p = guard(ROOT / info["snapshot"])
    if sha(p) != info["sha256"]:
        raise SystemExit(f"snapshot hash mismatch: {market}")
    return p


def r2(x):
    return None if x is None or (isinstance(x, float) and not math.isfinite(x)) else round(float(x), 4)


def session_frames(minute: pd.DataFrame, five: pd.DataFrame | None, sessions: set, need_1m: set) -> dict:
    out = {}
    days = sorted(minute.session_end_date.unique())
    prev = {d: days[i - 1] if i else None for i, d in enumerate(days)}
    daily = {d: (float(g.high.max()), float(g.low.min()), g.selected_contract.iloc[0]) for d, g in minute.groupby("session_end_date")}
    for day in sorted(sessions):
        m = minute[minute.session_end_date.eq(day)]
        if m.empty:
            continue
        hhmm = lambda t: t.strftime("%H:%M")
        f5 = m.set_index("bar_start_et").resample("5min", label="left", closed="left").agg(
            {"open": "first", "high": "max", "low": "min", "close": "last"}).dropna()
        bars5 = [[hhmm(t), r2(r.open), r2(r.high), r2(r.low), r2(r.close)] for t, r in f5.iterrows()]
        ema20 = ema50 = None
        if five is not None:
            fv = five[five.session_end_date.eq(day)]
            if len(fv):
                lut = {hhmm(t - pd.Timedelta(minutes=5)): (r2(a), r2(b)) for t, a, b in zip(fv.bar_end_et, fv.ema20, fv.ema50)}
                ema20 = [lut.get(b[0], (None, None))[0] for b in bars5]
                ema50 = [lut.get(b[0], (None, None))[1] for b in bars5]
        p = prev.get(day)
        prior = None
        if p and daily[p][2] == daily[day][2]:
            prior = {"high": r2(daily[p][0]), "low": r2(daily[p][1])}
        rec = {"contract": str(m.selected_contract.iloc[0]), "bars5": bars5, "ema20": ema20, "ema50": ema50,
               "or": {"high": r2(m.iloc[:15].high.max()), "low": r2(m.iloc[:15].low.min())}, "prior": prior}
        if day in need_1m:
            rec["bars1"] = [[hhmm(t), r2(o), r2(h), r2(l), r2(c)] for t, o, h, l, c in
                            zip(m.bar_start_et, m.open, m.high, m.low, m.close)]
        out[str(day)] = rec
    return out


def flags(t: dict, atr: float | None, tick: float) -> list:
    out = []
    risk = abs(t["entry"] - t["stop"]) if t.get("stop") is not None else None
    if risk and atr and atr > 0:
        if risk / atr > 2.0:
            out.append("WIDE_STOP")
        if risk / atr < 0.4:
            out.append("TIGHT_STOP")
    if atr and t.get("signal_close") is not None and abs(t["entry"] - t["signal_close"]) / atr > 0.2:
        out.append("CHASED_ENTRY")
    if t.get("ambiguous"):
        out.append("STOP_TARGET_SAME_MINUTE")
    if risk and t.get("mfe") is not None and t["mfe"] >= risk and t["r"] is not None and t["r"] < 0:
        out.append("WAS_PLUS_1R_THEN_LOST")
    if t.get("reason", "").startswith("FORCED_FLAT"):
        out.append("TIME_EXIT")
    if t.get("minutes") is not None and t["minutes"] <= 5 and t["r"] is not None and t["r"] < 0:
        out.append("STOPPED_WITHIN_5MIN")
    if risk and t.get("avail") is not None and t["avail"] >= 2 * risk and t["r"] is not None and t["r"] < 0:
        out.append("MISSED_2R_MOVE")
    return out


def minutes_between(a: str, b: str) -> int | None:
    try:
        return int((pd.Timestamp(b) - pd.Timestamp(a)).total_seconds() // 60)
    except Exception:
        return None


def trade_first(engine) -> tuple[list, list, dict]:
    strategies, trades, sessions_by_market = [], [], defaultdict(lambda: {"sessions": set(), "need1": set()})
    for market, base in (("MNQ", TFM), ("MES", TFM), ("NQ", TF1), ("ES", TF1), ("M2K", TF1)):
        for cfg in engine.CONFIGS:
            c = cfg["id"]
            d = base / "results" / market / c
            if not d.exists():
                continue
            dec = pd.read_csv(d / "slip1/decisions.csv")
            tr = pd.read_csv(d / "slip1/trades.csv") if (d / "slip1/trades.csv").stat().st_size > 2 else pd.DataFrame()
            m1 = json.loads((d / "slip1/metrics.json").read_text())
            m3 = json.loads((d / "slip3/metrics.json").read_text())
            sid = f"TF-{market}-{c}"
            strategies.append({"id": sid, "market": market, "config": c, "group": "trade_first", **RULES[c], "common": COMMON,
                               "metrics": {"trades": m1.get("trades"), "net": r2(m1.get("net_profit")), "pf": r2(m1.get("profit_factor")) if isinstance(m1.get("profit_factor"), (int, float)) else m1.get("profit_factor"),
                                           "avg_r": r2(m1.get("average_net_r")), "max_dd": r2(m1.get("closed_trade_max_drawdown")),
                                           "streak": m1.get("worst_losing_streak"), "stress_net": r2(m3.get("net_profit")),
                                           "mll": m1.get("topstep_mll_status")},
                               "funnel": dict(Counter(dec["disposition"].astype(str))), "source": str(d.relative_to(ROOT))})
            atr_by_sig = {(str(r.session), str(r.signal_time)): float(r.atr) for r in dec.itertuples()}
            close_by_sig = {(str(r.session), str(r.signal_time)): float(r.signal_close) for r in dec.itertuples()}
            for r in dec.itertuples():
                sessions_by_market[market]["sessions"].add(str(r.session))
            for r in tr.itertuples():
                key = (str(r.session), str(r.signal_time))
                t = {"sid": sid, "market": market, "session": str(r.session), "dir": int(r.direction),
                     "signal_time": str(r.signal_time), "entry_time": str(r.entry_time), "exit_time": str(r.exit_time),
                     "entry": float(r.entry), "stop": float(r.initial_stop),
                     "target": None if pd.isna(r.target) else float(r.target), "exit": float(r.exit), "reason": str(r.exit_reason),
                     "qty": int(r.quantity), "net": r2(r.net_pnl), "r": r2(r.net_r), "mfe": r2(r.mfe_lower_points),
                     "mae": r2(r.mae_lower_points), "avail": r2(r.session_available_mfe_points),
                     "ambiguous": int(r.ambiguous_stop_target), "atr": r2(atr_by_sig.get(key)), "signal_close": close_by_sig.get(key),
                     "minutes": minutes_between(str(r.entry_time), str(r.exit_time)), "regime": str(r.volatility_regime)}
                t["flags"] = flags(t, t["atr"], TICK[market])
                trades.append(t)
                if RULES[c]["tf"] == 1:
                    sessions_by_market[market]["need1"].add(str(r.session))
            # every signal (taken or not) for the chart markers
            for r in dec.itertuples():
                trades.append({"sid": sid, "market": market, "session": str(r.session), "signal_only": True,
                               "signal_time": str(r.signal_time), "dir": int(r.direction), "disposition": str(r.disposition),
                               "stop": r2(r.stop), "signal_close": r2(r.signal_close)})
    return strategies, trades, sessions_by_market


def htf_v2() -> tuple[list, list, dict]:
    strategies, trades, sess = [], [], defaultdict(lambda: {"sessions": set(), "need1": set()})
    for market, folder in (("MNQ", "mnq_htf_v2"), ("MES", "mes_htf_v2")):
        for run in sorted((CR / folder / "runs").glob("*")):
            base = json.loads((run / "base.json").read_text())
            stress = json.loads((run / "stress_3_tick.json").read_text()) if (run / "stress_3_tick.json").exists() else {}
            sid, parts = run.name, run.name.split("-")
            fam, tf, ex = parts[4], int(parts[5]), parts[6]
            met = base.get("metrics", {})
            name = {"OR_RETEST": "OR15 breakout + retest", "TREND_PULLBACK": "EMA20 pullback", "STRUCTURE_RECLAIM": "15m swing level sweep & reclaim"}[fam]
            strategies.append({"id": sid, "market": market, "config": f"{fam} {tf}m {ex}", "group": "htf_v2",
                               "family": "Higher-timeframe filtered", "name": f"{name} ({tf}m entry, {ex} target)", "tf": tf,
                               "steps": ["1h trend must agree: close > EMA20 > EMA50 and EMA50 rising over 3 hours (shorts mirror).",
                                         "15m structure must agree: two rising swing lows and close above 15m EMA20 (shorts mirror).",
                                         {"OR_RETEST": "Entry: OR15 breakout, then a retest bar that touches the edge, closes beyond it with a candle in the trade direction, within 45 min. Cancels only on a close beyond the opposite edge.",
                                          "TREND_PULLBACK": "Entry: previous close beyond EMA20, this bar tags EMA20 and closes back beyond it with a trend-direction candle.",
                                          "STRUCTURE_RECLAIM": "Entry: a bar sweeps 1 tick through the last 15m swing low/high and closes back 1 tick beyond it."}[fam],
                                         f"Stop: beyond the signal bar / 15m swing level (1 tick). Target: {ex}.",
                                         "NOTE: frozen signals skip the 10:00 bar on 15m charts (known defect, kept for reproducibility)."],
                               "common": ["Signals 09:50-11:30 ET; replay_bar_ioc_v1-equivalent fills; 1 contract."],
                               "metrics": {"trades": met.get("trades"), "net": r2(met.get("net_profit")), "pf": met.get("profit_factor"),
                                           "avg_r": r2(met.get("average_net_r")), "max_dd": r2(met.get("closed_trade_max_drawdown")),
                                           "streak": met.get("worst_losing_streak"), "stress_net": r2((stress.get("metrics") or {}).get("net_profit")),
                                           "mll": base.get("account_status")},
                               "funnel": dict(Counter(str(d.get("disposition") or d.get("reason")) for d in base.get("decisions", []))),
                               "source": str(run.relative_to(ROOT))})
            tr = pd.read_csv(run / "trades.csv") if (run / "trades.csv").stat().st_size > 2 else pd.DataFrame()
            for r in tr.itertuples():
                t = {"sid": sid, "market": market, "session": str(r.session), "dir": int(r.direction),
                     "signal_time": str(r.signal_time), "entry_time": str(r.entry_time), "exit_time": str(r.exit_time),
                     "entry": float(r.entry), "stop": float(r.initial_stop), "target": None if pd.isna(r.target) else float(r.target),
                     "exit": float(r.exit), "reason": str(r.exit_reason), "qty": int(r.quantity), "net": r2(r.net_pnl), "r": r2(r.net_r),
                     "minutes": minutes_between(str(r.entry_time), str(r.exit_time))}
                t["flags"] = flags(t, None, TICK[market])
                trades.append(t)
                sess[market]["sessions"].add(str(r.session))
    return strategies, trades, sess


def orb_owner() -> tuple[list, list, dict]:
    ref = json.loads((ROOT / "reports/tradingview_packets/orb_owner_parity_v1/reference.json").read_text())
    sigs = {s["sig"]: s for s in ref["signals"]}
    sid = "ORB-OWNER-A-MNQ"
    strategies = [{"id": sid, "market": "MNQ", "config": "Owner A", "group": "orb_owner", "family": "Opening range",
                   "name": "Your ORB method, variant A (price confirmation, structural target)", "tf": 5,
                   "steps": ["Opening range = 09:30-09:44 ET (all 15 minutes required).",
                             "Breakout: a 5m bar ending 09:50-11:30 closes 1 tick beyond the range.",
                             "Retest: one of the next 6 bars touches the level (+/-1 tick) and closes beyond it. A close back inside the range cancels.",
                             "Stop: 1 tick beyond the retest bar's extreme.",
                             "Target: nearest structure (prior-session high/low, confirmed 5m swing pivots of the last 3 sessions), at least 4 ticks away.",
                             "Skip if R:R < 1 (NO_TRADE_RR) or no target exists (NO_TRADE_NO_TARGET). One signal per side per session. Flat 15:45."],
                   "common": ["Resting limit at the retest close +/- 1 tick for one bar; 1 MNQ; $0.61/side; 1 tick slippage."],
                   "metrics": {"trades": len(ref["trades"]), "net": r2(sum(t["net_pnl"] for t in ref["trades"]))},
                   "funnel": {**Counter(s["disposition"] for s in ref["signals"]), **ref["no_trade_counts"]},
                   "source": "reports/tradingview_packets/orb_owner_parity_v1/reference.json"}]
    trades, sess = [], defaultdict(lambda: {"sessions": set(), "need1": set()})
    for t in ref["trades"]:
        s = sigs.get(t["sig"], {})
        risk = abs(t["entry"] - s["stop"]) if s.get("stop") else None
        rec = {"sid": sid, "market": "MNQ", "session": t["entry_time"][:10], "dir": t["direction"],
               "signal_time": t["entry_time"], "entry_time": t["entry_time"], "exit_time": t["exit_time"], "entry": t["entry"],
               "stop": s.get("stop"), "target": s.get("target"), "exit": t["exit"], "reason": t["exit_reason"], "qty": 1,
               "net": r2(t["net_pnl"]), "r": r2(t["net_pnl"] / (risk * 2 + 1.22)) if risk else None, "rr_planned": r2(s.get("rr")),
               "touches": s.get("touches"), "minutes": minutes_between(t["entry_time"], t["exit_time"])}
        rec["flags"] = flags(rec, None, .25)
        trades.append(rec)
        sess["MNQ"]["sessions"].add(rec["session"])
    return strategies, trades, sess


def gold_r1() -> tuple[list, list, dict]:
    strategies, trades, sess = [], [], defaultdict(lambda: {"sessions": set(), "need1": set()})
    for run in sorted((CR / "gold_round_r1_v1/runs").glob("*")):
        tr = json.loads((run / "trades.json").read_text())
        dec = json.loads((run / "decisions.json").read_text()) if (run / "decisions.json").exists() else []
        sid = run.name
        strategies.append({"id": sid, "market": "MGC", "config": sid.split("-")[-2], "group": "gold", "family": "Gold",
                           "name": f"MGC round-number R1 ({sid.split('-')[-2]} target)", "tf": 5,
                           "steps": ["Hypothesis R1 of the gold round-number study (see its preregistration in gold_round_r1_v1).",
                                     "Shown here from its saved ledger: entry, stop, target and exit as recorded."],
                           "common": ["MGC front month, 09:30-15:59 ET development window."],
                           "metrics": {"trades": len(tr), "net": r2(sum(t["net_pnl"] for t in tr)),
                                       "avg_r": r2(np.mean([t["net_r"] for t in tr])) if tr else None},
                           "funnel": dict(Counter(str(d.get("disposition") or d.get("reason") or d.get("status")) for d in dec)) if isinstance(dec, list) else {},
                           "source": str(run.relative_to(ROOT))})
        for t in tr:
            rec = {"sid": sid, "market": "MGC", "session": t["session"], "dir": t["direction"], "signal_time": t["signal_time"],
                   "entry_time": t["entry_time"], "exit_time": t["exit_time"], "entry": t["entry"], "stop": t["initial_stop"],
                   "target": t.get("target"), "exit": t["exit"], "reason": t["exit_reason"], "qty": t["quantity"],
                   "net": r2(t["net_pnl"]), "r": r2(t["net_r"]), "minutes": minutes_between(t["entry_time"], t["exit_time"])}
            rec["flags"] = flags(rec, None, .1)
            trades.append(rec)
            sess["MGC"]["sessions"].add(t["session"])
    return strategies, trades, sess


def main() -> int:
    engine = load_engine()
    strategies, trades = [], []
    need = defaultdict(lambda: {"sessions": set(), "need1": set()})
    for fn in (lambda: trade_first(engine), htf_v2, orb_owner, gold_r1):
        s, t, n = fn()
        strategies += s
        trades += t
        for k, v in n.items():
            need[k]["sessions"] |= v["sessions"]
            need[k]["need1"] |= v["need1"]
    sessions = {}
    for market, want in need.items():
        if market == "MGC":
            p = guard(ROOT / "data/futures/gold_mgc_v1/normalized/MGC_window_0930_1559_front_warmup_dev_v2.csv.gz")
            g = pd.read_csv(p)
            tcol = next(c for c in g.columns if c in ("bar_start_et", "timestamp_et", "ts_et"))
            g["bar_start_et"] = pd.to_datetime(g[tcol], utc=True).dt.tz_convert("America/New_York")
            if "session_end_date" not in g:
                g["session_end_date"] = g.bar_start_et.dt.strftime("%Y-%m-%d")
            if "selected_contract" not in g:
                g["selected_contract"] = g.get("contract", "MGC")
            sessions[market] = session_frames(g, None, want["sessions"], set())
            continue
        minute = pd.read_pickle(snapshot(market))
        five = engine.features(minute)[5]
        sessions[market] = session_frames(minute, five, want["sessions"], want["need1"])
        del minute, five
    data = {"generated": pd.Timestamp.now(tz="America/New_York").isoformat(timespec="minutes"),
            "strategies": strategies, "trades": trades, "sessions": sessions}
    OUT.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, separators=(",", ":"), default=str).replace("</", "<\\/")
    html = (Path(__file__).with_name("strategy_brain_template.html").read_text()).replace("/*__DATA__*/null", payload)
    (OUT / "index.html").write_text(html)
    n_tr = sum(1 for t in trades if not t.get("signal_only"))
    print(f"strategies {len(strategies)} | trades {n_tr} | signals {len(trades) - n_tr} | "
          f"sessions {sum(len(v) for v in sessions.values())} | {(OUT / 'index.html').stat().st_size / 1e6:.1f} MB")
    print(OUT / "index.html")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
