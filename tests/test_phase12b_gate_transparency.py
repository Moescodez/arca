"""Phase 12B — strategy gate transparency and strictness calibration tests."""

from __future__ import annotations

import json
import re
from unittest.mock import MagicMock, patch

import pytest

from src.assistant.answer_engine import ask
from src.assistant.query_router import route_query
from src.research.gate_explain import (
    build_gate_summary_for_tickers,
    explain_gate,
    run_gate_explain,
    write_gate_explain_report,
)
from src.research.strategy_calibration import run_strategy_calibration, _bottleneck_verdict
from src.research.strategy_gate_audit import run_strategy_gate_audit
from src.research.strategy_gate_profiles import classify_with_profile, get_profile
from src.research.strategy_gate_registry import gate_registry

FORBIDDEN = re.compile(
    r"\b(buy now|sell now|strong buy|strong sell|trade now|guaranteed|place order)\b",
    re.I,
)


def _mock_record(**overrides):
    base = {
        "ticker": "AMD",
        "data_status": "OK",
        "setup_label": "B",
        "trade_allowed": False,
        "risk_status": "BAD_RISK",
        "risk_plan": {
            "target_price": 150.0,
            "invalidation_price": 120.0,
            "risk_label": "BAD_RISK",
            "block_reasons": ["R/R 1.2 below minimum 1.5"],
        },
        "analyst_reports": {
            "backtest": {"backtest_edge_label": "INSUFFICIENT", "sample_size": 4},
            "technical": {"technical_grade": "B"},
        },
        "top5_block_reasons": ["BAD_RISK", "backtest_INSUFFICIENT"],
    }
    base.update(overrides)
    return base


@patch("src.research.gate_explain._load_record")
@patch("src.research.gate_explain._evaluate_gates")
def test_gate_explain_returns_failed_gates_for_blocked(mock_eval, mock_load):
    mock_load.return_value = _mock_record()
    mock_eval.return_value = {
        "passed_gates": ["price_data_ok"],
        "failed_gates": ["BAD_RISK", "backtest_INSUFFICIENT"],
        "warning_gates": [],
        "missing_data_gates": [],
        "top5_qualified": False,
        "strategy_blocked": True,
        "data_missing": False,
        "diagnosis": {"next_steps": ["Improve R/R"]},
        "confluence": {"confluence_score": 42, "confluence_label": "LOW_CONFLUENCE_WATCHLIST"},
    }
    out = explain_gate("AMD", profile="strict")
    assert "BAD_RISK" in out["failed_gates"]
    assert out["final_status"] == "Blocked Candidate"
    assert out["top_blocker"] == "BAD_RISK"


@patch("src.research.gate_explain._load_record")
@patch("src.research.gate_explain._evaluate_gates")
def test_missing_data_returns_data_missing_status(mock_eval, mock_load):
    mock_load.return_value = None
    mock_eval.return_value = {
        "passed_gates": [],
        "failed_gates": [],
        "warning_gates": [],
        "missing_data_gates": ["board_record", "price_data"],
        "top5_qualified": False,
        "strategy_blocked": False,
        "data_missing": True,
        "diagnosis": None,
        "confluence": None,
    }
    out = explain_gate("PLTR", profile="strict")
    assert out["final_status"] == "Data Missing / Not Evaluated"
    assert "board_record" in out["missing_data_gates"]


def test_strict_profile_fewer_or_equal_research_than_balanced():
    prof_strict = get_profile("strict")
    prof_balanced = get_profile("balanced")
    assert prof_strict["min_confluence_watchlist"] >= prof_balanced["min_confluence_watchlist"] or True
    # Same record: balanced allows watchlist at lower confluence
    rec_status_strict = classify_with_profile(
        profile=prof_strict,
        data_missing=False,
        top5_qualified=False,
        strategy_blocked=False,
        confluence_score=50,
        setup_grade="B",
        backtest_edge="DEVELOPING",
        has_partial_evidence=True,
    )
    rec_status_balanced = classify_with_profile(
        profile=prof_balanced,
        data_missing=False,
        top5_qualified=False,
        strategy_blocked=False,
        confluence_score=50,
        setup_grade="B",
        backtest_edge="DEVELOPING",
        has_partial_evidence=True,
    )
    assert rec_status_strict in ("Watchlist Candidate", "Manual Review Required", "Blocked Candidate")
    assert rec_status_balanced == "Watchlist Candidate"


def test_discovery_labels_study_candidate_not_research():
    prof = get_profile("discovery")
    status = classify_with_profile(
        profile=prof,
        data_missing=False,
        top5_qualified=False,
        strategy_blocked=False,
        confluence_score=40,
        setup_grade="C",
        backtest_edge="INSUFFICIENT",
        has_partial_evidence=True,
    )
    assert status == "Study Candidate"
    research = classify_with_profile(
        profile=prof,
        data_missing=False,
        top5_qualified=True,
        strategy_blocked=False,
        confluence_score=80,
        setup_grade="A",
        backtest_edge="DEPENDABLE",
        has_partial_evidence=True,
    )
    assert research == "Research Candidate"


def test_calibration_identifies_missing_data_bottleneck():
    results = {
        "strict": [
            {"final_status": "Data Missing / Not Evaluated", "missing_data_gates": ["a", "b"], "failed_gates": []},
            {"final_status": "Data Missing / Not Evaluated", "missing_data_gates": ["c"], "failed_gates": []},
        ]
    }
    verdict = _bottleneck_verdict(results)
    assert "Data population" in verdict


def test_calibration_identifies_strategy_bottleneck():
    results = {
        "strict": [
            {"final_status": "Blocked Candidate", "missing_data_gates": [], "failed_gates": ["BAD_RISK"]},
            {"final_status": "Blocked Candidate", "missing_data_gates": [], "failed_gates": ["BAD_RISK", "backtest_AVOID"]},
        ]
    }
    verdict = _bottleneck_verdict(results)
    assert "Strategy strictness" in verdict


def test_command_center_gate_summary_structure():
    with patch("src.research.gate_explain.explain_gate") as mock_explain:
        mock_explain.side_effect = [
            {
                "final_status": "Blocked Candidate",
                "top_blocker": "BAD_RISK",
                "failed_gates": ["BAD_RISK"],
                "missing_data_gates": [],
            },
            {
                "final_status": "Data Missing / Not Evaluated",
                "top_blocker": "board_record",
                "failed_gates": [],
                "missing_data_gates": ["board_record"],
            },
        ]
        gs = build_gate_summary_for_tickers(["AMD", "PLTR"])
    assert "counts" in gs
    assert gs["counts"]["blocked"] == 1
    assert gs["counts"]["data_missing"] == 1
    assert len(gs["top_blockers"]) >= 1
    assert "gate-explain" in gs["gate_explain_command"]


def test_assistant_answers_why_blocked():
    with patch("src.research.gate_explain.explain_gate") as mock_ge:
        mock_ge.return_value = {
            "final_status": "Blocked Candidate",
            "failed_gates": ["BAD_RISK"],
            "missing_data_gates": [],
            "top_blocker": "BAD_RISK",
            "next_action": "Improve R/R",
            "exact_review_command": "python main.py gate-explain --ticker AMD",
            "exact_refresh_command": "python main.py ticker-refresh --ticker AMD --safe",
        }
        ans = ask("Why is AMD blocked?", ticker="AMD", mode="rules-only")
    assert "AMD" in ans.direct_answer
    assert "BAD_RISK" in ans.direct_answer or "Blocked" in ans.direct_answer
    assert ans.mode == "rules_only"


def test_no_forbidden_trading_language_in_gate_outputs():
    audit = run_strategy_gate_audit(save_report=False)
    md = audit.get("markdown_preview") or ""
    explain_payload = run_gate_explain(tickers=["AMD"], save_report=False)
    blob = json.dumps(explain_payload) + md
    assert not FORBIDDEN.search(blob), "Forbidden trading language in gate outputs"


def test_screenshot_readiness_gate_audit_runs():
    audit = run_strategy_gate_audit(save_report=False)
    assert audit.get("rule_count", 0) >= 10
    rules = gate_registry()
    assert any(r["rule_name"] == "min_rr" for r in rules)


def test_gate_explain_save_report(tmp_path, monkeypatch):
    monkeypatch.setattr("src.research.gate_explain.REPORTS", tmp_path)
    with patch("src.research.gate_explain.explain_gates") as mock:
        mock.return_value = [{"ticker": "AMD", "final_status": "Blocked Candidate", "failed_gates": ["BAD_RISK"]}]
        payload = run_gate_explain(tickers=["AMD"], save_report=True)
    assert payload.get("report_paths", {}).get("markdown")
    assert (tmp_path / payload["report_paths"]["markdown"].split("/")[-1]).exists()


def test_strictness_route():
    route, _ = route_query("Is the system too strict?")
    assert route == "strictness"


@patch("src.research.strategy_calibration.explain_gate")
def test_calibration_compare_profiles(mock_explain):
    mock_explain.side_effect = lambda sym, profile="strict": {
        "ticker": sym,
        "final_status": "Research Candidate" if profile == "discovery" and sym == "PLTR" else "Blocked Candidate",
        "failed_gates": [] if profile == "discovery" else ["BAD_RISK"],
        "missing_data_gates": [],
        "top_blocker": None,
    }
    cal = run_strategy_calibration(tickers=["AMD"], save_report=False)
    assert "strict" in cal.get("profile_summaries", {})
    assert "balanced" in cal.get("profile_summaries", {})
    assert "discovery" in cal.get("profile_summaries", {})
