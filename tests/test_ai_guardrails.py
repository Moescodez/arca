"""Tests for AI research guardrails."""

from src.research.ai_guardrails import apply_guardrails


def _base_packet(**overrides):
    pkt = {
        "ticker": "PLTR",
        "hard_gate_status": {"blocked": False, "block_reasons": []},
        "automatic_evidence": {
            "risk_plan": {
                "target_price": 30.0,
                "invalidation_level": 22.0,
                "rr_ratio": 2.5,
            }
        },
        "source_agreement": {"status": "OK"},
        "options_realism": {"chain_available": True, "manual_contract_review_required": False},
    }
    pkt.update(overrides)
    return pkt


def _base_output(**overrides):
    out = {
        "ticker": "PLTR",
        "research_quality_label": "Usable With Manual Review",
        "strategy_fit_label": "Partial Fit",
        "final_research_label": "Usable With Manual Review",
        "can_be_promoted": False,
        "hard_gate_respected": True,
        "summary": "Research review only.",
        "evidence_strengths": ["Fundamentals desk populated (Strong Foundation)"],
        "evidence_weaknesses": [],
        "missing_data": [],
        "manual_review_questions": [],
    }
    out.update(overrides)
    return out


def test_forbidden_language_downgrades_label():
    out, warnings = apply_guardrails(
        _base_output(summary="You should buy this stock now"),
        _base_packet(),
    )
    assert any("forbidden" in w for w in warnings)
    assert out["final_research_label"] != "Strong Research Candidate"
    assert "buy" not in out.get("summary", "").lower() or out["ai_output_status"] == "corrected_by_guardrail"


def test_blocked_packet_cannot_be_strong():
    packet = _base_packet(hard_gate_status={"blocked": True, "block_reasons": ["BAD_RISK"]})
    out, warnings = apply_guardrails(
        _base_output(
            research_quality_label="Strong Research Candidate",
            final_research_label="Strong Research Candidate",
            can_be_promoted=True,
        ),
        packet,
    )
    assert out["final_research_label"] == "Blocked"
    assert out["can_be_promoted"] is False
    assert any("hard_gate" in w for w in warnings)


def test_missing_target_blocks_strong_label():
    packet = _base_packet(
        automatic_evidence={"risk_plan": {"invalidation_level": 20.0, "rr_ratio": None}}
    )
    out, warnings = apply_guardrails(
        _base_output(final_research_label="Strong Research Candidate"),
        packet,
    )
    assert out["final_research_label"] != "Strong Research Candidate"
    assert any("missing_risk_plan" in w for w in warnings)


def test_source_conflict_adds_manual_review():
    packet = _base_packet(source_agreement={"status": "Conflict"})
    out, warnings = apply_guardrails(_base_output(), packet)
    assert any("source_conflict" in w for w in warnings)
    assert any("conflict" in q.lower() for q in out.get("manual_review_questions", []))


def test_manual_options_blocks_contract_confidence():
    packet = _base_packet(
        options_realism={"chain_available": False, "manual_contract_review_required": True}
    )
    out, warnings = apply_guardrails(
        _base_output(summary="High confidence in the 25 strike call for June."),
        packet,
    )
    assert any("options_manual" in w for w in warnings)
