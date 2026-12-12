#!/usr/bin/env python3
"""Independent verification of the gold event-clock replay.

1. Coverage of the clock: every minute of the snapshot is ticked, one event chain per run.
2. Trades re-checked against the snapshot's own minutes (entry open + 1 tick, exit consistent with its minute,
   P&L and fees, ticks, risk cap, session window, 16:55), independently of both engines.
3. Prefix audit (look-ahead): runs truncated at many cuts must match the full run at the same clock, in both
   coverage modes. A rule reading a later bar of its data changes the chain or fails.
4. Determinism: two full runs give identical chains.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/gold/verify_gold_replay.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/gold"))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

import run_gold_sessions as batch  # noqa: E402
from src.backtest.gold import replay_gold as rg, session_engine as se  # noqa: E402

OUT = ROOT / "reports/futures/claude_research/gold_replay_reproduction_v1"
TICK, POINT, FEE = 0.10, 10.0, 1.92


def close(a, b):
    return abs(a - b) < 1e-6


def check_trades(trades, bars):
    fails = []
    for t in trades:
        d, q = t["direction"], t["quantity"]
        e, x = bars.get((t["session"], t["entry_time"])), bars.get((t["session"], t["exit_time"]))
        if e is None or not close(t["entry"], round(e.open + d * TICK, 1)):
            fails.append((t["hypothesis"], t["entry_time"], "entry")); continue
        ok = {"STOP": (x.low <= t["initial_stop"] + 1e-9 if d == 1 else x.high >= t["initial_stop"] - 1e-9) and close(t["exit"], t["initial_stop"] - d * TICK),
              "STOP_GAP": close(t["exit"], x.open) and d * (x.open - t["initial_stop"]) <= 1e-9,
              "TARGET": (x.high >= t["target"] + TICK - 1e-9 if d == 1 else x.low <= t["target"] - TICK + 1e-9) and close(t["exit"], t["target"]),
              "TIME_EXIT": close(t["exit"], round(x.close - d * TICK, 1))}.get(t["exit_reason"], False) if x is not None else False
        if not ok:
            fails.append((t["hypothesis"], t["entry_time"], "exit:" + t["exit_reason"]))
        if not close(t["net_pnl"], d * (t["exit"] - t["entry"]) * POINT * q - FEE * q) or t["planned_risk_usd"] > 250 + 1e-6 or not 1 <= q <= 10:
            fails.append((t["hypothesis"], t["entry_time"], "pnl_or_risk"))
        if t["exit_time"][11:16] > "16:54" or t["exit_time"] < t["entry_time"]:
            fails.append((t["hypothesis"], t["entry_time"], "exit_time"))
    return fails


def main() -> int:
    adm, table, evaluation, _ = batch.load()
    frame = pd.read_csv(ROOT / adm["snapshot"])
    full = se.Market(frame, table)
    oracle = rg.oracle_from(full)
    data = rg.GoldMinuteData(frame)
    frame["et"] = pd.to_datetime(frame.ts_ns, utc=True).dt.tz_convert("America/New_York")
    bars = {(r.session, r.et.isoformat()): r for r in frame.itertuples()}
    result = {"clock": {}, "trade_checks": {}, "prefix_audit": {}, "determinism": {}}
    fails = []
    for hid in ("G1", "G2", "G3", "G4", "G5", "G6"):
        eng = rg.GoldReplayEngine(data, hid, evaluation, "oracle", oracle).run()
        result["clock"][hid] = {"minutes_ticked": eng.cursor, "minutes_in_snapshot": data.n, "events": eng.seq}
        if eng.cursor != data.n:
            fails.append((hid, "clock did not reach the end"))
        f = check_trades(eng.trades, bars)
        result["trade_checks"][hid] = {"trades": len(eng.trades), "failures": f[:10]}
        fails += f
        again = rg.GoldReplayEngine(data, hid, evaluation, "oracle", oracle).run()
        result["determinism"][hid] = again.chain == eng.chain
        if again.chain != eng.chain:
            fails.append((hid, "non-deterministic"))
    # Prefix audit on G2 (most path-dependent) and G4, in both coverage modes, at cuts across sessions and mid-session.
    rng = np.random.default_rng(20261104)
    cuts = sorted(set(rng.integers(1000, data.n - 1, size=12).tolist()))
    for hid in ("G2", "G4"):
        for mode in ("oracle", "causal"):
            ref = rg.GoldReplayEngine(data, hid, evaluation, mode, oracle if mode == "oracle" else None)
            bad, done = [], 0
            for cut in cuts:
                ref.step(cut - done); done = cut
                part = rg.GoldReplayEngine(rg.GoldMinuteData(frame.iloc[:cut].drop(columns=["et"])), hid, evaluation, mode, oracle if mode == "oracle" else None)
                part.step(cut)
                if part.chain != ref.chain or [t["exit_time"] for t in part.trades] != [t["exit_time"] for t in ref.trades]:
                    bad.append(cut)
            result["prefix_audit"][f"{hid}_{mode}"] = {"cuts": len(cuts), "disagreements": bad}
            fails += [(hid, mode, "prefix", c) for c in bad]
    result["verified"] = not fails
    result["failures"] = fails[:20]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "verification.json").write_text(json.dumps(result, indent=2, default=str) + "\n")
    print(json.dumps(result, indent=1, default=str))
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
