#!/usr/bin/env python3
"""Acceptance test: the event-clock gold replay must reproduce all 264 saved G1-G6 trades exactly.

Runs each hypothesis through GoldReplayEngine (gold_batch_compat_v1, coverage oracle) over the admitted v3 snapshot,
then compares every trade field with reports/futures/claude_research/gold_sessions_v1. Also compares account breach,
decision outcomes for every signal, and MFE/MAE with the P1 measurements. Reads saved evidence; changes none.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/reproduce_gold_replay.py [G1 ...]
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/gold"))

import pandas as pd  # noqa: E402

import run_gold_sessions as batch  # noqa: E402
from src.backtest.gold import replay_gold as rg, session_engine as se  # noqa: E402

CR = ROOT / "reports/futures/claude_research"
OUT = CR / "gold_replay_reproduction_v1"
FIELDS = ["session", "hypothesis", "contract", "direction", "signal_time", "entry_time", "exit_time", "entry", "initial_stop", "target", "exit",
          "exit_reason", "quantity", "gross_pnl", "fees", "net_pnl", "initial_risk_usd", "net_r", "planned_risk_usd", "cumulative_net"]
SIGNAL_REASONS = {"FILLED", "RISK_OR_LIQUIDITY_CAP", "LIQUIDITY_CAP_REJECTED", "ACCOUNT_CLOSED", "NONPOSITIVE_STOP_DISTANCE",
                  "ENTRY_MINUTE_MISSING", "GAP_INVALIDATED_STOP", "TARGET_INVALID"}


def same(a, b):
    if isinstance(a, float) or isinstance(b, float):
        return a is not None and b is not None and abs(a - b) <= 1e-9
    return a == b


def main(hids) -> int:
    adm, table, evaluation, _ = batch.load()
    frame = pd.read_csv(ROOT / adm["snapshot"])
    full = se.Market(frame, table)
    data = rg.GoldMinuteData(frame)
    p1 = pd.read_csv(CR / "gold_p1_excursions_v1/trades_with_excursions.csv")
    p1 = p1[p1.source == "sessions"].set_index(["config", "session", "entry_time"])
    report, total_diff = {}, 0
    for hid in hids:
        t0 = time.time()
        eng = rg.GoldReplayEngine(data, hid, evaluation, "oracle", rg.oracle_from(full)).run()
        saved = json.loads((CR / f"gold_sessions_v1/runs/TF-GOLD-SESSION-{hid}-v1/result.json").read_text())
        diffs = []
        if len(eng.trades) != len(saved["trades"]):
            diffs.append({"problem": "TRADE_COUNT", "replay": len(eng.trades), "saved": len(saved["trades"])})
        for i, (a, b) in enumerate(zip(eng.trades, saved["trades"])):
            for k in FIELDS:
                if not same(a.get(k), b.get(k)):
                    diffs.append({"trade": i, "session": b["session"], "field": k, "replay": a.get(k), "saved": b.get(k)})
        if eng.account.status != saved["account_status"] or eng.account.breach != saved["account_breach"]:
            diffs.append({"problem": "ACCOUNT", "replay": [eng.account.status, eng.account.breach], "saved": [saved["account_status"], saved["account_breach"]]})
        ours = Counter(d["disposition"] for d in eng.decisions)
        theirs = Counter(d["reason"] for d in saved["decisions"] if d["reason"] in SIGNAL_REASONS)
        if ours != theirs:
            diffs.append({"problem": "SIGNAL_DECISIONS", "replay": dict(ours), "saved": dict(theirs)})
        late = sum(1 for _ in [])  # SIGNAL_SEEN_LATE events are only kept with retain_events
        mfe = []
        for t in eng.trades:
            key = (hid, t["session"], t["entry_time"])
            if key in p1.index:
                row = p1.loc[key]
                r = row.r_points if not hasattr(row.r_points, "iloc") else row.r_points.iloc[0]
                mfe_p1 = (row.mfe_r if not hasattr(row.mfe_r, "iloc") else row.mfe_r.iloc[0]) * r
                mae_p1 = (row.mae_r if not hasattr(row.mae_r, "iloc") else row.mae_r.iloc[0]) * r
                mfe.append(abs(t["replay_mfe_points"] - mfe_p1) <= 1e-6 and abs(t["replay_mae_points"] - mae_p1) <= 1e-6)
        report[hid] = {"trades_replay": len(eng.trades), "trades_saved": len(saved["trades"]), "differences": diffs[:25], "difference_count": len(diffs),
                       "net_replay": sum(t["net_pnl"] for t in eng.trades), "net_saved": sum(t["net_pnl"] for t in saved["trades"]),
                       "account": [eng.account.status, eng.account.breach], "signal_decisions": dict(ours),
                       "mfe_mae_matches_p1": f"{sum(mfe)}/{len(mfe)}", "evidence_chain": eng.chain, "seconds": round(time.time() - t0, 1)}
        total_diff += len(diffs)
        print(f"{'✅' if not diffs else '❌'} {hid}: {len(eng.trades)}/{len(saved['trades'])} trades, {len(diffs)} differences, "
              f"net {report[hid]['net_replay']:.2f} vs {report[hid]['net_saved']:.2f}, MFE/MAE {report[hid]['mfe_mae_matches_p1']}, {report[hid]['seconds']} s", flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    name = "reproduction.json" if len(hids) == 6 else f"reproduction_{'_'.join(hids)}.json"
    (OUT / name).write_text(json.dumps({"model": rg.COMPAT_MODEL, "coverage": "oracle (flagged, non-causal: reproduces the batch engine's gap rule)",
                                        "snapshot_sha256": adm["snapshot_sha256"], "per_hypothesis": report, "total_differences": total_diff,
                                        "trades_total": sum(r["trades_replay"] for r in report.values())}, indent=2, default=str) + "\n")
    return 0 if total_diff == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["G1", "G2", "G3", "G4", "G5", "G6"]))
