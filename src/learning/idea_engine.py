"""Phase G — generate structured research ideas from scan records (manual review only)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from src.learning.constants import IDEA_TYPES


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def classify_idea_type(record: Dict[str, Any]) -> Optional[str]:
    style = record.get("setup_style_category") or ""
    discount = record.get("discount_label") or ""
    meta = record.get("rules_metadata") or {}
    tier = record.get("opportunity_tier") or ""
    options_label = record.get("options_label") or ""

    if style == "Bullish Continuation":
        return "bullish continuation"
    if style == "Bearish Continuation":
        return "bearish continuation"
    if discount in ("Deep Discount", "Near Support", "Accumulation Watch") and (
        meta.get("reversal_setup") or record.get("primary_trend") == "bullish"
    ):
        return "beaten-down reversal"
    if discount in ("Deep Discount", "Accumulation Watch") and record.get("trade_bias") == "long":
        return "oversold quality stock"

    tf = record.get("technical_features") or {}
    atr = tf.get("atr")
    price = record.get("current_price") or record.get("latest_close")
    if atr and price:
        try:
            if float(atr) / float(price) * 100 >= 4.0 and record.get("setup_label") in ("A", "B"):
                return "high-volatility breakout"
        except (TypeError, ValueError, ZeroDivisionError):
            pass

    if options_label in ("Options Suitable", "Needs Chain Check") or tier == "Options Ideas To Monitor":
        return "options volatility idea"

    if record.get("category") and tier in ("Watchlist Candidates", "Trade-Ready Opportunities"):
        return "sector rotation"

    return None


def build_idea_from_record(record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    idea_type = classify_idea_type(record)
    if not idea_type or idea_type not in IDEA_TYPES:
        return None

    ticker = record.get("ticker")
    tier = record.get("opportunity_tier")
    discount = record.get("discount_label")
    blocked = record.get("blocked_reason_summary")
    backtest = record.get("historical_dependability_label")

    idea_reason = f"{ticker} flagged as {idea_type} from {tier or 'scan'}"
    why_now = _build_why_now(record, idea_type)
    confirm = _build_confirm(record, idea_type)
    invalidate = _build_invalidate(record, idea_type)
    action = _build_action(record, idea_type, tier)

    return {
        "id": f"{ticker}-{idea_type.replace(' ', '_')}-{( _now_iso())[:10]}",
        "created_at": _now_iso(),
        "ticker": ticker,
        "sector": record.get("sector"),
        "idea_type": idea_type,
        "idea_reason": idea_reason,
        "why_now": why_now,
        "what_to_confirm": confirm,
        "what_invalidates_it": invalidate,
        "recommended_next_action": action,
        "opportunity_tier": tier,
        "opportunity_score": record.get("opportunity_score"),
        "discount_label": discount,
        "blocked_reason_summary": blocked,
        "backtest_label": backtest,
        "source": "scan",
    }


def build_ideas_from_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ideas: List[Dict[str, Any]] = []
    seen = set()
    for record in records:
        idea = build_idea_from_record(record)
        if not idea:
            continue
        key = (idea.get("ticker"), idea.get("idea_type"))
        if key in seen:
            continue
        seen.add(key)
        ideas.append(idea)
    return ideas


def build_ideas_from_recurring_notes(notes: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    ideas: List[Dict[str, Any]] = []
    for note in notes:
        note_type = note.get("note_type")
        if note_type == "watch_sector":
            ideas.append(
                {
                    "id": f"sector-{note.get('subject')}-{( _now_iso())[:10]}",
                    "created_at": _now_iso(),
                    "ticker": None,
                    "sector": note.get("subject"),
                    "idea_type": "sector rotation",
                    "idea_reason": note.get("message"),
                    "why_now": f"Recurring sector strength detected ({note.get('count')} signals)",
                    "what_to_confirm": "Multiple names in sector passing watchlist or high-quality research gates",
                    "what_invalidates_it": "Sector breadth fades or backtest AVOID dominates",
                    "recommended_next_action": note.get("recommended_next_action"),
                    "source": "recurring_observation",
                }
            )
        elif note_type == "avoid_pattern":
            ideas.append(
                {
                    "id": f"pattern-avoid-{note.get('subject')}-{( _now_iso())[:10]}",
                    "created_at": _now_iso(),
                    "ticker": None,
                    "sector": None,
                    "idea_type": "bearish continuation",
                    "idea_reason": note.get("message"),
                    "why_now": "Pattern weakness recurring across recent scans",
                    "what_to_confirm": "Current setup still matches weak historical pattern",
                    "what_invalidates_it": "Backtest dependability improves to DEVELOPING+",
                    "recommended_next_action": note.get("recommended_next_action"),
                    "source": "recurring_observation",
                }
            )
    return ideas


def _build_why_now(record: Dict[str, Any], idea_type: str) -> str:
    parts: List[str] = []
    if record.get("opportunity_tier"):
        parts.append(f"Tier: {record.get('opportunity_tier')}")
    if record.get("discount_label"):
        parts.append(f"Discount: {record.get('discount_label')}")
    if record.get("options_label"):
        parts.append(f"Options: {record.get('options_label')}")
    if record.get("setup_label"):
        parts.append(f"Rules grade {record.get('setup_label')}")
    if not parts:
        return f"Scan flagged a {idea_type} opportunity"
    return "; ".join(parts)


def _build_confirm(record: Dict[str, Any], idea_type: str) -> str:
    if idea_type == "options volatility idea":
        return "Manual option chain check — liquidity, spread, and IV context"
    if idea_type in ("beaten-down reversal", "oversold quality stock"):
        return "Support holds, reclaim signal, and volume confirmation"
    if idea_type in ("bullish continuation", "bearish continuation"):
        return "Trend alignment, phase alignment, and R/R gate"
    if idea_type == "high-volatility breakout":
        return "Breakout level holds with volume expansion"
    if idea_type == "sector rotation":
        return "Multiple sector names rank on watchlist or high-quality research tabs"
    return "Price action and desk evidence confirm thesis — manual research review only"


def _build_invalidate(record: Dict[str, Any], idea_type: str) -> str:
    parts: List[str] = []
    if record.get("risk_status") == "BAD_RISK":
        parts.append("Risk gate failure persists")
    if record.get("historical_dependability_label") == "AVOID":
        parts.append("Backtest AVOID label unchanged")
    fb = record.get("historical_false_breakout_rate")
    if fb is not None and float(fb) >= 45:
        parts.append(f"False breakout rate stays elevated ({fb}%)")
    if idea_type == "options volatility idea":
        parts.append("Options liquidity dries up or IV collapses")
    if not parts:
        return "Invalidation breaks or rules grade weakens to Weak Evidence"
    return "; ".join(parts)


def _build_action(record: Dict[str, Any], idea_type: str, tier: Optional[str]) -> str:
    if tier == "Trade-Ready Opportunities":
        return (
            "Review expression context (stock / option / ETF) — manual research review only"
        )
    if tier == "Watchlist Candidates":
        return "Monitor for confirmation or risk context — manual research review only"
    if tier == "Options Ideas To Monitor":
        return "Run manual chain check — manual research review only"
    if idea_type == "sector rotation":
        return "Review sector tab and best-ranked names — manual research review only"
    return "Keep on watchlist — manual research review only"
