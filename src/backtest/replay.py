"""Reproduce saved pattern evidence from sealed inputs without provider calls."""
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from src.backtest.evidence_validation import validate_pattern_evidence
from src.backtest.execution import METHOD_VERSION, data_fingerprint
from src.backtest.pattern_backtester import PatternBacktestConfig, PatternBacktestEngine

ROOT = Path(__file__).resolve().parents[2]


def replay_saved_backtest(ticker):
    sym = str(ticker).strip().upper()
    if not sym.replace(".", "").replace("-", "").isalnum():
        raise ValueError("Invalid ticker")
    saved = json.loads((ROOT / "data/research/companies" / sym / "strategy_backtests.json").read_text())
    if saved.get("methodology_version") != METHOD_VERSION:
        raise ValueError("Saved backtest uses a legacy methodology; refresh first")
    snapshot = saved["input_snapshot"]
    path = Path(snapshot["path"]).resolve()
    if not path.is_relative_to((ROOT / "reports/backtests" / sym / "inputs").resolve()):
        raise ValueError("Snapshot is outside the ticker input directory")
    if path.stat().st_size > 20_000_000:
        raise ValueError("Snapshot exceeds the replay size budget")
    if hashlib.sha256(path.read_bytes()).hexdigest() != snapshot["sha256"]:
        raise ValueError("Frozen input checksum mismatch")
    frame = pd.read_csv(path, index_col=0, float_precision="round_trip")
    frame.index = pd.to_datetime(frame.index, utc=True)
    if data_fingerprint(frame) != saved["validation"]["data_hash"]:
        raise ValueError("Normalized data fingerprint mismatch")
    config = PatternBacktestConfig(**saved["validation"]["configuration"])
    if config.tickers != [sym] or config.timeframes != ["1d"]:
        raise ValueError("Replay expects a single-ticker daily policy")
    engine = PatternBacktestEngine(fetcher=SimpleNamespace(get_data=lambda *args: frame.copy()))
    trades, missing = engine.run(config)
    if missing:
        raise ValueError("Frozen data did not pass the backtest data checks")
    validation = validate_pattern_evidence(trades, frame, config)
    expected = saved["validation"]
    checks = {"trade_count": validation["sample_size"] == saved["sample_size"],
              "net_expectancy": validation["overall"]["expectancy_r"] == expected["overall"]["expectancy_r"],
              "holdout_metrics": validation["windows"]["holdout"] == expected["windows"]["holdout"],
              "quality_checks": validation["checks"] == expected["checks"],
              "data_hash": validation["data_hash"] == expected["data_hash"]}
    return {"ticker": sym, "status": "reproduced" if all(checks.values()) else "result_changed",
            "checks": checks, "sample_size": len(trades), "source_sha256": snapshot["sha256"],
            "network_calls": 0, "promotion_eligible": validation["promotion_eligible"]}
