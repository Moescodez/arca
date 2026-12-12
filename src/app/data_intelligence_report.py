"""
data-intelligence-report — consolidated multi-source data quality report.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def build_data_intelligence_report() -> Dict[str, Any]:
    from src.data.data_source_registry import build_data_sources_report
    from src.data_fetchers.ohlcv_cache import list_cache_status
    from src.backtest.validation_lab.common import find_latest_report, load_latest_backtest
    from src.backtest.validation_lab.validation_summary import build_validation_summary
    from src.integrations.notion_sync_status import build_notion_status

    registry = build_data_sources_report()
    cache = list_cache_status()
    backtest = load_latest_backtest() or {}
    validation = build_validation_summary()

    return {
        "generated_at": datetime.utcnow().replace(microsecond=0).isoformat() + "Z",
        "data_source_registry": registry,
        "cache_status": cache,
        "market_data_confidence": {
            "latest_backtest_sources": backtest.get("historical_data_source"),
            "cache_used": backtest.get("cache_used"),
            "stale_cache_count": backtest.get("stale_cache_count"),
            "source_confidence_score": backtest.get("source_confidence_score"),
        },
        "validation_data_quality": validation,
        "fundamentals_confidence": "multi-source when Yahoo+Alpha configured",
        "catalyst_news_confidence": "Finnhub+NewsAPI when keys set; skipped with --no-news",
        "macro_confidence": "VIX/indices via Yahoo; FRED optional",
        "missing_data_risks": [
            "Single-source OHLCV when Polygon unavailable",
            "Fundamentals Missing Data in fast scans",
            "SEC EDGAR not fully automated",
        ],
        "recommended_upgrades": {
            "paid_priority": ["Polygon/Massive for OHLCV+quotes", "Higher Finnhub tier"],
            "free_priority": ["cache-ohlcv before backtests", "import-quartr-notes"],
        },
        "what_not_to_trust_yet": [
            "Edges with insufficient source coverage",
            "Stale cache without refresh",
            "Single-source quote agreement",
        ],
        "disclaimer": "Research-only — no fabricated data.",
    }


def write_data_intelligence_report() -> Dict[str, str]:
    payload = build_data_intelligence_report()
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"data_intelligence_report_{ts}.json"
    md_path = REPORTS / f"data_intelligence_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        "# Data Intelligence Report",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        "",
        "## Cache status",
        f"- Cached tickers: {(payload.get('cache_status') or {}).get('cached_tickers')}",
        f"- Stale warning: {(payload.get('cache_status') or {}).get('stale_warning')}",
        "",
        "## Market data confidence",
        "",
    ]
    md = (payload.get("market_data_confidence") or {})
    for k, v in md.items():
        lines.append(f"- {k}: {v}")
    lines.extend(["", "## Missing data risks", ""])
    for r in payload.get("missing_data_risks") or []:
        lines.append(f"- {r}")
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
