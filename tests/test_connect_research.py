"""Tests for connect-research pipeline."""

from __future__ import annotations

from unittest.mock import patch

from src.research.connect_research import audit_connections


def test_audit_connections_structure():
    audit = audit_connections()
    assert "api_keys" in audit
    assert "yahoo_finance" in audit
    assert "quartr_manual" in audit
    assert "tv_mirror1" in audit
    assert "tradingview_note" in audit
    assert any(k["env"] == "FINNHUB_API_KEY" for k in audit["api_keys"])


def test_tv_catalyst_fields_from_cache(tmp_path, monkeypatch):
    from src.data.datafill.enrichment_bridge import enrich_record_from_tv_equivalent

    cache = tmp_path / "tv_equivalent"
    cache.mkdir()
    earnings = {
        "canonical_values": {
            "last_earnings_date": "2026-04-28",
            "next_earnings_date": "2026-07-30",
            "eps_surprise_pct": 5.2,
        },
        "field_resolutions": {},
    }
    estimates = {
        "canonical_values": {
            "analyst_rating_consensus": "buy",
            "forward_eps_estimate": 2.45,
        },
        "field_resolutions": {},
    }
    (cache / "NVDA_earnings.json").write_text(__import__("json").dumps(earnings), encoding="utf-8")
    (cache / "NVDA_estimates.json").write_text(__import__("json").dumps(estimates), encoding="utf-8")
    (cache / "NVDA_overview.json").write_text(__import__("json").dumps({"canonical_values": {"sector": "Technology"}}), encoding="utf-8")

    import src.data.tradingview_equivalent_router as router

    monkeypatch.setattr(router, "TV_CACHE", cache)

    rec = enrich_record_from_tv_equivalent({"ticker": "NVDA"})
    assert rec.get("last_earnings_date") == "2026-04-28"
    assert rec.get("tradingview_equivalent_connected") is True
    assert "Analyst consensus" in (rec.get("tv_guidance_proxy") or "")


def test_rebuild_desks_sync_flag(tmp_path):
    board = tmp_path / "board.json"
    board.write_text('{"records": [{"ticker": "NVDA"}]}', encoding="utf-8")
    with patch(
        "src.data.datafill.enrichment_bridge.enrich_records_if_needed", side_effect=lambda r: r
    ), patch(
        "src.data.datafill.enrichment_bridge.rebuild_analyst_pipeline", side_effect=lambda r: r
    ) as mock_rebuild, patch(
        "src.research.build_risk_plans.build_risk_plans", return_value={"records": []}
    ), patch(
        "src.opportunity.research_board_export.merge_records_into_board_file", return_value=str(board)
    ):
        from src.research.sync_research_board import sync_research_board

        sync_research_board(["NVDA"], board_path=board, rebuild_risk_plans=False, rebuild_desks=True)
        mock_rebuild.assert_called_once()


def test_build_research_row_includes_evidence_gaps():
    from src.app.research_dashboard import build_research_row

    record = {
        "ticker": "TEST",
        "setup_label": "B",
        "trade_allowed": False,
        "analyst_reports": {
            "technical": {"technical_grade": "B", "top_technical_risks": ["R/R weak"]},
            "catalyst_quartr": {
                "missing_catalyst_inputs": ["News Catalyst"],
                "catalyst_evidence": [{"category": "News Catalyst", "missing_data": True}],
            },
            "research_board": {},
        },
    }
    row = build_research_row(record)
    assert "News Catalyst" in row.get("missing_catalyst_inputs", [])
    assert "R/R weak" in row.get("top_technical_risks", [])
    assert isinstance(row.get("evidence_issues"), list)
