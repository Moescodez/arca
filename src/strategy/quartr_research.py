"""
Phase J — Manual Quartr earnings research notes (CSV import, no API).

Store under logs/research/quartr_notes/ and attach to opportunity records at scan time.
"""

from __future__ import annotations

import csv
import json
import logging
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from configs.quartr_research import (
    CSV_COLUMNS,
    EARNINGS_QUALITY_LABELS,
    MANAGEMENT_TONE_LABELS,
    QUARTR_NOTES_DIR,
    QUARTR_STORE_FILE,
    QUARTR_TEMPLATE,
    REQUIRED_COLUMNS,
    SOURCE_QUARTR_MANUAL,
)

logger = logging.getLogger(__name__)

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _normalize_header(name: str) -> str:
    return (name or "").strip().lower().replace(" ", "_")


def _normalize_row(raw: Dict[str, str]) -> Dict[str, str]:
    return {_normalize_header(k): (v or "").strip() for k, v in raw.items()}


def validate_quartr_row(row: Dict[str, str], line_no: int) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """Return (note_dict, invalid_info)."""
    norm = _normalize_row(row)
    has_content = any(v for v in norm.values() if v)
    ticker_key_present = any(str(k).strip().lower() == "ticker" for k in row)
    ticker = (norm.get("ticker") or "").upper()
    if not ticker:
        if not has_content and not ticker_key_present:
            return None, None
        return None, {"line": line_no, "reason": "missing ticker", "row": norm}

    earn_date = norm.get("earnings_date") or ""
    if earn_date and not _DATE_RE.match(earn_date):
        return None, {"line": line_no, "reason": f"invalid earnings_date '{earn_date}' (use YYYY-MM-DD)", "row": norm}

    tone_label = _resolve_tone_label(norm.get("management_tone_label"), norm.get("management_tone"))
    quality_label = _resolve_quality_label(norm.get("earnings_quality_label"), norm)

    note: Dict[str, Any] = {
        "ticker": ticker,
        "quarter": norm.get("quarter") or "",
        "earnings_date": earn_date or None,
        "revenue_comment": norm.get("revenue_comment") or "",
        "margin_comment": norm.get("margin_comment") or "",
        "guidance_comment": norm.get("guidance_comment") or "",
        "management_tone": norm.get("management_tone") or "",
        "management_tone_label": tone_label,
        "earnings_quality_label": quality_label,
        "key_risks": norm.get("key_risks") or "",
        "key_opportunities": norm.get("key_opportunities") or "",
        "analyst_questions_summary": norm.get("analyst_questions_summary") or "",
        "bullish_points": norm.get("bullish_points") or "",
        "bearish_points": norm.get("bearish_points") or "",
        "transcript_confidence": norm.get("transcript_confidence") or "",
        "source": SOURCE_QUARTR_MANUAL,
        "imported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
    }
    note["quartr_research_summary"] = _build_summary(note)
    return note, None


def import_quartr_csv(csv_path: str | Path) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Parse CSV; return (valid_notes, invalid_rows)."""
    path = Path(csv_path)
    if not path.exists():
        raise FileNotFoundError(f"CSV not found: {path}")

    valid: List[Dict[str, Any]] = []
    invalid: List[Dict[str, Any]] = []

    with path.open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise ValueError("CSV has no header row")
        headers = {_normalize_header(h) for h in reader.fieldnames}
        for col in REQUIRED_COLUMNS:
            if col not in headers:
                raise ValueError(f"CSV missing required column: {col}")

        for line_no, row in enumerate(reader, start=2):
            note, bad = validate_quartr_row(row, line_no)
            if bad:
                invalid.append(bad)
            elif note:
                valid.append(note)

    return valid, invalid


def load_research_store() -> Dict[str, List[Dict[str, Any]]]:
    if not QUARTR_STORE_FILE.exists():
        return {}
    try:
        data = json.loads(QUARTR_STORE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {k.upper(): list(v) for k, v in data.items() if isinstance(v, list)}
    except Exception as exc:
        logger.warning("Quartr store read failed: %s", exc)
    return {}


def save_research_store(store: Dict[str, List[Dict[str, Any]]]) -> Path:
    QUARTR_NOTES_DIR.mkdir(parents=True, exist_ok=True)
    QUARTR_STORE_FILE.write_text(json.dumps(store, indent=2), encoding="utf-8")
    return QUARTR_STORE_FILE


def merge_notes_into_store(notes: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Append notes; dedupe by ticker+quarter+earnings_date."""
    store = load_research_store()
    for note in notes:
        ticker = note["ticker"]
        bucket = store.setdefault(ticker, [])
        key = (note.get("quarter"), note.get("earnings_date"))
        bucket = [n for n in bucket if (n.get("quarter"), n.get("earnings_date")) != key]
        bucket.append(note)
        store[ticker] = sorted(
            bucket,
            key=lambda n: n.get("earnings_date") or "",
            reverse=True,
        )
    save_research_store(store)
    for note in notes:
        _write_ticker_snapshot(note)
    return store


def _write_ticker_snapshot(note: Dict[str, Any]) -> None:
    ticker = note["ticker"]
    path = QUARTR_NOTES_DIR / f"{ticker}_latest.json"
    path.write_text(json.dumps(note, indent=2), encoding="utf-8")


def get_latest_quartr_note(ticker: str) -> Optional[Dict[str, Any]]:
    symbol = ticker.upper().strip()
    store = load_research_store()
    notes = store.get(symbol) or []
    if notes:
        return notes[0]
    snap = QUARTR_NOTES_DIR / f"{symbol}_latest.json"
    if snap.exists():
        try:
            return json.loads(snap.read_text(encoding="utf-8"))
        except Exception:
            pass
    return None


def enrich_quartr_research(record: Dict[str, Any]) -> Dict[str, Any]:
    """Delegate to Catalyst Research Engine (Quartr CSV remains optional override)."""
    from src.strategy.catalyst_research_engine import enrich_catalyst_research

    return enrich_catalyst_research(record)


def format_quartr_console_line(record: Dict[str, Any]) -> str:
    if not record.get("quartr_summary_available"):
        return ""
    tone = record.get("management_tone_label", "Unknown")
    quality = record.get("earnings_quality_label", "Unknown")
    summary = record.get("quartr_research_summary", "")
    short = summary[:85] + "…" if len(summary) > 85 else summary
    ticker = record.get("ticker") or "?"
    return f"      {ticker} | Quartr: {tone} / {quality} — {short}"


def format_quartr_summary_console(ticker: str) -> str:
    """CLI-friendly summary for one ticker."""
    note = get_latest_quartr_note(ticker)
    if not note:
        return f"No Quartr manual notes for {ticker.upper()}. Import: python main.py import-quartr-notes <csv>"

    lines = [
        f"Quartr research — {note.get('ticker')} ({note.get('quarter') or 'no quarter'})",
        f"  Earnings date: {note.get('earnings_date') or 'n/a'}",
        f"  Tone: {note.get('management_tone_label')} | Quality: {note.get('earnings_quality_label')}",
        f"  Summary: {note.get('quartr_research_summary', '')}",
    ]
    if note.get("bullish_points"):
        lines.append(f"  Bullish: {note.get('bullish_points')}")
    if note.get("bearish_points"):
        lines.append(f"  Bearish: {note.get('bearish_points')}")
    if note.get("key_risks"):
        lines.append(f"  Risks: {note.get('key_risks')}")
    if note.get("key_opportunities"):
        lines.append(f"  Opportunities: {note.get('key_opportunities')}")
    return "\n".join(lines)


def format_import_report(
    imported: List[Dict[str, Any]],
    invalid: List[Dict[str, Any]],
    *,
    csv_path: Path,
) -> str:
    lines = [
        "QUARTR MANUAL IMPORT",
        f"Source: {csv_path}",
        f"Imported: {len(imported)} note(s)",
        f"Invalid rows: {len(invalid)}",
        f"Store: {QUARTR_STORE_FILE}",
    ]
    if invalid:
        lines.append("")
        lines.append("Invalid rows:")
        for item in invalid[:20]:
            lines.append(f"  Line {item.get('line')}: {item.get('reason')}")
        if len(invalid) > 20:
            lines.append(f"  ... and {len(invalid) - 20} more")
    if imported:
        lines.append("")
        lines.append("Tickers updated:")
        for n in imported:
            lines.append(
                f"  {n.get('ticker')} {n.get('quarter', '')} "
                f"({n.get('management_tone_label')}/{n.get('earnings_quality_label')})"
            )
    return "\n".join(lines)


def _missing_quartr_fields(record: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    integrations = dict((record or {}).get("data_integrations") or {})
    integrations["quartr_research"] = "missing"
    return {
        "quartr_summary_available": False,
        "management_tone_label": None,
        "earnings_quality_label": None,
        "quartr_bullish_points": None,
        "quartr_bearish_points": None,
        "quartr_research_summary": None,
        "quartr_quarter": None,
        "quartr_earnings_date": None,
        "quartr_transcript_confidence": None,
        "quartr_source": None,
        "data_integrations": integrations,
    }


def quartr_watchlist_bonus(record: Dict[str, Any]) -> float:
    """Small nudge from manual earnings research — does not override gates."""
    if not record.get("quartr_summary_available"):
        return 0.0
    quality = record.get("earnings_quality_label") or "Unknown"
    tone = record.get("management_tone_label") or "Unknown"
    bonus = 0.0
    if quality == "Strong":
        bonus += 5.0
    elif quality == "Mixed":
        bonus += 2.0
    elif quality == "Weak":
        bonus -= 6.0
    if tone == "Concerning":
        bonus -= 4.0
    elif tone == "Bullish" and quality == "Strong":
        bonus += 2.0
    return bonus


def _resolve_tone_label(explicit: str, tone_text: str) -> str:
    if explicit and explicit in MANAGEMENT_TONE_LABELS:
        return explicit
    text = (tone_text or "").lower()
    if any(w in text for w in ("confident", "optimistic", "strong demand", "bullish")):
        return "Bullish"
    if any(w in text for w in ("defensive", "cautious", "uncertain", "headwind")):
        return "Defensive"
    if any(w in text for w in ("concern", "weak", "miss", "downgrade", "cut")):
        return "Concerning"
    if tone_text:
        return "Neutral"
    return "Unknown"


def _resolve_quality_label(explicit: str, norm: Dict[str, str]) -> str:
    if explicit and explicit in EARNINGS_QUALITY_LABELS:
        return explicit
    bull = len((norm.get("bullish_points") or "").strip())
    bear = len((norm.get("bearish_points") or "").strip())
    rev = (norm.get("revenue_comment") or "").lower()
    if "miss" in rev or "decline" in rev:
        return "Weak"
    if bull > bear * 1.5 and bull > 20:
        return "Strong"
    if bull > 10 and bear > 10:
        return "Mixed"
    if bull > 15:
        return "Strong"
    if bear > 15:
        return "Weak"
    return "Unknown"


def _build_summary(note: Dict[str, Any]) -> str:
    parts = []
    if note.get("quarter"):
        parts.append(str(note["quarter"]))
    if note.get("revenue_comment"):
        parts.append(note["revenue_comment"])
    if note.get("margin_comment"):
        parts.append(note["margin_comment"])
    if note.get("guidance_comment"):
        parts.append(note["guidance_comment"])
    if note.get("management_tone"):
        parts.append(f"Tone: {note['management_tone']}")
    if not parts:
        return "Quartr manual note on file — see bullish/bearish points."
    text = ". ".join(parts)
    return text[:320] + ("…" if len(text) > 320 else "")
