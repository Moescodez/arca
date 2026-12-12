"""RISKPLAN1-DEEP — diagnose-risk-plan CLI tests."""

from __future__ import annotations

from unittest.mock import patch

from src.research.diagnose_risk_plan import run_diagnose_risk_plan, write_diagnose_risk_plan_report


def _sample_record(ticker: str = "PLTR") -> dict:
    return {
        "ticker": ticker,
        "trade_bias": "watch",
        "data_status": "OK",
        "current_price": 100.0,
        "historical_dependability_label": "INSUFFICIENT",
        "analyst_reports": {"technical": {"technical_bias": "bullish"}},
    }


class TestRiskPlanDiagnostics:
    def test_diagnose_writes_report(self, tmp_path):
        payload = {
            "title": "Risk Plan Diagnostics",
            "summary": "1/1 tickers",
            "results": [
                {
                    "ticker": "PLTR",
                    "bias": "watch",
                    "selected_target": 112.0,
                    "selected_invalidation": 96.0,
                    "risk_plan_type": "watchlist_only",
                    "unavailable_reason": "",
                }
            ],
        }
        with patch("src.research.diagnose_risk_plan.REPORTS", tmp_path):
            paths = write_diagnose_risk_plan_report(payload)
        assert paths["json"].endswith(".json")
        assert paths["markdown"].endswith(".md")

    def test_run_diagnose_risk_plan_mocked(self, tmp_path):
        records = [_sample_record("PLTR"), _sample_record("AMD")]
        with patch("src.app.research_dashboard.load_latest_research_records", return_value=(records, "test.json", "2026-06-09")):
            with patch("src.data.datafill.enrichment_bridge.enrich_records_if_needed", side_effect=lambda x: x):
                with patch("src.research.diagnose_risk_plan.REPORTS", tmp_path):
                    with patch("src.data_fetchers.ohlcv_cache.fetch_with_cache") as fc:
                        fc.return_value = (None, {"source": "mock"})
                        result = run_diagnose_risk_plan(["PLTR", "AMD"], latest=False)
        assert result["summary"]
        assert len(result["results"]) == 2
        assert "report_paths" in result

    def test_risk_plan_report_mocked(self, tmp_path):
        from src.research.risk_plan_report import run_risk_plan_report

        rec = {
            "ticker": "PLTR",
            "trade_bias": "long",
            "data_status": "OK",
            "risk_plan": {"target_price": 110.0, "invalidation_price": 95.0, "risk_plan_type": "promotable"},
        }
        with patch("src.app.research_dashboard.load_latest_research_records", return_value=([rec], "test.json", "2026-06-09")):
            with patch("src.data.datafill.enrichment_bridge.enrich_records_if_needed", side_effect=lambda r: r):
                with patch("src.research.build_risk_plans.merge_risk_plan_into_record", side_effect=lambda r: r):
                    with patch(
                        "src.research.risk_plan_engine.diagnose_risk_plan_for_record",
                        return_value={"ticker": "PLTR", "risk_plan_type": "promotable", "estimated_rr": 2.1, "block_reasons": []},
                    ):
                        with patch("src.research.risk_plan_report.REPORTS", tmp_path):
                            result = run_risk_plan_report(["PLTR"], latest=False)
        assert result.get("promotable_count") == 1
        assert result.get("report_paths")
