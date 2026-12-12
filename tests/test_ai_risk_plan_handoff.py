"""RISKPLAN1-DEEP — AI evaluator reads valid risk plans."""

from __future__ import annotations

from src.research.ai_research_evaluator import rules_only_evaluate


def _packet_with_risk_plan(**rp_overrides):
    rp = {
        "target_price": 112.0,
        "invalidation_price": 96.0,
        "estimated_rr": 3.0,
        "risk_plan_type": "watchlist_only",
        "risk_label": "GOOD_RISK",
        "target_source": "resistance",
    }
    rp.update(rp_overrides)
    return {
        "ticker": "PLTR",
        "hard_gate_status": {"blocked": True, "block_reasons": ["risk_plan_watchlist_only"], "trade_allowed": False},
        "automatic_evidence": {
            "desks": {
                "fundamentals": {"foundation_label": "Strong Foundation"},
                "technical": {"technical_grade": "B", "technical_bias": "bullish"},
                "catalyst_quartr": {"catalyst_label": "Supportive"},
                "backtest": {"backtest_edge_label": "INSUFFICIENT"},
                "risk": {"risk_label": "OK"},
            },
            "risk_plan": rp,
        },
        "data_coverage": {"missing_fields": []},
        "missing_fields": [],
        "source_agreement": {"status": "OK"},
        "options_realism": {"chain_available": False, "manual_contract_review_required": True},
        "thesis_draft": {"thesis_grade": "Mixed Conviction"},
        "data_status": "OK",
    }


class TestAiRiskPlanHandoff:
    def test_ai_reads_valid_risk_plan_no_missing_target(self):
        ev = rules_only_evaluate(_packet_with_risk_plan())
        missing = ev.get("missing_data") or []
        assert "risk_plan.target_price" not in missing

    def test_watchlist_only_not_strong_candidate(self):
        ev = rules_only_evaluate(_packet_with_risk_plan())
        assert ev["final_research_label"] != "Strong Research Candidate"

    def test_diagnostic_only_still_missing_target(self):
        pkt = _packet_with_risk_plan(
            target_price=None,
            invalidation_price=None,
            estimated_rr=None,
            risk_plan_type="diagnostic_only",
        )
        ev = rules_only_evaluate(pkt)
        blob = str(ev.get("evidence_weaknesses") or []) + str(ev.get("missing_data") or [])
        assert "target" in blob.lower() or "invalidation" in blob.lower()

    def test_no_buy_sell_in_evaluation(self):
        ev = rules_only_evaluate(_packet_with_risk_plan())
        blob = str(ev).lower()
        assert " buy " not in blob
        assert " sell " not in blob
