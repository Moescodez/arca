"""Strict instrument identifiers and contained research paths."""

from __future__ import annotations

import re
from pathlib import Path

_INSTRUMENT_RE = re.compile(r"[A-Z][A-Z0-9.-]{0,9}\Z")


def normalize_instrument_id(value: str) -> str:
    symbol = str(value or "").strip().upper().removeprefix("$")
    if not _INSTRUMENT_RE.fullmatch(symbol) or symbol in {".", ".."}:
        raise ValueError("Use a stock, ETF, or futures symbol of up to 10 characters")
    return symbol


def contained_instrument_dir(root: Path, value: str) -> Path:
    """Return a validated directory and reject existing symlink escapes."""
    symbol = normalize_instrument_id(value)
    resolved_root = root.resolve()
    candidate = root / symbol
    resolved_candidate = candidate.resolve()
    if not resolved_candidate.is_relative_to(resolved_root):
        raise ValueError("Instrument storage path escapes the research root")
    return candidate

