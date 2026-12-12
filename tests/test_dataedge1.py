"""DATAEDGE1 — multi-source evidence and data coverage tests."""

from __future__ import annotations

import os
from unittest.mock import patch

from configs.analyst_data_requirements import ALL_REQUIREMENTS, high_conviction_fields
from configs.source_registry import build_source_registry_entries
from src.data.corroborated_data import build_corroborated_point
from src.data.data_coverage_audit import audit_ticker_coverage
from src.data.fetch_gap_planner import (
    _command_action,
    _normalize_command_spacing,
    build_fetch_gap_plan,
    write_fetch_gap_plan,
)
from configs.analyst_data_requirements import requirement_by_field
from src.data.source_agreement import score_price_agreement, build_source_agreement_report
from src.data.source_health_check import format_source_health_console, run_source_health_check
from src.opportunity.evidence_completeness_gate import evaluate_evidence_completeness


def _sample_record(**overrides):
    from configs.fundamentals_blueprint import FUNDAMENTALS_CATEGORY_KEYS
    from configs.technical_blueprint import TECHNICAL_CATEGORY_KEYS

    fund_ev = [{"category_key": k, "category": k, "score": 70, "evidence": "ok", "missing_data": False} for k in FUNDAMENTALS_CATEGORY_KEYS]
    tech_ev = [{"category_key": k, "category": k, "score": 75, "evidence": "ok", "missing_data": False} for k in TECHNICAL_CATEGORY_KEYS]
    rec = {
        "ticker": "AMD",
        "data_status": "OK",
        "trade_allowed": False,
        "current_price": 120.0,
        "price_source": "yahoo",
        "ohlcv_source": "local_ohlcv_cache",
        "source_agreement_status": "Confirmed",
        "source_confidence_label": "Medium",
        "key_levels": {"support": [115.0], "resistance": [130.0]},
        "risk_plan": {"invalidation_level": 110.0, "target_price": 135.0, "risk_reward_ratio": 2.0},
        "historical_dependability_label": "DEVELOPING",
        "historical_sample_size": 40,
        "analyst_reports": {
            "fundamentals": {
                "company_label": "Strong Foundation",
                "fundamentals_evidence": fund_ev,
                "fundamentals_summary": "Strong foundation.",
                "missing_fundamental_inputs": [],
            },
            "technical": {
                "technical_grade": "A",
                "technical_evidence": tech_ev,
                "technical_summary": "Trend aligned.",
                "missing_technical_inputs": [],
            },
            "backtest": {"backtest_edge_label": "DEVELOPING", "backtest_summary": "Developing edge."},
            "catalyst_quartr": {"catalyst_summary": "Supportive catalyst."},
            "options": {"options_summary": "Manual chain review.", "options_label": "Needs Chain Check"},
            "risk": {"risk_summary": "Daily gate blocked.", "risk_label": "Moderate"},
            "research_board": {"final_research_summary": "Research candidate."},
        },
    }
    rec.update(overrides)
    return rec


class TestAnalystDataRequirements:
    def test_requirements_defined(self):
        assert len(ALL_REQUIREMENTS) > 40
        assert "revenue_growth" in high_conviction_fields()


class TestSourceRegistry:
    def test_registry_no_secrets(self):
        entries = build_source_registry_entries()
        text = str([e.to_dict() for e in entries])
        assert "sk-" not in text
        assert "api_key=" not in text.lower()

    def test_missing_key_marked(self):
        with patch.dict(os.environ, {"FINNHUB_API_KEY": ""}, clear=False):
            entries = build_source_registry_entries()
            finnhub = next(e for e in entries if e.source_name == "Finnhub")
            assert finnhub.enabled_status == "KEY_MISSING"


class TestCorroboratedData:
    def test_price_confirmed(self):
        pt = build_corroborated_point(
            field_name="current_price",
            ticker="AMD",
            source_values={"yahoo": 100.0, "polygon": 100.5},
            tolerance_pct=1.5,
        )
        assert pt.agreement_status == "Confirmed"

    def test_price_conflict(self):
        pt = build_corroborated_point(
            field_name="current_price",
            ticker="AMD",
            source_values={"yahoo": 100.0, "polygon": 110.0},
            conflict_pct=3.0,
        )
        assert pt.agreement_status == "Conflict"
        assert pt.manual_review_required

    def test_single_source(self):
        pt = build_corroborated_point(
            field_name="revenue_growth",
            ticker="AMD",
            source_values={"yahoo": 0.18},
            critical_for_hc=True,
        )
        assert pt.agreement_status == "Single Source"


class TestSourceAgreement:
    def test_score_price_agreement(self):
        pt = score_price_agreement(
            [{"source": "yahoo", "price": 50.0}, {"source": "polygon", "price": 50.1}],
            ticker="AMD",
        )
        assert pt.agreement_status in ("Confirmed", "Minor Difference")

    def test_missing_api_key_no_crash(self):
        health = run_source_health_check()
        assert "overall_status" in health
        assert "sk-" not in format_source_health_console(health)


class TestDataCoverageAudit:
    def test_audit_ticker(self):
        audit = audit_ticker_coverage(_sample_record())
        assert audit.get("data_coverage_label") in ("Complete", "Usable", "Partial", "Weak", "Missing")
        assert "desks" in audit

    def test_fetch_gap_plan(self):
        plans = build_fetch_gap_plan(_sample_record())
        assert isinstance(plans, list)

    def test_fetch_gap_fundamentals_not_ohlcv(self):
        req = requirement_by_field("revenue")
        assert req is not None
        action = _command_action(req, ticker="AMD")
        assert "cache-ohlcv" not in action
        assert "refresh-multi-source-data" in action

    def test_fetch_gap_eps_not_ohlcv(self):
        req = requirement_by_field("eps")
        action = _command_action(req, ticker="AMD")
        assert "cache-ohlcv" not in action

    def test_fetch_gap_options_not_ohlcv(self):
        for field in ("options_chain", "implied_volatility"):
            req = requirement_by_field(field)
            action = _command_action(req, ticker="AMD")
            assert "cache-ohlcv" not in action

    def test_fetch_gap_technical_uses_ohlcv(self):
        req = requirement_by_field("ema_20")
        action = _command_action(req, ticker="AMD")
        assert "cache-ohlcv" in action

    def test_fetch_gap_catalyst_uses_catalyst_research(self):
        req = requirement_by_field("latest_news")
        action = _command_action(req, ticker="AMD")
        assert "catalyst-research" in action

    def test_fetch_gap_pattern_uses_pattern_accuracy(self):
        req = requirement_by_field("historical_win_rate")
        action = _command_action(req, ticker="AMD")
        assert "pattern-accuracy" in action

    def test_fetch_gap_command_spacing_no_concatenation(self):
        samples = [
            _command_action(requirement_by_field("revenue"), ticker="AMD"),
            _command_action(requirement_by_field("options_chain"), ticker="AMD"),
            _command_action(requirement_by_field("ema_20"), ticker="AMD"),
            _command_action(requirement_by_field("latest_news"), ticker="AMD"),
            _command_action(requirement_by_field("historical_win_rate"), ticker="AMD"),
        ]
        blob = "\n".join(samples)
        assert "AMD--safe" not in blob
        assert "main.pyrefresh" not in blob.lower()
        assert "pythonmain.py" not in blob.lower()
        assert "python main.py refresh-multi-source-data --tickers AMD --safe" in samples[0]
        assert "python main.py cache-ohlcv --tickers AMD" in samples[2]
        assert "python main.py catalyst-research AMD" in samples[3]
        assert "python main.py pattern-accuracy --ticker AMD" in samples[4]

    def test_normalize_command_spacing_fixes_concatenation(self):
        fixed = _normalize_command_spacing("pythonmain.py refresh-multi-source-data --tickers AMD--safe")
        assert fixed == "python main.py refresh-multi-source-data --tickers AMD --safe"

    def test_fetch_gap_markdown_command_formatting(self, tmp_path):
        payload = {
            "title": "Fetch Gap Plan (DATAEDGE1)",
            "generated_at": "2026-06-09T12:00:00+00:00",
            "plans": [
                {
                    "ticker": "AMD",
                    "missing_field": "revenue",
                    "analyst_desk": "fundamentals",
                    "priority": "High",
                    "command_or_manual_action": _command_action(requirement_by_field("revenue"), ticker="AMD"),
                },
                {
                    "ticker": "AMD",
                    "missing_field": "ema_20",
                    "analyst_desk": "technical",
                    "priority": "Medium",
                    "command_or_manual_action": _command_action(requirement_by_field("ema_20"), ticker="AMD"),
                },
            ],
        }
        paths = write_fetch_gap_plan(payload)
        from pathlib import Path

        md = Path(paths["markdown"]).read_text(encoding="utf-8")
        assert "AMD--safe" not in md
        assert "main.pyrefresh" not in md.lower()
        assert "pythonmain.py" not in md.lower()
        assert "`python main.py refresh-multi-source-data --tickers AMD --safe`" in md
        assert "`python main.py cache-ohlcv --tickers AMD`" in md


class TestDataEdgeVerificationReport:
    def test_verification_metadata_no_na(self):
        from src.data.data_edge_verification import format_data_edge_verification_markdown

        md = format_data_edge_verification_markdown(
            {
                "generated_at": "2026-06-09T12:00:00+00:00",
                "DATA_EDGE_VERIFIED": "NO",
                "verdict": "NO",
                "source_path": "reports/research_board_full_test.json",
                "artifact_metadata": {"market_summary": "generated"},
                "summary": "DATA EDGE VERIFIED: NO",
            }
        )
        assert "Verdict: NO" in md
        assert "Verdict: n/a" not in md
        assert "Source: n/a" not in md
        assert "Source Research Board: reports/research_board_full_test.json" in md

    def test_missing_source_explicit(self):
        from src.data.data_edge_verification import format_data_edge_verification_markdown

        md = format_data_edge_verification_markdown(
            {
                "generated_at": "2026-06-09T12:00:00+00:00",
                "DATA_EDGE_VERIFIED": "WARNING",
                "verdict": "WARNING",
                "source_path": None,
                "summary": "DATA EDGE VERIFIED: WARNING",
            }
        )
        assert "Source Research Board: missing — manual review required" in md
        assert "Verdict: WARNING" in md


class TestEvidenceCompletenessGate:
    def test_source_conflict_blocks_hc(self):
        rec = _sample_record(source_agreement_status="Conflict")
        comp = evaluate_evidence_completeness(rec)
        assert comp["high_conviction_allowed"] is False

    def test_complete_record_usable(self):
        comp = evaluate_evidence_completeness(_sample_record())
        assert comp["evidence_completeness_label"] in ("Complete", "Usable With Warnings", "Partial")

    def test_placeholder_desk_fails(self):
        rec = _sample_record()
        rec["analyst_reports"] = {"research_board": rec["analyst_reports"]["research_board"]}
        comp = evaluate_evidence_completeness(rec)
        assert comp["evidence_completeness_label"] == "Failed"


class TestSourceAgreementReport:
    def test_build_report(self):
        rep = build_source_agreement_report(_sample_record())
        assert "source_agreement_status" in rep
