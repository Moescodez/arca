from __future__ import annotations

import json

import pandas as pd

from src.research.rty_market_discovery import OUTPUT_ROOT, _four_state_outcome


def test_four_state_outcome_distinguishes_neither_and_same_bar_ambiguity() -> None:
    base = {
        "session_end_date": ["2026-01-02"] * 4,
        "selected_contract": ["RTYH6"] * 4,
        "close": [100.0, 100.2, 100.4, 100.0],
        "high": [100.2, 100.5, 100.7, 101.1],
        "low": [99.8, 99.7, 99.6, 98.9],
        "atr14": [1.0] * 4,
    }
    frame = pd.DataFrame(base)
    neither = _four_state_outcome(frame.iloc[:3].copy(), 0, "BULLISH", 2)
    ambiguous = _four_state_outcome(frame, 0, "BULLISH", 3)
    assert neither["state"] == "NEITHER"
    assert ambiguous["state"] == "AMBIGUOUS"


def test_rty_discovery_outputs_are_bounded_and_provenanced() -> None:
    result = json.loads((OUTPUT_ROOT / "summary.json").read_text(encoding="utf-8"))
    assert result["coverage"]["admitted_sessions"] == 199
    assert result["coverage"]["timeframes"] == ["1m", "5m", "15m", "1h", "1d"]
    assert result["validation_and_holdout_accessed"] is False
    assert result["broker_execution_enabled"] is False
    assert result["new_backtest_opened"] is False
    assert result["stage1_outcome_audit"]["old_labels_crossing_session_boundary"] > 0
    assert result["stage1_outcome_audit"]["raw_checkpoint_event_rows"] == 15_776
    assert result["stage1_outcome_audit"]["unique_frozen_event_ids"] == 14_791
    assert result["stage1_outcome_audit"]["duplicate_checkpoint_rows_removed"] == 985
    assert result["stage1_outcome_audit"]["old_labels_crossing_session_boundary"] == 1_520
    assert result["robust_corrected_associations"] == 0

    patterns = pd.read_csv(OUTPUT_ROOT / "corrected_pattern_events.csv")
    candle_counts = patterns.loc[patterns.source == "candlestick", "timeframe"].value_counts().to_dict()
    assert candle_counts == {"5m": 1_564, "15m": 445}
    assigned = patterns.loc[(patterns.source == "candlestick") & patterns.control_id.notna()]
    assert assigned.apply(lambda row: str(row.control_id).startswith(f"RTY:{row.timeframe}:"), axis=1).all()
    comparisons = pd.read_csv(OUTPUT_ROOT / "corrected_pattern_comparisons.csv")
    assert (comparisons.event_count == comparisons.control_count).all()

    strategy = result["existing_executable_strategy"]
    assert strategy["sha256"] == "f59ac5e3128bb6ba2d72a136242663f35ee77534706f5c8351fc1f568978f06d"
    assert strategy["metrics"]["trades"] == 16
    assert strategy["metrics"]["net_pnl_usd"] == 2610.0
    assert sum(row["trades"] for row in strategy["chronological_thirds"]) == 16
    assert strategy["disposition"] == "DEFER_CONFIRMATION_INSUFFICIENT_INDEPENDENT_OBSERVATIONS"

    assert (OUTPUT_ROOT / "PLAYBOOK.md").exists()
    assert (OUTPUT_ROOT / "rty_evidence_profile.png").stat().st_size > 10_000
    checksums = json.loads((OUTPUT_ROOT / "checksums.json").read_text(encoding="utf-8"))
    assert len(checksums["files"]) == 6
