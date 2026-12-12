#!/usr/bin/env python3
"""P1: descriptive profit-capture analysis of the 390 existing MGC trades. No strategy is run or changed.

Two kinds of measure, never mixed:
- IN-TRADE (what a trader was exposed to while the position was open): MFE, MAE, capture, give-back, holding time.
- HINDSIGHT (after the exit, unknowable in real time): continuation to 16:55 ET. Diagnostic only, never executable profit.
Excursions are measured in price points and in R (R = entry-to-initial-stop distance). The entry minute's whole
range is included, so in-trade MFE and MAE can overstate what was reachable after the fill.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/p1_excursions.py
"""
from __future__ import annotations

import glob
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import registry_events as events, session_engine as se  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_p1_excursions_v1"
CR = ROOT / "reports/futures/claude_research"


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_trades():
    rows = []
    for f in sorted(glob.glob(str(CR / "gold_mgc_phase1_v1/runs/*/base.json"))):
        cid = Path(f).parent.name
        for t in json.load(open(f))["trades"]:
            rows.append({**{k: t[k] for k in ("session", "direction", "entry", "exit", "initial_stop", "quantity", "net_pnl", "exit_reason", "entry_time", "exit_time")},
                         "source": "phase1", "config": cid.replace("TF-GOLD-MGC-", "").replace("-resting-v2-v1", "")})
    for f in sorted(glob.glob(str(CR / "gold_sessions_v1/runs/*/result.json"))):
        for t in json.load(open(f))["trades"]:
            rows.append({**{k: t[k] for k in ("session", "direction", "entry", "exit", "initial_stop", "quantity", "net_pnl", "exit_reason", "entry_time", "exit_time")},
                         "source": "sessions", "config": t["hypothesis"]})
    return pd.DataFrame(rows)


def regimes(m):
    out, ranges, closes = {}, [], []
    for s in m.order:
        d = m.data[s]
        out[s] = (f"{'high' if ranges[-1] >= sorted(ranges[-20:])[10] else 'low'}_vol_{'up' if closes[-1] > closes[-21] else 'down'}"
                  if len(ranges) >= 21 else "unclassified")
        ranges.append(float(d["high"].max() - d["low"].min())); closes.append(float(d["close"][-1]))
    return out


def window_name(ts_et: pd.Timestamp) -> str:
    minute = ts_et.hour * 60 + ts_et.minute
    if ts_et.hour >= 18 or minute < 3 * 60:
        return "asia"
    if minute < 8 * 60 + 20:
        return "london"
    if minute < 9 * 60 + 30:
        return "comex_open"
    return "us_session"


def measure(m, t):
    d, data = t["direction"], m.data[t["session"]]
    ts = data["ts_ns"]
    a = int(pd.Timestamp(t["entry_time"]).tz_convert("UTC").value)
    b = int(pd.Timestamp(t["exit_time"]).tz_convert("UTC").value)
    i, j = np.searchsorted(ts, a), np.searchsorted(ts, b, "right")
    hi, lo = data["high"][i:j], data["low"][i:j]
    fav = (hi - t["entry"]) if d == 1 else (t["entry"] - lo)
    adv = (t["entry"] - lo) if d == 1 else (hi - t["entry"])
    r = abs(t["entry"] - t["initial_stop"])
    mfe, mae = max(0.0, float(fav.max())), max(0.0, float(adv.max()))
    realised = d * (t["exit"] - t["entry"])
    k_mfe = int(np.argmax(fav))
    flat = se.at(t["session"], "16:55", se.ET)
    p, q = j, np.searchsorted(ts, flat)
    if q > p:
        after_fav = float(((data["high"][p:q] - t["exit"]) if d == 1 else (t["exit"] - data["low"][p:q])).max())
        after_adv = float(((t["exit"] - data["low"][p:q]) if d == 1 else (data["high"][p:q] - t["exit"])).max())
        hold_to_flat = d * (float(data["close"][q - 1]) - t["exit"])
    else:
        after_fav = after_adv = hold_to_flat = 0.0
    return {"r_points": r, "mfe_r": mfe / r, "mae_r": mae / r, "realised_r_gross": realised / r, "net_r": t["net_pnl"] / (r * se.POINT * t["quantity"]),
            "capture": (realised / mfe) if mfe > 0 else None, "giveback_r": (mfe - realised) / r,
            "holding_min": (b - a) / se.MIN + 1, "time_to_mfe_min": (int(ts[i + k_mfe]) - a) / se.MIN,
            "hindsight_continuation_fav_r": max(0.0, after_fav) / r, "hindsight_continuation_adv_r": max(0.0, after_adv) / r,
            "hindsight_hold_to_1655_r": hold_to_flat / r,
            "window": window_name(pd.Timestamp(t["entry_time"]))}


def summary(df):
    if df.empty:
        return {"n": 0}
    return {"n": int(len(df)), "net_r_mean": float(df.net_r.mean()), "net_usd_total": float(df.net_pnl.sum()),
            "mfe_r_median": float(df.mfe_r.median()), "mae_r_median": float(df.mae_r.median()),
            "capture_median": float(df.capture.dropna().median()) if df.capture.notna().any() else None,
            "giveback_r_mean": float(df.giveback_r.mean()), "holding_min_median": float(df.holding_min.median())}


def main() -> int:
    adm = json.loads((CR / "gold_mgc_v1/admission_v3.json").read_text())
    if sha(ROOT / adm["snapshot"]) != adm["snapshot_sha256"]:
        raise SystemExit("⚠️ Snapshot hash changed")
    m = se.Market(pd.read_csv(ROOT / adm["snapshot"]), pd.read_csv(CR / "gold_mgc_v1/admission_sessions_v3.csv"))
    trades = load_trades()
    assert len(trades) == 390, len(trades)
    trades = pd.concat([trades, pd.DataFrame([measure(m, t) for t in trades.to_dict("records")])], axis=1)
    reg = regimes(m)
    trades["regime"] = trades.session.map(reg)
    trades["key"] = trades[["session", "direction", "entry_time", "exit_time", "entry", "exit"]].astype(str).agg("|".join, axis=1)
    unique = trades.drop_duplicates("key")
    winners, losers = unique[unique.net_pnl > 0], unique[unique.net_pnl <= 0]
    bins = pd.cut(unique.holding_min, [0, 15, 30, 60, 120, 240, 1e9], labels=["<=15", "15-30", "30-60", "60-120", "120-240", ">240"])
    res = {
        "trades_all": len(trades), "trades_unique": len(unique), "duplicates_note": "Identical trades across configs (e.g. Phase 1 2R/3R pairs) are counted once in every split below",
        "overall_unique": summary(unique), "by_source": {k: summary(g) for k, g in unique.groupby("source")},
        "by_exit_reason": {k: summary(g) for k, g in unique.groupby("exit_reason")},
        "by_entry_window": {k: summary(g) for k, g in unique.groupby("window")},
        "by_regime_pre_known": {k: summary(g) for k, g in unique.groupby("regime")},
        "by_holding_time": {str(k): {**summary(g), "mae_r_mean": float(g.mae_r.mean()) if len(g) else None} for k, g in unique.groupby(bins, observed=False)},
        "holding_vs_net_r_spearman": float(unique[["holding_min", "net_r"]].corr("spearman").iloc[0, 1]),
        "holding_vs_mae_r_spearman": float(unique[["holding_min", "mae_r"]].corr("spearman").iloc[0, 1]),
        "winners": {"n": len(winners), "capture_median": float(winners.capture.median()), "giveback_r_mean": float(winners.giveback_r.mean()),
                    "time_to_mfe_share_of_hold_median": float((winners.time_to_mfe_min / winners.holding_min).median())},
        "losers": {"n": len(losers), "mfe_r_median": float(losers.mfe_r.median()), "share_reached_1r_before_loss": float((losers.mfe_r >= 1).mean()),
                   "share_reached_0_5r_before_loss": float((losers.mfe_r >= 0.5).mean())},
        "hindsight_after_exit": {
            "label": "HINDSIGHT, not executable: what price did after the exit, to 16:55 ET",
            "winners_continued_ge_1r": float((winners.hindsight_continuation_fav_r >= 1).mean()),
            "winners_reversed_ge_1r_first_measured_as_adverse_ge_1r": float((winners.hindsight_continuation_adv_r >= 1).mean()),
            "winners_hold_to_1655_mean_r": float(winners.hindsight_hold_to_1655_r.mean()),
            "all_hold_to_1655_mean_r": float(unique.hindsight_hold_to_1655_r.mean()),
            "by_exit_reason_hold_to_1655_mean_r": unique.groupby("exit_reason").hindsight_hold_to_1655_r.mean().to_dict(),
            "time_exits_continued_ge_1r": float((unique[unique.exit_reason.isin(["TIME_EXIT", "FORCED_FLAT_1545"])].hindsight_continuation_fav_r >= 1).mean())},
        "limits": ["Descriptive on already-used 2025 development data; nothing here is a tested rule", "Entries have no supported edge",
                   "Entry-minute range included in MFE/MAE", "Hindsight continuation ignores the stop and reversal path after exit",
                   "Splits are many and post hoc: treat any difference as a hypothesis, not a finding"],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    trades.drop(columns=["key"]).to_csv(OUT / "trades_with_excursions.csv", index=False)
    (OUT / "summary.json").write_text(json.dumps(res, indent=2, default=float) + "\n")
    events.record("research_decision", "GOLD-P1-EXCURSIONS-v1", {"instrument": "MGC", "kind": "DESCRIPTIVE_NO_TRIAL", "trades": 390, "unique": len(unique),
                  "summary_sha256": sha(OUT / "summary.json"), "approved": "owner, 2026-11-04"}, source="scripts/gold/p1_excursions.py")
    print(json.dumps(res, indent=1, default=float))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
