"""OPTIONSCHAIN1 — options chain diagnostics tests."""

from __future__ import annotations

import json
from unittest.mock import patch

from src.research.diagnose_options_chain import (
    diagnose_options_chain_for_ticker,
    run_diagnose_options_chain,
)


def test_diagnose_options_manual_when_no_chain(tmp_path):
    with patch("src.research.diagnose_options_chain.OPTIONS_CACHE", tmp_path):
        row = diagnose_options_chain_for_ticker("PLTR", {"ticker": "PLTR", "data_status": "OK"})
    assert row["chain_available"] is False
    assert "manual" in (row.get("unavailable_reason") or "").lower() or row["options_data_status"] == "MANUAL_REVIEW_REQUIRED"


def test_diagnose_options_with_cached_chain(tmp_path):
    cache = tmp_path / "PLTR_options_chain_normalized.json"
    cache.write_text(
        json.dumps(
            {
                "ticker": "PLTR",
                "chain_available": True,
                "options_data_status": "PARTIAL_CHAIN",
                "expirations": ["2026-07-18", "2026-08-15"],
                "expiration_count": 2,
            }
        ),
        encoding="utf-8",
    )
    with patch("src.research.diagnose_options_chain.OPTIONS_CACHE", tmp_path):
        row = diagnose_options_chain_for_ticker("PLTR", {"ticker": "PLTR"})
    assert row["chain_available"] is True
    assert row["expiration_count"] == 2


def test_run_diagnose_options_chain_mocked(tmp_path):
    records = [{"ticker": "PLTR", "data_status": "OK"}]
    with patch("src.app.research_dashboard.load_latest_research_records", return_value=(records, "t.json", "2026")):
        with patch("src.data.datafill.enrichment_bridge.enrich_records_if_needed", side_effect=lambda x: x):
            with patch("src.research.diagnose_options_chain.REPORTS", tmp_path):
                result = run_diagnose_options_chain(["PLTR"], latest=False)
    assert result["summary"]
    assert len(result["results"]) == 1
