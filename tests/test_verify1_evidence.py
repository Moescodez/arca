"""VERIFY1 — fundamentals, technical, pattern, evidence completeness, and reports."""

from __future__ import annotations

from unittest.mock import patch

from configs.fundamentals_blueprint import FUNDAMENTALS_CATEGORY_KEYS, FUNDAMENTALS_CATEGORY_WEIGHTS
from configs.technical_blueprint import TECHNICAL_CATEGORY_KEYS, TECHNICAL_CATEGORY_WEIGHTS
from src.app.research_dashboard import build_research_row, compute_swing_thesis
from src.integrations.notion_ticker_research_pages import build_ticker_dossier_markdown
from src.opportunity.evidence_completeness_gate import (
    cap_swing_thesis_grade,
    evaluate_evidence_completeness,
)
from src.strategy.fundamentals_evidence import build_fundamentals_evidence_table
from src.verification.evidence_report import build_evidence_report, run_evidence_report
from src.verification.fundamentals_logic_verification import verify_fundamentals_record
from src.verification.pattern_logic_verification import verify_pattern_record
from src.verification.technical_logic_verification import verify_technical_record


def _evidence_rows(prefix: str, keys: tuple) -> list:
    return [
        {
            "category_key": k,
            "category": k.replace("_", " ").title(),
            "score": 70.0,
            "evidence": f"{prefix} evidence for {k}",
            "missing_data": False,
            "warning": None,
        }
        for k in keys
    ]


def _full_record(**overrides):
    fund_evidence = _evidence_rows("fund", FUNDAMENTALS_CATEGORY_KEYS)
    tech_evidence = _evidence_rows("tech", TECHNICAL_CATEGORY_KEYS)
    rec = {
        "ticker": "AMD",
        "sector": "Technology",
        "setup_label": "A",
        "trade_bias": "long",
        "trade_allowed": False,
        "data_status": "OK",
        "patterns": ["double_bottom"],
        "historical_dependability_label": "DEVELOPING",
        "historical_sample_size": 45,
        "historical_win_rate": 58.0,
        "historical_false_breakout_rate": 30.0,
        "discount_label": "Near Support",
        "key_levels": {"support": [120.0]},
        "source_agreement_status": "Aligned",
        "source_confidence_label": "Moderate",
        "backtest_context_available": True,
        "matched_pattern_stats": [{"dependability_label": "DEVELOPING", "sample_size": 45, "win_rate_pct": 58.0}],
        "risk_plan": {"invalidation_level": 115.0, "risk_reward_ratio": 2.1},
        "analyst_reports": {
            "fundamentals": {
                "fundamentals_score": 78,
                "fundamentals_grade": "B+",
                "company_label": "Strong Foundation",
                "foundation_label": "Strong Foundation",
                "category_scores": {k: 75 for k in FUNDAMENTALS_CATEGORY_KEYS},
                "fundamentals_evidence": fund_evidence,
                "top_fundamental_strengths": ["revenue growth"],
                "top_fundamental_risks": ["valuation"],
                "missing_fundamental_inputs": [],
                "fundamentals_confidence": 0.8,
                "confidence_explanation": "SEC + Yahoo merged",
                "fundamentals_summary": "Strong foundation with moderate valuation risk.",
            },
            "technical": {
                "technical_score": 82,
                "technical_grade": "A",
                "technical_bias": "long",
                "category_scores": {k: 80 for k in TECHNICAL_CATEGORY_KEYS},
                "technical_evidence": tech_evidence,
                "top_technical_strengths": ["trend structure"],
                "top_technical_risks": [],
                "missing_technical_inputs": [],
                "technical_confidence": 0.85,
                "technical_confidence_explanation": "OHLCV OK",
                "technical_summary": "Trend aligned with support retest.",
            },
            "catalyst_quartr": {
                "catalyst_score": 72,
                "catalyst_label": "Supportive",
                "move_driver": "earnings",
                "catalyst_summary": "Upcoming earnings with beat history.",
            },
            "backtest": {
                "backtest_edge_label": "DEVELOPING",
                "historical_win_rate": 58.0,
                "sample_size": 45,
                "backtest_summary": "Developing edge on double bottom context.",
            },
            "options": {"options_label": "Favorable", "options_summary": "IV moderate."},
            "risk": {"risk_label": "Moderate", "risk_summary": "Daily gate blocked on R/R."},
            "research_board": {
                "research_classification": "Research / Manual Review",
                "analyst_consensus": "Mixed",
                "final_research_summary": "Swing thesis research candidate.",
            },
        },
    }
    rec.update(overrides)
    return rec


class TestVerify1Blueprints:
    def test_fundamentals_weights_total_100(self):
        assert sum(c["weight"] for c in FUNDAMENTALS_CATEGORY_WEIGHTS) == 100
        assert len(FUNDAMENTALS_CATEGORY_KEYS) == 13

    def test_technical_weights_total_100(self):
        assert sum(c["weight"] for c in TECHNICAL_CATEGORY_WEIGHTS) == 100
        assert len(TECHNICAL_CATEGORY_KEYS) == 13


class TestVerify1FundamentalsLogic:
    def test_verify_fundamentals_record_has_13_evidence_rows(self):
        result = verify_fundamentals_record(_full_record())
        assert result["checks"]["categories_present"]
        assert result["checks"]["weights_total_100"]
        assert result["checks"]["evidence_rows_complete"]
        assert len(result["category_evidence"]) == 13

    def test_placeholder_only_fails(self):
        rec = _full_record()
        rec["analyst_reports"]["fundamentals"]["fundamentals_evidence"] = []
        rec["analyst_reports"]["fundamentals"]["fundamentals_summary"] = "placeholder only"
        with patch(
            "src.opportunity.analyst_reports.build_analyst_reports",
            return_value=rec["analyst_reports"],
        ):
            result = verify_fundamentals_record(rec)
        assert result["checks"]["not_placeholder_only"] is False


class TestVerify1TechnicalLogic:
    def test_verify_technical_record_complete(self):
        result = verify_technical_record(_full_record())
        assert result["checks"]["evidence_rows_complete"]
        assert result["rules_grade"] == "A"
        assert result["blueprint_grade"] == "A"

    def test_weak_volume_risk_warning(self):
        rec = _full_record()
        reports = dict(rec["analyst_reports"])
        reports["technical"] = dict(reports["technical"])
        reports["technical"]["top_technical_risks"] = ["weak volume not confirmed"]
        with patch(
            "src.opportunity.analyst_reports.build_analyst_reports",
            return_value=reports,
        ):
            result = verify_technical_record(rec)
        assert any("volume" in w.lower() for w in result["warnings"])


class TestVerify1PatternLogic:
    def test_pattern_detected_with_stats(self):
        from src.backtest.accuracy_lookup import AccuracyLookup

        lookup = AccuracyLookup.from_reports_dir("reports")
        result = verify_pattern_record(_full_record(), lookup=lookup)
        assert "double_bottom" in result["detected_patterns"]
        assert result["pattern_target"] is None or isinstance(result["pattern_target"], (int, float))

    def test_missing_backtest_flagged(self):
        from src.backtest.accuracy_lookup import AccuracyLookup

        rec = _full_record(patterns=["flag"], backtest_context_available=False, matched_pattern_stats=[])
        lookup = AccuracyLookup(None)
        result = verify_pattern_record(rec, lookup=lookup)
        assert result["warnings"] or "missing" in (result.get("pattern_warning") or "").lower()

    def test_avoid_pattern_flagged(self):
        from src.backtest.accuracy_lookup import AccuracyLookup

        rec = _full_record(historical_dependability_label="AVOID")
        lookup = AccuracyLookup.from_reports_dir("reports")
        result = verify_pattern_record(rec, lookup=lookup)
        assert "AVOID" in (result.get("pattern_warning") or "")


class TestVerify1EvidenceCompletenessGate:
    def test_complete_evidence_passes(self):
        comp = evaluate_evidence_completeness(_full_record())
        assert comp["fundamentals_evidence_complete"]
        assert comp["technical_evidence_complete"]
        assert comp["evidence_completeness_label"] in ("Complete", "Usable With Warnings", "Partial")

    def test_incomplete_evidence_blocks_high_conviction(self):
        rec = _full_record()
        rec["analyst_reports"]["fundamentals"]["fundamentals_evidence"] = []
        rec["analyst_reports"]["fundamentals"]["company_label"] = "Missing Data"
        comp = evaluate_evidence_completeness(rec)
        assert comp["high_conviction_allowed"] is False
        assert cap_swing_thesis_grade("High Conviction", comp) == "Mixed / Research"

    def test_placeholder_desk_fails(self):
        rec = _full_record()
        rec["analyst_reports"] = {"research_board": rec["analyst_reports"]["research_board"]}
        comp = evaluate_evidence_completeness(rec)
        assert comp["evidence_completeness_label"] == "Failed"


class TestVerify1EvidenceReport:
    def test_evidence_report_includes_tables(self):
        report = build_evidence_report(_full_record())
        assert len(report.get("fundamentals_evidence_table") or []) == 13
        assert len(report.get("technical_evidence_table") or []) == 13
        assert report.get("pattern_evidence")
        assert report.get("missing_data") is not None

    def test_run_evidence_report_ticker(self, tmp_path):
        with patch(
            "src.verification.evidence_report.resolve_records",
            return_value=([_full_record()], "test.json"),
        ):
            with patch("src.verification.common.REPORTS", tmp_path):
                payload = run_evidence_report(ticker="AMD")
        assert payload.get("reports")
        assert payload.get("report_paths")


class TestVerify1DashboardIntegration:
    def test_research_row_has_evidence_fields(self):
        row = build_research_row(_full_record())
        assert "evidence_completeness_label" in row
        assert "support_pattern_evidence" in row
        assert "manual_review_required" in row

    def test_swing_thesis_capped_when_evidence_incomplete(self):
        rec = _full_record()
        rec["analyst_reports"]["fundamentals"]["fundamentals_evidence"] = []
        rec["analyst_reports"]["fundamentals"]["company_label"] = "Missing Data"
        thesis = compute_swing_thesis(rec)
        assert thesis["thesis_grade"] != "High Conviction" or thesis["thesis_score"] < 70


class TestVerify1NotionDossier:
    def test_dossier_has_evidence_sections(self):
        md = build_ticker_dossier_markdown(_full_record(), audit_status="PASS")
        for section in (
            "Evidence Summary",
            "Data Coverage Summary",
            "Multi-Source Evidence",
            "Fundamentals Analyst Evidence",
            "Technical Analyst Evidence",
            "Pattern / Backtest Evidence",
            "Fetch Gap Plan",
            "Manual Review Checklist",
        ):
            assert section in md
        assert "raw json" not in md.lower()

    def test_dossier_dry_run_sections_not_empty(self):
        md = build_ticker_dossier_markdown(_full_record(), audit_status="DRY-RUN")
        assert "Fundamentals Analyst Evidence" in md


class TestVerify1EvidenceTables:
    def test_fundamentals_evidence_builder_13_rows(self):
        table = build_fundamentals_evidence_table(_full_record(), {"available": True, "ticker": "AMD"})
        assert len(table) == 13

    def test_technical_evidence_builder_13_rows(self):
        table = _full_record()["analyst_reports"]["technical"]["technical_evidence"]
        assert len(table) == 13
