"""Current technical claims remain inspectable and fail closed."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.assistant.forge_vp import _saved_research_context
from src.research.analyst_synthesis import build_analyst_synthesis
from src.research.technical_claims import build_current_technical_evidence
from src.ui.analyst_synthesis_panel import render_analyst_synthesis_panel


def _technicals() -> dict:
    return {
        "ticker": "TEST",
        "updated_at": "2026-10-23T15:00:00+00:00",
        "evidence_as_of": "2026-10-22T00:00:00-04:00",
        "source_status": "verified",
        "strongest_timeframe": "1D",
        "timeframes": {
            "1D": {
                "status": "ok",
                "bar_date": "2026-10-22 00:00:00",
                "price": 105.0,
                "momentum": {"rsi_14": 58.25, "rsi_slope": 1.5},
                "vwap": {
                    "available": True,
                    "value": 100.0,
                    "anchor_end": "2026-10-22 00:00:00",
                    "measurement_type": "rolling_bar_vwap_proxy",
                    "source_method": "typical_price_x_aggregate_bar_volume",
                    "evidence_class": "aggregate_bar_proxy",
                    "trade_level_order_flow": False,
                },
                "volume": {
                    "current": 1_500_000,
                    "avg_20": 1_000_000,
                    "relative_volume": 1.5,
                },
            }
        },
    }


def _patterns() -> dict:
    return {
        "ticker": "TEST",
        "updated_at": "2026-10-23T15:05:00+00:00",
        "evidence_as_of": "2026-10-22T00:00:00-04:00",
        "source_status": "verified",
        "scan_completed": True,
        "patterns": [
            {
                "pattern_id": "breakout_above_resistance_1D_1_50",
                "pattern_name": "breakout_above_resistance",
                "timeframe": "1D",
                "end_time": "2026-10-22 00:00:00",
                "status": "candidate",
                "confidence": 0.61,
                "confirmation_level": 104.0,
                "invalidation_level": 98.0,
            }
        ],
    }


def _df() -> pd.DataFrame:
    dates = pd.date_range(end=datetime(2026, 10, 22), periods=80, freq="B")
    close = 100 + np.linspace(0, 5, len(dates))
    return pd.DataFrame(
        {"Open": close, "High": close + 1, "Low": close - 1, "Close": close},
        index=dates,
    )


def test_current_claims_bind_values_times_sources_and_hashes() -> None:
    evidence = build_current_technical_evidence("TEST", _technicals(), _patterns())

    by_type = {row["claim_type"]: row for row in evidence["claims"]}
    assert set(by_type) == {"rsi_14", "vwap", "relative_volume", "detected_pattern"}
    assert by_type["rsi_14"]["value"]["rsi_14"] == 58.25
    assert by_type["rsi_14"]["direction"] == "above_midline"
    assert by_type["vwap"]["direction"] == "above_vwap"
    assert by_type["relative_volume"]["direction"] == "above_average"
    assert by_type["detected_pattern"]["direction"] == "unavailable"
    assert "does not state a directional interpretation" in " ".join(
        by_type["detected_pattern"]["limitations"]
    )

    for claim in evidence["claims"]:
        assert claim["observed_at"].startswith("2026-10-22")
        assert claim["evidence_ref"].startswith(("technicals.json#", "patterns.json#"))
        assert claim["provenance"]["source_identity"] == "saved_ticker_research_artifact"
        assert len(claim["provenance"]["artifact_sha256"]) == 64
        assert len(claim["content_sha256"]) == 64
        assert claim["research_only"] is True


def test_mutating_observation_changes_bound_claim_hash() -> None:
    before = build_current_technical_evidence("TEST", _technicals(), _patterns())
    changed = _technicals()
    changed["timeframes"]["1D"]["momentum"]["rsi_14"] = 62.0
    after = build_current_technical_evidence("TEST", changed, _patterns())

    first = next(row for row in before["claims"] if row["claim_type"] == "rsi_14")
    second = next(row for row in after["claims"] if row["claim_type"] == "rsi_14")
    assert first["content_sha256"] != second["content_sha256"]
    assert first["provenance"]["artifact_sha256"] != second["provenance"]["artifact_sha256"]


def test_missing_observation_time_is_explicitly_unavailable() -> None:
    technicals = _technicals()
    technicals.pop("evidence_as_of")
    technicals["timeframes"]["1D"].pop("bar_date")
    patterns = _patterns()
    patterns.pop("evidence_as_of")
    patterns["patterns"][0].pop("end_time")

    evidence = build_current_technical_evidence("TEST", technicals, patterns)

    assert evidence["claims"] == []
    assert evidence["status"] == "unavailable"
    assert {row["claim_type"] for row in evidence["unavailable_claims"]} == {
        "rsi_14",
        "vwap",
        "relative_volume",
        "detected_pattern",
    }
    assert all("timestamp" in row["reason"] for row in evidence["unavailable_claims"])


def test_analyst_synthesis_uses_only_traced_current_technical_claims() -> None:
    artifacts = {
        "strategy_backtests.json": {
            "historical_sample_size": 20,
            "historical_success_rate": 0.6,
            "false_breakout_rate": 60.0,
        },
        "technicals.json": _technicals(),
        "patterns.json": _patterns(),
        "earnings_intel.json": {},
        "journal.json": {"entries": []},
    }
    record = {
        "ticker": "TEST",
        "analyst_reports": {
            "technical": {"technical_bias": "bullish"},
            "fundamentals": {},
            "backtest": {},
        },
    }
    desk = {"present_count": 3, "missing_count": 0, "desks": [1, 2, 3], "missing_actions": []}

    with patch(
        "src.research.analyst_synthesis.load_artifact",
        side_effect=lambda _ticker, name: artifacts.get(name),
    ), patch("src.research.analyst_synthesis.inspect_ticker_desks", return_value=desk):
        payload = build_analyst_synthesis(
            "TEST",
            record,
            weekly_expectancy={},
            df=_df(),
        )

    evidence = payload["technical_evidence"]
    assert evidence["claim_count"] == 4
    assert len(payload["thesis_document"]["technical_observations"]) == 4
    technical_links = [row for row in payload["causal_links"] if row.get("technical_evidence")]
    assert technical_links
    for link in technical_links:
        for reference in link["technical_evidence"]:
            assert reference["observed_at"].startswith("2026-10-22")
            assert len(reference["content_sha256"]) == 64


def test_historical_thesis_ui_exposes_observation_reference_and_hash() -> None:
    evidence = build_current_technical_evidence("TEST", _technicals(), _patterns())
    html = render_analyst_synthesis_panel(
        {
            "ticker": "TEST",
            "historical_thesis": {
                "source_status": "partial",
                "display": {"desk_score": "3/6"},
                "supervisor": {"verdict": "PARTIAL", "headline": "Partial evidence"},
                "thesis_document": {},
                "technical_evidence": evidence,
                "historical_proof": [],
                "causal_links": [],
                "charts": {},
                "disclaimer": "Research-only.",
            },
        },
        compact=False,
    )

    assert "Current technical evidence" in html
    assert "Observed 2026-10-22" in html
    assert "technicals.json#/timeframes/1D/momentum" in html
    assert evidence["claims"][0]["content_sha256"][:16] in html
    assert "research-only" in html.lower()


def test_forge_saved_research_uses_raw_file_hash_for_same_claims(tmp_path: Path) -> None:
    folder = tmp_path / "data" / "research" / "companies" / "TEST"
    folder.mkdir(parents=True)
    technical_bytes = json.dumps(_technicals(), separators=(",", ":")).encode()
    pattern_bytes = json.dumps(_patterns(), separators=(",", ":")).encode()
    (folder / "technicals.json").write_bytes(technical_bytes)
    (folder / "patterns.json").write_bytes(pattern_bytes)

    saved, sources = _saved_research_context("TEST", root=tmp_path)
    claims = saved["technical_evidence"]["claims"]

    assert len(claims) == 4
    assert any(row["path"].endswith("technicals.json") for row in sources)
    technical_claim = next(row for row in claims if row["claim_type"] == "rsi_14")
    assert technical_claim["provenance"]["artifact_hash_method"] == "raw_file_sha256"
    assert technical_claim["provenance"]["artifact_sha256"] == hashlib.sha256(technical_bytes).hexdigest()

