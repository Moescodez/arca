"""Provider — manual Quartr CSV override (highest priority)."""

from __future__ import annotations

from typing import Any, Dict, Optional

from configs.earnings_intelligence import SOURCE_MANUAL


def fetch_manual_note(ticker: str) -> Optional[Dict[str, Any]]:
    try:
        from src.strategy.quartr_research import get_latest_quartr_note

        note = get_latest_quartr_note(ticker.upper())
        if not note:
            return None
        return {**note, "source": SOURCE_MANUAL, "available": True, "is_manual_override": True}
    except Exception:
        return None
