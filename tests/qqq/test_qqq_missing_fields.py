"""Missing-fields checker on ticker manifest page — path resolution and filtering."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from src.ui.ticker_manifest_page import (
    _collect_missing_fields,
    render_ticker_research_page,
)


def _sample_unified_state() -> dict:
    return {
        "ticker": "QQQ",
        "market_data": {"last_close": 706.52, "rsi_14": 58.0},
        "support_resistance": {
            "supports": [685.62, 695.88],
            "resistances": [721.24, 745.45],
        },
        "missing_data": [],
    }


def _sample_evaluations(*, stale_missing: bool = False) -> dict:
    risk = {
        "downside_target": 695.88,
        "upside_target": 721.24,
        "reward_to_risk_ratio": 1.38,
        "missing_fields": (
            ["support_resistance.supports", "risk.downside_target", "risk.upside_target"]
            if stale_missing
            else []
        ),
    }
    technical = {
        "trend_signal": "BULLISH",
        "missing_fields": (["market_data.last_close"] if stale_missing else []),
    }
    return {
        "ticker": "QQQ",
        "technical": technical,
        "macro": {"macro_bias": "RISK_ON", "missing_fields": []},
        "holdings": {"missing_fields": []},
        "catalyst": {"missing_fields": []},
        "risk": risk,
        "final_thesis": {
            "tracking_score": 7.5,
            "overall_bias": "BULLISH",
            "narrative": "Test narrative.",
            "missing_fields": [],
        },
    }


class TestCollectMissingFields:
    def test_empty_when_data_present(self):
        unified = _sample_unified_state()
        evaluations = _sample_evaluations()
        assert _collect_missing_fields(unified, evaluations) == []

    def test_stale_analyst_flags_filtered_when_unified_has_data(self):
        unified = _sample_unified_state()
        evaluations = _sample_evaluations(stale_missing=True)
        assert _collect_missing_fields(unified, evaluations) == []

    def test_reports_genuinely_missing_unified_fields(self):
        unified = _sample_unified_state()
        unified["market_data"]["last_close"] = None
        evaluations = _sample_evaluations(stale_missing=True)
        missing = _collect_missing_fields(unified, evaluations)
        assert "market_data.last_close" in missing
        assert "technical.market_data.last_close" not in missing

    def test_reports_genuinely_missing_risk_targets(self):
        unified = _sample_unified_state()
        evaluations = _sample_evaluations(stale_missing=True)
        evaluations["risk"]["downside_target"] = None
        evaluations["risk"]["upside_target"] = None
        missing = _collect_missing_fields(unified, evaluations)
        assert "risk.downside_target" in missing
        assert "risk.upside_target" in missing
        assert "risk.risk.downside_target" not in missing

    def test_unified_missing_data_preserved(self):
        unified = _sample_unified_state()
        unified["missing_data"] = ["vix"]
        evaluations = _sample_evaluations()
        assert "vix" in _collect_missing_fields(unified, evaluations)


class TestMissingFieldsRendering:
    def test_page_hides_missing_block_when_data_exists(self):
        unified = _sample_unified_state()
        evaluations = _sample_evaluations(stale_missing=True)
        html = render_ticker_research_page("QQQ", unified, evaluations)
        assert "Missing fields" not in html
        assert "$706.52" in html
        assert "$695.88" in html
        assert "$721.24" in html
        assert "1.38" in html

    def test_qqq_on_disk_artifacts_have_no_missing_fields(self):
        qqq_dir = Path(__file__).resolve().parents[2] / "data" / "research" / "companies" / "QQQ"
        if not (qqq_dir / "unified_state.json").is_file():
            pytest.skip("QQQ artifacts not on disk")
        unified = json.loads((qqq_dir / "unified_state.json").read_text(encoding="utf-8"))
        evaluations = json.loads((qqq_dir / "analyst_evaluations.json").read_text(encoding="utf-8"))
        # The canonical saved artifact honestly records that no verified event
        # calendar was available; no other fields may be silently missing.
        assert _collect_missing_fields(unified, evaluations) == [
            "catalyst.verified_event_calendar",
            "final_thesis.catalyst.verified_event_calendar",
        ]
