"""TERMINAL-2 — news/catalyst impact scoring."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"


def score_news_item(item: Dict[str, Any], record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Score one news/catalyst item — no hallucination when data missing."""
    headline = str(item.get("headline") or item.get("title") or "").strip()
    if not headline:
        return {
            "headline": "",
            "impact_score": 0,
            "impact_label": "WATCH_ONLY",
            "thesis_effect": "unclear",
            "explanation": "insufficient verified data — headline missing",
            "manual_review_required": True,
            "source_quality": "missing",
        }

    sentiment = str(item.get("sentiment") or item.get("sentiment_label") or "neutral").lower()
    source = str(item.get("source") or "unknown")
    catalyst_type = str(item.get("catalyst_type") or item.get("category") or "news").lower()

    score = 35.0
    if item.get("thesis_impact"):
        score += 15
    if sentiment in ("positive", "bullish"):
        score += 10
    elif sentiment in ("negative", "bearish"):
        score += 8
    if catalyst_type in ("earnings", "guidance", "product launch"):
        score += 15
    elif catalyst_type in ("macro", "sector news"):
        score += 8
    if source and source.lower() not in ("unknown", "mock", ""):
        score += 10
    if item.get("price_reacted"):
        score += 12
    if item.get("volume_expanded"):
        score += 8

    score = max(0.0, min(100.0, round(score, 1)))
    if score >= 75:
        label = "HIGH_IMPACT"
    elif score >= 50:
        label = "MEDIUM_IMPACT"
    elif score >= 30:
        label = "LOW_IMPACT"
    else:
        label = "WATCH_ONLY"

    thesis_effect = str(item.get("thesis_effect") or "unclear")
    if thesis_effect == "unclear":
        if sentiment in ("positive", "bullish"):
            thesis_effect = "confirms" if "fundamental" in str(item.get("thesis_impact") or "").lower() else "neutral"
        elif sentiment in ("negative", "bearish"):
            thesis_effect = "contradicts" if score >= 50 else "unclear"

    explanation_parts = [f"Headline relates to {catalyst_type}."]
    if item.get("thesis_impact"):
        explanation_parts.append(f"Thesis lens: {item['thesis_impact']}.")
    else:
        explanation_parts.append("Thesis impact not verified — manual review required.")
    if not item.get("price_reacted"):
        explanation_parts.append("Price reaction data unavailable.")

    return {
        "headline": headline,
        "date": item.get("date") or item.get("datetime"),
        "source": source,
        "catalyst_type": catalyst_type,
        "sentiment": sentiment,
        "impact_score": score,
        "impact_label": label,
        "thesis_effect": thesis_effect,
        "technical_impact": item.get("technical_impact") or ("possible" if score >= 50 else "unknown"),
        "fundamental_impact": item.get("fundamental_impact") or ("possible" if catalyst_type in ("earnings", "guidance") else "unknown"),
        "relevance": item.get("relevance") or ("high" if score >= 60 else "medium" if score >= 40 else "low"),
        "source_quality": "verified" if source not in ("unknown", "mock", "") else "partial",
        "price_reacted": item.get("price_reacted"),
        "volume_reacted": item.get("volume_expanded"),
        "explanation": " ".join(explanation_parts),
        "manual_review_required": score < 50 or not item.get("thesis_impact"),
        "research_only": True,
    }


def run_news_impact_report(ticker: str) -> Dict[str, Any]:
    from src.app.ticker_terminal import build_ticker_page_payload, load_ticker_record

    sym = ticker.upper()
    rec = load_ticker_record(sym)
    page = build_ticker_page_payload(sym, record=rec) if rec else {}
    news_tab = page.get("news_catalysts") or {}
    items = news_tab.get("items") or []

    scored = [score_news_item(it, rec) for it in items]
    if not items:
        scored.append(
            {
                "headline": "(no cached news)",
                "impact_score": 0,
                "impact_label": "WATCH_ONLY",
                "thesis_effect": "unclear",
                "explanation": "insufficient verified data — run refresh-catalysts or ticker-refresh",
                "manual_review_required": True,
                "load_command": f"python main.py ticker-refresh --ticker {sym} --safe",
            }
        )

    payload = {
        "title": f"News Impact Report — {sym}",
        "ticker": sym,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "item_count": len(scored),
        "items": scored,
        "high_impact_count": sum(1 for s in scored if s.get("impact_label") == "HIGH_IMPACT"),
        "research_only": True,
    }
    paths = _write_report(payload)
    payload["report_paths"] = paths
    return payload


def _write_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    sym = payload.get("ticker") or "TICKER"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"news_impact_{sym}_{ts}.json"
    md_path = REPORTS / f"news_impact_{sym}_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload.get('title')}", ""]
    for it in payload.get("items") or []:
        lines.append(f"- **{it.get('headline')}** — {it.get('impact_label')} ({it.get('impact_score')}) · {it.get('thesis_effect')}")
        lines.append(f"  {it.get('explanation')}")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
