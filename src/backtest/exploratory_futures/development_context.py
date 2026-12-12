"""Development-only context summary from the prior 313-signal audit."""

from __future__ import annotations

import json

import pandas as pd

from src.backtest.futures_acquisition import ROOT
from src.backtest.futures_admission import REPORT_ROOT
from src.research.trading_knowledge_library import search_knowledge


OUT = REPORT_ROOT / "exploratory_next_generation"


def build_development_context() -> dict:
    signals = pd.read_csv(REPORT_ROOT / "futures_exhaustive_signals.csv")
    sessions = pd.read_csv(REPORT_ROOT / "futures_exhaustive_session_decisions.csv")
    signals = signals[signals.split.astype(str) == "development"].copy()
    sessions = sessions[sessions.split.astype(str) == "development"].copy()
    signal_summary = signals.groupby(["candidate_id", "product", "direction", "disposition"]).size().rename("count").reset_index()
    rejection_summary = sessions[sessions.status != "trade_closed"].groupby(
        ["candidate_id", "product", "first_failing_condition"], dropna=False
    ).size().rename("sessions").reset_index()
    queries = {}
    for name, query in {
        "liquidity_sweeps": "significant reference points failed breakout liquidity",
        "opening_range_continuation": "volume confirmation breakout market structure",
        "vwap_mean_reversion": "mean reversion reference points risk assumptions",
    }.items():
        found = search_knowledge(query, limit=5)
        queries[name] = [{"concept_id": row["concept_id"], "name": row["name"],
                          "claim_type": row["claim_type"],
                          "evidence_status": row.get("evidence_status", "primary_local_paraphrase"),
                          "testable": row["testable"]} for row in found["results"]]
    payload = {
        "schema_version": "exploratory_development_context_v1",
        "partition": "development_only",
        "prior_raw_signal_rows": len(signals),
        "signal_summary": signal_summary.to_dict("records"),
        "first_rejection_summary": rejection_summary.to_dict("records"),
        "knowledge_queries": queries,
        "interpretation_guardrail": "Counts describe occurrence and rejection only; rejected setups were not assigned hypothetical profitability.",
        "validation_status": "SEALED_NOT_EVALUATED", "holdout_status": "SEALED_NOT_EVALUATED",
        "broker_execution_enabled": False,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    output = OUT / "development_context.json"
    output.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    payload["report_path"] = str(output.relative_to(ROOT))
    return payload


if __name__ == "__main__":
    print(json.dumps(build_development_context(), indent=2))
