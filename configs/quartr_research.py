"""
Phase J — Manual Quartr research notes (no API).
"""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
QUARTR_NOTES_DIR = REPO_ROOT / "logs" / "research" / "quartr_notes"
QUARTR_STORE_FILE = QUARTR_NOTES_DIR / "research_store.json"
QUARTR_TEMPLATE = REPO_ROOT / "templates" / "quartr_research_notes_template.csv"

SOURCE_QUARTR_MANUAL = "quartr_manual"

MANAGEMENT_TONE_LABELS = ("Bullish", "Neutral", "Defensive", "Concerning")
EARNINGS_QUALITY_LABELS = ("Strong", "Mixed", "Weak", "Unknown")

CSV_COLUMNS = (
    "ticker",
    "quarter",
    "earnings_date",
    "revenue_comment",
    "margin_comment",
    "guidance_comment",
    "management_tone",
    "management_tone_label",
    "earnings_quality_label",
    "key_risks",
    "key_opportunities",
    "analyst_questions_summary",
    "bullish_points",
    "bearish_points",
    "transcript_confidence",
)

REQUIRED_COLUMNS = ("ticker",)
