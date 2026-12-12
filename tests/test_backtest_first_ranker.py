"""Tests for PD1B backtest-first ranker."""

from contextlib import contextmanager
from unittest.mock import patch

from src.opportunity.backtest_first_ranker import evaluate_candidate, rank_top_candidates
from src.opportunity.analyst_reports import enrich_analyst_reports


def _base_record(**overrides):
    rec = {
        "ticker": "AMD",
        "setup_label": "A",
        "data_status": "OK",
        "risk_status": "OK",
        "trade_allowed": True,
        "trade_bias": "long",
        "historical_dependability_label": "DEVELOPING",
        "historical_sample_size": 20,
        "options_label": "Needs Chain Check",
        "source_confidence_score": 75,
        "source_agreement_status": "OK",
        "risk_plan": {
            "current_price": 100.0,
            "target_price": 120.0,
            "target_source": "resistance",
            "target_quality": "OK",
            "invalidation_price": 92.0,
            "invalidation_distance_pct": 8.0,
            "risk_reward_ratio": 2.5,
            "risk_plan_type": "promotable",
        },
    }
    rec.update(overrides)
    return {**rec, **enrich_analyst_reports(rec)}


def _passthrough_enrichment(record):
    return record


@contextmanager
def _ranker_eval_context(mock_audit, *, evidence=None):
    """Isolate ranker logic from live price refresh and full-cycle enrichment."""
    with patch(
        "src.data.market_data_service.refresh_record_live_price",
        side_effect=_passthrough_enrichment,
    ), patch(
        "src.data.datafill.enrichment_bridge.enrich_record_full_cycle",
        side_effect=_passthrough_enrichment,
    ):
        if evidence is not None:
            with patch(
                "src.opportunity.evidence_completeness_gate.evaluate_evidence_completeness",
                return_value=evidence,
            ):
                mock_audit.return_value.execution_status = "PASS"
                mock_audit.return_value.top5_eligible = True
                mock_audit.return_value.desks_missing = []
                mock_audit.return_value.warnings = []
                yield
        else:
            mock_audit.return_value.execution_status = "PASS"
            mock_audit.return_value.top5_eligible = True
            mock_audit.return_value.desks_missing = []
            mock_audit.return_value.warnings = []
            yield


def test_backtest_avoid_blocks_trade_ready():
    rec = _base_record(historical_dependability_label="AVOID")
    rec["analyst_reports"]["backtest"]["backtest_edge_label"] = "AVOID"
    with patch("src.opportunity.backtest_first_ranker.audit_ticker_record") as mock_audit:
        with _ranker_eval_context(mock_audit):
            _, trade_ready, watchlist_only, blocks, _, _ = evaluate_candidate(rec)
    assert trade_ready is False
    assert watchlist_only is True
    assert "backtest_AVOID" in blocks


def test_bad_risk_not_trade_ready():
    rec = _base_record(risk_status="BAD_RISK", trade_allowed=False)
    with patch("src.opportunity.backtest_first_ranker.audit_ticker_record") as mock_audit:
        mock_audit.return_value.execution_status = "PASS"
        mock_audit.return_value.top5_eligible = True
        mock_audit.return_value.desks_missing = []
        mock_audit.return_value.warnings = []
        _, trade_ready, _, blocks, _, row = evaluate_candidate(rec)
    assert trade_ready is False
    assert "BAD_RISK" in blocks


def test_options_no_specific_contract_without_chain():
    rec = _base_record()
    rec["analyst_reports"]["options"]["options_chain_data_available"] = False
    with patch("src.opportunity.backtest_first_ranker.audit_ticker_record") as mock_audit:
        with _ranker_eval_context(mock_audit):
            _, _, _, _, _, row = evaluate_candidate(rec)
    assert row["manual_contract_review_required"] is True
    assert "manual chain checklist" in row["candidate_options_structure"].lower()
    assert "strike" not in row["candidate_options_structure"].lower() or "no specific strike" in row["candidate_options_structure"].lower()


def _mock_evidence_complete():
    return {
        "high_conviction_allowed": True,
        "evidence_completeness_label": "Complete",
        "data_coverage_label": "Complete",
        "critical_single_source_fields": [],
        "conflicting_fields": [],
        "manual_review_required": False,
    }


def test_rank_top_candidates_orders_by_score():
    records = [_base_record(ticker="AMD"), _base_record(ticker="NVDA", historical_dependability_label="AVOID")]
    records[1]["analyst_reports"]["backtest"]["backtest_edge_label"] = "AVOID"
    with patch("src.opportunity.backtest_first_ranker.audit_ticker_record") as mock_audit:
        with _ranker_eval_context(mock_audit, evidence=_mock_evidence_complete()):
            result = rank_top_candidates(records, top_n=2)
    assert len(result["candidates"]) == 1
    assert result["candidates"][0]["ticker"] == "AMD"
    assert any(b["ticker"] == "NVDA" for b in result["blocked_candidates"])


def test_insufficient_backtest_blocked_from_top5():
    rec = _base_record(historical_dependability_label="INSUFFICIENT", historical_sample_size=3)
    rec["analyst_reports"]["backtest"]["backtest_edge_label"] = "INSUFFICIENT"
    with patch("src.opportunity.backtest_first_ranker.audit_ticker_record") as mock_audit:
        with patch("src.data.datafill.enrichment_bridge.enrich_record_full_cycle", side_effect=lambda r: r):
            mock_audit.return_value.execution_status = "PASS"
            mock_audit.return_value.top5_eligible = True
            mock_audit.return_value.desks_missing = []
            mock_audit.return_value.warnings = []
            _, _, _, _, _, row = evaluate_candidate(rec)
    assert row["top5_qualified"] is False
    assert "backtest_INSUFFICIENT" in row["top5_block_reasons"]


def test_missing_target_blocks_top5():
    rec = _base_record(risk_plan={"current_price": 100.0, "invalidation_price": 92.0, "risk_reward_ratio": 2.0})
    with patch("src.opportunity.backtest_first_ranker.audit_ticker_record") as mock_audit:
        mock_audit.return_value.execution_status = "PASS"
        mock_audit.return_value.top5_eligible = True
        mock_audit.return_value.desks_missing = []
        mock_audit.return_value.warnings = []
        _, _, _, _, _, row = evaluate_candidate(rec)
    assert row["top5_qualified"] is False
    assert "missing_target" in row["top5_block_reasons"]


def test_missing_price_blocks_top5():
    rec = _base_record(ticker="ZZZZ", risk_plan={}, current_price=None)
    rec.pop("current_price", None)
    with patch("src.opportunity.backtest_first_ranker.audit_ticker_record") as mock_audit:
        with patch("src.data.datafill.enrichment_bridge.enrich_record_from_datafill", side_effect=lambda r: r):
            mock_audit.return_value.execution_status = "PASS"
            mock_audit.return_value.top5_eligible = True
            mock_audit.return_value.desks_missing = []
            mock_audit.return_value.warnings = []
            _, _, _, _, _, row = evaluate_candidate(rec)
    assert row["top5_qualified"] is False
    assert "price_missing" in row["top5_block_reasons"]


def test_all_blocked_defensive_message():
    records = [_base_record(ticker="X", risk_status="BAD_RISK", trade_allowed=False)]
    with patch("src.opportunity.backtest_first_ranker.audit_ticker_record") as mock_audit:
        mock_audit.return_value.execution_status = "PASS"
        mock_audit.return_value.top5_eligible = True
        mock_audit.return_value.desks_missing = []
        mock_audit.return_value.warnings = []
        result = rank_top_candidates(records, top_n=5)
    assert result["candidates"] == []
    assert "correctly defensive" in (result["no_candidates_message"] or "")
