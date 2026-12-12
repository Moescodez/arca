"""Tests for PD1D top5 dashboard export."""

from unittest.mock import patch

from src.pro_dashboard.top5_dashboard import format_top5_markdown, write_top5_dashboard

RESEARCH_PHRASES = ("research", "not financial advice", "manual contract")


def test_top5_report_created(tmp_path):
    mock_ranking = {
        "source_path": "reports/test.json",
        "total_evaluated": 1,
        "defensive_mode": False,
        "candidates": [
            {
                "rank": 1,
                "ticker": "AMD",
                "trade_ready": True,
                "current_price": 100,
                "target_price": 120,
                "why_ranked": "Backtest edge DEVELOPING",
                "what_would_invalidate": "Break 92",
                "candidate_options_structure": "manual chain checklist",
            }
        ],
    }
    with patch("src.pro_dashboard.top5_dashboard.rank_top_candidates_from_latest", return_value=mock_ranking):
        with patch("src.pro_dashboard.top5_dashboard.build_source_handles", return_value={"handles": {}}):
            payload = write_top5_dashboard(output_dir=tmp_path)
    assert payload["json_path"]
    assert payload["md_path"]
    from pathlib import Path

    md = Path(payload["md_path"]).read_text(encoding="utf-8")
    assert "AMD" in md
    assert "Research Candidate" in md


def test_no_candidates_defensive_message():
    payload = {
        "candidates": [],
        "blocked_candidates": [{"ticker": "COIN", "classification": "Avoid / Poor Evidence", "block_reasons": ["BAD_RISK"]}],
        "defensive_mode": True,
        "no_candidates_message": "No Top 5 research candidates passed the evidence gate. System is correctly defensive.",
    }
    md = format_top5_markdown(payload)
    assert "correctly defensive" in md
    assert "Blocked / Watchlist Only" in md
    assert "Research Candidate" not in md.split("Blocked")[0] or payload["candidates"] == []


def test_blocked_not_numbered_as_top5():
    payload = {
        "candidates": [],
        "blocked_candidates": [
            {
                "ticker": "COIN",
                "classification": "Avoid / Poor Evidence",
                "risk_label": "BAD_RISK",
                "backtest_edge_label": "INSUFFICIENT",
                "missing_target": True,
                "missing_invalidation": True,
                "missing_rr": True,
                "block_reasons": ["BAD_RISK", "missing_target"],
                "what_would_improve": "Improve evidence",
            }
        ],
        "no_candidates_message": "No Top 5 research candidates passed the evidence gate. System is correctly defensive.",
    }
    md = format_top5_markdown(payload)
    assert "Watchlist Only / Blocked" in md
    assert "## 1." not in md
    assert "— Research Candidate" not in md


def test_no_buy_sell_language():
    payload = {
        "candidates": [{"rank": 1, "ticker": "AMD", "trade_ready": False, "why_ranked": "evidence"}],
        "defensive_mode": False,
    }
    md = format_top5_markdown(payload).lower()
    assert "buy now" not in md
    assert "sell now" not in md
    assert any(p in md for p in RESEARCH_PHRASES)
