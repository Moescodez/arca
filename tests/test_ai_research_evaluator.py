"""Tests for AI research evaluator (rules-only + artifacts)."""

import json
import re
from pathlib import Path
from unittest.mock import patch

import pytest

from src.research.ai_guardrails import apply_guardrails
from src.research.ai_research_evaluator import (
    evaluate_research_packet,
    rules_only_evaluate,
    save_evaluation_artifacts,
)
from src.research.research_packet import build_llm_research_packet


def _sample_packet(**overrides):
    pkt = {
        "ticker": "TEST",
        "hard_gate_status": {
            "blocked": True,
            "block_reasons": ["missing_target", "BAD_RISK"],
            "trade_allowed": False,
        },
        "automatic_evidence": {
            "desks": {
                "fundamentals": {"foundation_label": "Strong Foundation"},
                "technical": {"technical_grade": "B"},
                "catalyst_quartr": {"catalyst_label": "Supportive"},
                "backtest": {"backtest_edge_label": "INSUFFICIENT"},
                "risk": {"risk_label": "BAD_RISK"},
            },
            "risk_plan": {},
        },
        "data_coverage": {"missing_fields": ["risk_plan.target_price"]},
        "missing_fields": ["risk_plan.target_price"],
        "source_agreement": {"status": "OK"},
        "options_realism": {"chain_available": False, "manual_contract_review_required": True},
        "thesis_draft": {"thesis_grade": "Low Conviction"},
        "data_status": "OK",
    }
    pkt.update(overrides)
    return pkt


def test_rules_only_evaluate_blocked_label():
    ev = rules_only_evaluate(_sample_packet())
    assert ev["final_research_label"] == "Blocked"
    assert ev["can_be_promoted"] is False
    assert ev["evaluation_mode"] == "rules-only"


def test_rules_only_no_buy_sell_in_summary():
    ev = rules_only_evaluate(_sample_packet(hard_gate_status={"blocked": False, "block_reasons": []}))
    blob = json.dumps(ev).lower()
    assert " buy " not in blob
    assert " sell " not in blob


def test_evaluate_research_packet_rules_only_mode():
    ev = evaluate_research_packet(_sample_packet(), mode="rules-only")
    assert ev["evaluation_mode"] == "rules-only"
    assert ev["research_only"] is True
    assert "final_research_label" in ev


def test_ai_cannot_override_hard_gate_via_guardrails():
    packet = _sample_packet()
    fake_llm = {
        "final_research_label": "Strong Research Candidate",
        "research_quality_label": "Strong Research Candidate",
        "can_be_promoted": True,
    }
    corrected, warnings = apply_guardrails(fake_llm, packet)
    assert corrected["final_research_label"] == "Blocked"
    assert corrected["can_be_promoted"] is False


def test_save_evaluation_artifacts_schema(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "src.research.ai_research_evaluator.REPORTS",
        tmp_path / "reports",
    )
    monkeypatch.setattr(
        "src.research.ai_research_evaluator.ai_evaluation_path",
        lambda t: tmp_path / "data" / t / "ai_evaluation.json",
    )
    ev = rules_only_evaluate(_sample_packet())
    paths = save_evaluation_artifacts("TEST", ev, _sample_packet())
    assert Path(paths["company_ai_evaluation"]).exists()
    saved = json.loads(Path(paths["company_ai_evaluation"]).read_text())
    assert saved["ticker"] == "TEST"
    md = Path(paths["markdown"]).read_text().lower()
    assert "buy" not in re.findall(r"\bbuy\b", md)
    assert "sell" not in re.findall(r"\bsell\b", md)


def test_dashboard_payload_includes_ai_evaluation_panel():
    from src.app.research_dashboard import _ai_evaluation_panel_html, _load_ai_evaluation_panel

    panel = _load_ai_evaluation_panel("ZZZZNOTICKER")
    html = _ai_evaluation_panel_html(panel, "ZZZZNOTICKER")
    assert "AI Research Evaluation" in html
    assert "ai-research-evaluate" in html


def test_build_packet_from_record_if_available():
    from src.app.research_dashboard import load_latest_research_records

    records, _, _ = load_latest_research_records()
    if not records:
        pytest.skip("No research board JSON available")
    ticker = str(records[0].get("ticker") or "PLTR")
    packet = build_llm_research_packet(ticker)
    assert packet.get("ticker") == ticker.upper()
    assert "hard_gate_status" in packet
    assert "thesis_draft" in packet
