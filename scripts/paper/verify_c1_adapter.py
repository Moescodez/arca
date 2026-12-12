#!/usr/bin/env python3
"""Exact-reproduction check: the C1 on_minute adapter against MNQ-C1's saved development signals and features.

Owner-approved 2026-11-10 ("Approve the build"). Reads the admitted MNQ development snapshot through its binding
(hash-checked), streams it minute by minute into `C1Strategy`, and compares:
  1. every five-minute ATR14 with the saved `features_5m.pkl.gz` (bit-exact);
  2. every signal with the saved `C1/signals.csv` (all decision fields exactly; regime label too).
A reproduction of an existing registered result: no trial, no registry row, no new data, no holdout.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/paper/verify_c1_adapter.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.backtest.replay_engine import MinuteData  # noqa: E402
from src.paper_execution import c1_strategy, environment  # noqa: E402

STUDY = ROOT / "reports/futures/trade_first/micro_extension_v1"
SAVED = STUDY / "results/MNQ"
OUT = ROOT / "reports/paper/c1_adapter_reproduction_v1"
FIELDS = ["session", "contract", "signal_time", "direction", "signal_close", "atr", "stop", "limit", "prior5_volume",
          "setup", "volatility_regime"]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    binding = json.loads((STUDY / "DATA_BINDINGS.json").read_text())["MNQ"]
    snapshot = ROOT / binding["snapshot"]
    if sha(snapshot) != binding["sha256"]:
        raise SystemExit("snapshot hash mismatch: refusing")
    data = MinuteData(pd.read_pickle(snapshot))
    strategy = c1_strategy.C1Strategy(binding["scheduled_sessions"])
    atr_seen, signals = [], []
    original_update = c1_strategy._WilderATR.update

    def tap(self, high, low, close):                     # record every ATR the adapter computes
        value = original_update(self, high, low, close)
        atr_seen.append(value)
        return value

    c1_strategy._WilderATR.update = tap
    try:
        for i in range(data.n):
            s = strategy.on_minute(data.bar(i), lambda *a, **k: None)
            if s:
                signals.append(s)
    finally:
        c1_strategy._WilderATR.update = original_update

    saved_features = pd.read_pickle(SAVED / "features_5m.pkl.gz").sort_values("bar_start_utc", kind="stable")
    saved_atr = saved_features.atr14.tolist()
    atr_ok = len(atr_seen) == len(saved_atr) and all(
        (a != a and b != b) or a == b for a, b in zip(atr_seen, saved_atr))
    atr_maxdiff = max((abs(a - b) for a, b in zip(atr_seen, saved_atr) if a == a and b == b), default=0.0)

    # round_trip: pandas' default fast float parser misreads the last bit of some saved values
    saved = pd.read_csv(SAVED / "C1/signals.csv", float_precision="round_trip").to_dict("records")
    mismatches = []
    for k in range(max(len(saved), len(signals))):
        a = signals[k] if k < len(signals) else None
        b = saved[k] if k < len(saved) else None
        if a is None or b is None:
            mismatches.append({"index": k, "adapter": a and a["signal_time"], "saved": b and b["signal_time"]})
            continue
        diff = {f: (a[f], b[f]) for f in FIELDS if a[f] != b[f]}           # exact equality, no tolerance
        if diff:
            mismatches.append({"index": k, "signal_time": b["signal_time"], "diff": {f: [str(x), str(y)] for f, (x, y) in diff.items()}})
    result = {"verdict": "EXACT" if atr_ok and not mismatches and len(signals) == len(saved) else "MISMATCH",
              "snapshot_sha256": binding["sha256"], "minutes": data.n, "sessions": len(set(data.session)),
              "atr_values": len(atr_seen), "atr_bit_exact": atr_ok, "atr_max_abs_diff": atr_maxdiff,
              "signals_adapter": len(signals), "signals_saved": len(saved), "signal_mismatches": mismatches[:20],
              "adapter_sha256": sha(ROOT / "src/paper_execution/c1_strategy.py"),
              "saved_signals_sha256": sha(SAVED / "C1/signals.csv"),
              "saved_features_sha256": sha(SAVED / "features_5m.pkl.gz"),
              "runtime": environment.runtime(), "runtime_vs_pins": environment.problems(strict=True)}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "verification.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "signal_mismatches"}, indent=2))
    if mismatches:
        print("first mismatches:", json.dumps(mismatches[:3], indent=1))
    return 0 if result["verdict"] == "EXACT" else 1


if __name__ == "__main__":
    raise SystemExit(main())
