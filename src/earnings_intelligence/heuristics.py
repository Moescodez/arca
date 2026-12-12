"""Text heuristics for earnings document field extraction."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Dict, List, Optional


_BULLISH = ("raised guidance", "strong demand", "record revenue", "exceeded", "beat", "upside", "growth", "surge")
_BEARISH = ("lowered guidance", "missed", "headwind", "decline", "weak demand", "cut guidance", "uncertain", "misses")
_RISK = ("risk", "lawsuit", "investigation", "regulatory", "competition", "margin pressure", "churn", "export")
_OPPORTUNITY = ("opportunity", "expansion", "ramp", "demand", "pipeline", "wins", "growth", "record")
_ANALYST_Q = ("analyst", "question", "concern", "margin", "competition", "guidance", "capex", "inventory", "china")


def fiscal_quarter_from_date(date_str: Optional[str]) -> Optional[str]:
    if not date_str:
        return None
    try:
        dt = datetime.strptime(str(date_str)[:10], "%Y-%m-%d")
        q = (dt.month - 1) // 3 + 1
        return f"{dt.year}Q{q}"
    except ValueError:
        return None


def classify_tone(text: str) -> str:
    lower = (text or "").lower()
    if not lower.strip():
        return "Unknown"
    bull = sum(1 for w in _BULLISH if w in lower)
    bear = sum(1 for w in _BEARISH if w in lower)
    if bear >= bull + 2:
        return "Concerning"
    if bear > bull:
        return "Defensive"
    if bull >= bear + 2:
        return "Bullish"
    return "Neutral"


def classify_quality(text: str) -> str:
    lower = (text or "").lower()
    if not lower.strip():
        return "Unknown"
    if any(w in lower for w in ("record", "exceeded", "strong", "beat estimates", "beat")):
        return "Strong"
    if any(w in lower for w in ("missed", "weak", "decline", "lowered")):
        return "Weak"
    return "Mixed"


def extract_guidance_snippet(text: str, max_len: int = 280) -> str:
    from src.data_fetchers.sec_edgar_fetcher import _is_sec_boilerplate

    lower = (text or "").lower()
    if not text or _is_sec_boilerplate(text):
        return ""
    for phrase in ("outlook", "guidance", "forward-looking", "expects", "expect to", "forecast"):
        pos = lower.find(phrase)
        if pos >= 0:
            start = max(0, pos - 40)
            snippet = text[start : start + max_len].strip()
            if not _is_sec_boilerplate(snippet):
                return snippet
    snippet = text[:220].strip()
    return "" if _is_sec_boilerplate(snippet) else snippet


def headline_sentiment(headline: str) -> str:
    lower = headline.lower()
    neg = ("miss", "cut", "downgrade", "lawsuit", "decline", "weak", "loss", "probe", "fall")
    pos = ("beat", "raise", "upgrade", "surge", "record", "strong", "growth", "profit", "jump")
    if any(w in lower for w in neg):
        return "negative"
    if any(w in lower for w in pos):
        return "positive"
    return "neutral"


def build_revenue_comment(
    *,
    eps_label: Optional[str] = None,
    eps_surprise: Optional[float] = None,
    revenue_growth: Optional[float] = None,
    sec_excerpt: str = "",
    headlines: Optional[List[str]] = None,
) -> str:
    parts: List[str] = []
    if eps_label and eps_label != "Missing Data":
        line = f"EPS {eps_label}"
        if eps_surprise is not None:
            line += f" ({eps_surprise:+.1f}%)"
        parts.append(line)
    if revenue_growth is not None:
        parts.append(f"Revenue growth {revenue_growth * 100:.0f}% YoY (fundamentals)")
    lower = (sec_excerpt or "").lower()
    if "revenue" in lower:
        for phrase in ("record revenue", "revenue grew", "revenue increased", "revenue declined"):
            if phrase in lower:
                parts.append(f"SEC filing: {phrase}")
                break
    for h in headlines or []:
        hl = h.lower()
        if "revenue" in hl and ("beat" in hl or "miss" in hl or "record" in hl):
            parts.append(h[:120])
            break
    return "; ".join(parts[:3])


def build_margin_comment(
    *,
    operating_margin: Optional[float] = None,
    gross_margin: Optional[float] = None,
    sec_excerpt: str = "",
) -> str:
    parts: List[str] = []
    if operating_margin is not None:
        parts.append(f"Operating margin ~{operating_margin * 100:.1f}%")
    if gross_margin is not None:
        parts.append(f"Gross margin ~{gross_margin * 100:.1f}%")
    lower = (sec_excerpt or "").lower()
    if "margin" in lower:
        for phrase in ("margin expanded", "margin improved", "margin pressure", "margin declined"):
            if phrase in lower:
                parts.append(f"SEC: {phrase}")
                break
    return "; ".join(parts[:2])


def build_analyst_questions_summary(headlines: List[str], key_risks: str = "") -> str:
    concerns: List[str] = []
    for h in headlines:
        hl = h.lower()
        if any(w in hl for w in _ANALYST_Q):
            concerns.append(h[:100])
    if key_risks:
        concerns.append(f"Filing risks: {key_risks[:120]}")
    if not concerns:
        return "No explicit Q&A transcript — inferred themes from news and filings."
    return "; ".join(concerns[:4])


def build_bullish_bearish_points(
    *,
    eps_label: Optional[str] = None,
    revenue_growth: Optional[float] = None,
    earnings_growth: Optional[float] = None,
    headlines: Optional[List[str]] = None,
    sec_excerpt: str = "",
    key_risks: str = "",
    key_opportunities: str = "",
) -> tuple[str, str]:
    bull: List[str] = []
    bear: List[str] = []
    if eps_label in ("Strong Positive Surprise", "Weak Positive Surprise"):
        bull.append(f"EPS surprise: {eps_label}")
    elif eps_label in ("Negative Surprise", "Slight Miss"):
        bear.append(f"EPS surprise: {eps_label}")
    if revenue_growth is not None and revenue_growth >= 0.08:
        bull.append(f"Revenue growth {revenue_growth * 100:.0f}% YoY")
    elif revenue_growth is not None and revenue_growth < 0:
        bear.append(f"Revenue decline {revenue_growth * 100:.0f}% YoY")
    if earnings_growth is not None and earnings_growth >= 0.12:
        bull.append(f"Earnings growth {earnings_growth * 100:.0f}% YoY")
    elif earnings_growth is not None and earnings_growth < 0:
        bear.append(f"Earnings decline {earnings_growth * 100:.0f}% YoY")
    for h in headlines or []:
        if headline_sentiment(h) == "positive":
            bull.append(h[:100])
        elif headline_sentiment(h) == "negative":
            bear.append(h[:100])
    if key_opportunities:
        bull.append(key_opportunities[:140])
    if key_risks:
        bear.append(key_risks[:140])
    tone = classify_tone(sec_excerpt)
    if tone == "Bullish":
        bull.append("SEC excerpt tone: bullish")
    elif tone in ("Defensive", "Concerning"):
        bear.append(f"SEC excerpt tone: {tone.lower()}")
    return "; ".join(bull[:5]), "; ".join(bear[:5])


def compute_transcript_confidence(sources: List[str], *, has_sec_excerpt: bool = False) -> str:
    count = len(set(sources))
    if has_sec_excerpt and count >= 3:
        return "high"
    if count >= 2 or (has_sec_excerpt and count >= 1):
        return "medium"
    if count >= 1:
        return "low"
    return "none"


def merge_tone(*labels: str) -> str:
    order = {"Bullish": 4, "Neutral": 3, "Defensive": 2, "Concerning": 1, "Unknown": 0}
    best = "Unknown"
    for label in labels:
        if order.get(label, 0) > order.get(best, 0):
            best = label
    return best


def merge_quality(*labels: str) -> str:
    if "Strong" in labels:
        return "Strong"
    if "Weak" in labels and "Strong" not in labels:
        return "Weak"
    if "Mixed" in labels:
        return "Mixed"
    return "Unknown"


def build_research_summary(ticker: str, parts: List[str]) -> str:
    if not parts:
        return f"Earnings Intelligence ({ticker}): automated context from official sources."
    text = ". ".join(p for p in parts if p)
    prefix = f"Earnings Intelligence — {ticker}: "
    body = text[:300 - len(prefix)]
    return prefix + body + ("…" if len(text) > len(body) else "")
