#!/usr/bin/env python3
"""Register one owner-run TradingView study before any native result exists.

Claude's TradingView access is view-only, so the owner runs the study and Claude
checks each step on screen. A repeat of the same source and settings is refused.

    .venv/bin/python scripts/register_native_session.py
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import run_htf_market_study as study  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

FOLDER = ROOT / "reports/futures/claude_research/native_session_v1"
PINE = ROOT / "tradingview/pine/tf_htf_repair6_callback_free.pine"
STRATEGY_ID = "TF-NATIVE-HTF-MNQ-TREND_PULLBACK-15-2R-repair6"
QUESTION = ("Without order-fill recalculation, do native MNQ 15m Trend Pullback 2R entries match saved repair5 entries (11 trades, +$250.54) "
            "and local resting-limit entries (11 trades, +$252.54)?")
SETTINGS = {"symbol": "CME_MINI:MNQ1!", "timeframe": "15", "family": "TREND_PULLBACK", "exit": "2R", "execute": True, "coverage_only": False,
            "date_range": "2025-03-17 to 2026-01-02", "deep_backtesting": True, "bar_detalization": "Record what the Properties tab shows",
            "commission_per_contract_per_side": 0.61, "slippage_ticks": 1, "operator": "owner", "observer": "Claude, view-only"}


def main():
    source = w.sha(PINE)
    plan = study.digest({"strategy": STRATEGY_ID, "pine": source, "settings": SETTINGS})
    known = {r.get("parameters", {}).get("plan_sha256") for r in registry.read_registry() if r["event_type"] == "experiment_registration"}
    if plan in known:
        raise SystemExit("⚠️ This native study is already registered. Nothing was changed.")
    w.write(FOLDER / "PROTOCOL.json", {"strategy_id": STRATEGY_ID, "plan_sha256": plan, "question": QUESTION, "pine_path": str(PINE.relative_to(ROOT)), "pine_sha256": source, "settings": SETTINGS,
                                       "acceptance": "Entries are compared before P&L. No result counts unless the coverage receipt passes and the look-ahead banner is absent.",
                                       "compiled": "Not compiled when registered. Compile errors allow only non-economic repairs, recorded as a new source hash.",
                                       "registered_at": datetime.now(timezone.utc).isoformat(), "broker_execution_enabled": False})
    registry.register_experiment(hypothesis=QUESTION, strategy_id=STRATEGY_ID, spec_sha256=source, parameters={"plan_sha256": plan, "settings": SETTINGS}, instrument="CME_MINI:MNQ1!",
                                 timeframe="15m entry, 15m structure, 1h trend", partition=study.PARTITION, status="REGISTERED_NATIVE_PENDING_OWNER",
                                 timestamp=datetime.now(timezone.utc).isoformat(), source=str(FOLDER.relative_to(ROOT)))
    print(f"✅ Registered {STRATEGY_ID}. No native result exists yet.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
