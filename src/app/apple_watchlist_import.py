"""Mac integration — import Apple Stocks / CSV watchlists into ThesisIQ universes."""

from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set

from src.app.watchlist_manager import _resolve_group

ROOT = Path(__file__).resolve().parents[2]
IMPORT_AUDIT_PATH = ROOT / "data" / "universes" / "apple_stocks_import_latest.json"

_TICKER_HEADER_NAMES = frozenset(
    {"symbol", "ticker", "sym", "stock", "code", "ticker symbol", "stock symbol"}
)
_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
_SKIP_SYMBOLS = frozenset({"SYMBOL", "TICKER", "NAME", "PRICE", "CHANGE", "CURRENCY"})


def _normalize_ticker(raw: str) -> Optional[str]:
    sym = str(raw or "").strip().upper().replace(" ", "")
    if not sym or sym in _SKIP_SYMBOLS:
        return None
    if sym.startswith("$"):
        sym = sym[1:]
    if not _TICKER_RE.match(sym):
        return None
    return sym


def _detect_ticker_column(headers: Sequence[str]) -> Optional[int]:
    lowered = [h.strip().lower() for h in headers]
    for idx, name in enumerate(lowered):
        if name in _TICKER_HEADER_NAMES:
            return idx
    return None


def parse_watchlist_csv(path: Path) -> Dict[str, Any]:
    """Parse tickers from Apple Stocks export or generic CSV."""
    if not path.exists():
        return {"ok": False, "error": f"File not found: {path}", "tickers": []}

    tickers: List[str] = []
    seen: Set[str] = set()
    rows_read = 0
    source_format = "unknown"

    with path.open(newline="", encoding="utf-8-sig") as fh:
        sample = fh.read(4096)
        fh.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t")
        except csv.Error:
            dialect = csv.excel
        reader = csv.reader(fh, dialect)
        rows = list(reader)

    if not rows:
        return {"ok": False, "error": "CSV is empty", "tickers": []}

    header = [c.strip() for c in rows[0]]
    ticker_col = _detect_ticker_column(header)
    data_rows = rows[1:] if ticker_col is not None else rows
    if ticker_col is not None:
        source_format = "header_row"

    for row in data_rows:
        if not row:
            continue
        rows_read += 1
        if ticker_col is not None and ticker_col < len(row):
            candidate = row[ticker_col]
        else:
            candidate = row[0]
            if rows_read == 1 and _detect_ticker_column([candidate.strip()]) is not None:
                continue
            source_format = "first_column"
        sym = _normalize_ticker(candidate)
        if sym and sym not in seen:
            seen.add(sym)
            tickers.append(sym)

    if not tickers and len(rows) == 1 and len(rows[0]) == 1:
        sym = _normalize_ticker(rows[0][0])
        if sym:
            tickers = [sym]
            source_format = "single_value"

    return {
        "ok": bool(tickers),
        "path": str(path),
        "source_format": source_format,
        "rows_read": rows_read,
        "tickers": tickers,
        "count": len(tickers),
        "research_only": True,
        "note": "Import for research universe only — not a live broker sync",
    }


def import_watchlist_csv(
    path: Path,
    *,
    group: str = "user_watchlist",
    merge: bool = True,
    dry_run: bool = False,
    config_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Import parsed tickers into universes.yaml (default: custom_watchlist)."""
    parsed = parse_watchlist_csv(path)
    if not parsed.get("ok"):
        return {**parsed, "imported": False}

    universe_key = _resolve_group(group)
    from src.app.watchlist_manager import _load_raw_config, _save_config
    from src.research.ticker_data import resolve_universe_tickers

    cfg = _load_raw_config(config_path)
    universes = cfg.setdefault("universes", {})
    entry = universes.setdefault(universe_key, {"label": universe_key, "tickers": []})
    existing = [str(t).upper() for t in (entry.get("tickers") or resolve_universe_tickers(universe_key))]

    incoming = parsed["tickers"]
    if merge:
        merged = list(dict.fromkeys(existing + incoming))
    else:
        merged = incoming

    result: Dict[str, Any] = {
        **parsed,
        "group": group,
        "universe_key": universe_key,
        "merge": merge,
        "dry_run": dry_run,
        "previous_count": len(existing),
        "added_count": len(set(incoming) - set(existing)),
        "final_count": len(merged),
        "final_tickers": merged,
        "imported": False,
        "next_commands": [
            "python main.py scan-universe custom --safe",
            "python main.py export-research-board --latest",
        ],
    }

    if dry_run:
        result["message"] = "Dry run — no config changes written"
        return result

    entry["tickers"] = merged
    entry["label"] = entry.get("label") or universe_key
    entry["description"] = entry.get("description") or "Imported from Apple Stocks / CSV (research-only)"
    entry["imported_at"] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    entry["import_source"] = str(path)
    _save_config(cfg, config_path)
    result["imported"] = True
    result["config_path"] = str(config_path or ROOT / "configs" / "universes.yaml")

    override_path = ROOT / "data" / "universes" / f"{universe_key}.json"
    override_path.parent.mkdir(parents=True, exist_ok=True)
    override_path.write_text(
        json.dumps(
            {
                "universe": universe_key,
                "tickers": merged,
                "imported_at": entry["imported_at"],
                "import_source": str(path),
                "research_only": True,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    result["override_path"] = str(override_path)

    _write_import_audit(result)
    return result


def import_watchlist_csv_one_by_one(
    path: Path,
    *,
    group: str = "user_watchlist",
    dry_run: bool = False,
    config_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Alternate path using watchlist_add — useful for tests and incremental merge."""
    parsed = parse_watchlist_csv(path)
    if not parsed.get("ok"):
        return {**parsed, "imported": False}
    added = []
    if not dry_run:
        from src.app.watchlist_manager import watchlist_add

        for sym in parsed["tickers"]:
            watchlist_add(sym, group=group, config_path=config_path)
            added.append(sym)
    return {**parsed, "group": group, "dry_run": dry_run, "added": added, "imported": not dry_run}


def _write_import_audit(payload: Dict[str, Any]) -> None:
    IMPORT_AUDIT_PATH.parent.mkdir(parents=True, exist_ok=True)
    audit = {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": payload.get("path"),
        "universe_key": payload.get("universe_key"),
        "added_count": payload.get("added_count"),
        "final_count": payload.get("final_count"),
        "final_tickers": payload.get("final_tickers"),
        "research_only": True,
    }
    IMPORT_AUDIT_PATH.write_text(json.dumps(audit, indent=2), encoding="utf-8")


def latest_research_board_csv() -> Optional[Path]:
    """Return the newest optional Notion board export when integration is installed.

    The Mac workflow status endpoint treats a missing export as ``None``.  Keep
    that contract when the legacy Notion sync package is not part of the active
    installation instead of making unrelated local workflows fail at import
    time.
    """
    try:
        from src.integrations.notion_research_board_sync import find_latest_research_board_csv
    except ModuleNotFoundError as exc:
        if exc.name != "src.integrations.notion_research_board_sync":
            raise
        return None

    return find_latest_research_board_csv()


def format_import_console(result: Dict[str, Any]) -> str:
    lines = [
        "",
        "🍎 ThesisIQ — Apple / CSV watchlist import",
        f"  Source: {result.get('path')}",
        f"  Format: {result.get('source_format')} · Parsed: {result.get('count', 0)} tickers",
        f"  Universe: {result.get('universe_key')} · Merge: {result.get('merge')}",
    ]
    if result.get("dry_run"):
        lines.append("  Mode: dry run (no files changed)")
    if result.get("imported"):
        lines.append(f"  Added: {result.get('added_count')} · Total: {result.get('final_count')}")
    elif not result.get("ok"):
        lines.append(f"  Error: {result.get('error', 'no tickers parsed')}")
    for cmd in result.get("next_commands") or []:
        lines.append(f"  → {cmd}")
    lines.append("")
    return "\n".join(lines)
