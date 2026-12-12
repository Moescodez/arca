"""Tests for swing research dashboard scoring."""

from src.app.research_dashboard import build_research_row, compute_swing_thesis


def _sample_record(**overrides):
    base = {
        "ticker": "META",
        "sector": "Technology",
        "setup_label": "A",
        "trade_allowed": False,
        "discount_label": "Near Support",
        "company_evaluation_label": "Strong Foundation",
        "eps_surprise_label": "Beat",
        "key_levels": {"support": [580.0]},
        "analyst_reports": {
            "fundamentals": {"foundation_label": "Strong Foundation", "fundamentals_score": 82},
            "technical": {"technical_grade": "A", "technical_bias": "long"},
            "catalyst_quartr": {"catalyst_score": 76, "catalyst_label": "Supportive"},
            "backtest": {"backtest_edge_label": "INSUFFICIENT"},
            "research_board": {
                "research_classification": "Avoid / Poor Evidence",
                "analyst_consensus": "Limited",
            },
        },
    }
    base.update(overrides)
    return base


def test_swing_thesis_ignores_daily_risk_gate():
    thesis = compute_swing_thesis(_sample_record())
    assert thesis["thesis_score"] >= 50
    assert thesis["thesis_grade"] in ("High Conviction", "Mixed / Research")


def test_build_research_row_includes_daily_gate_separately():
    row = build_research_row(_sample_record())
    assert row["daily_risk_gate"] == "BLOCKED"
    assert row["thesis_score"] >= 50
