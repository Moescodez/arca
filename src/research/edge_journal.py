"""Phase 12C — edge journal for observed outcome validation."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.universe_edge import resolve_edge_scan_tickers, ticker_universe_membership

ROOT = Path(__file__).resolve().parents[2]
JOURNAL_PATH = ROOT / "data" / "journal" / "edge_journal.jsonl"

VALID_OUTCOMES = frozenset({"win", "loss", "breakeven"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _append(entry: Dict[str, Any]) -> None:
    JOURNAL_PATH.parent.mkdir(parents=True, exist_ok=True)
    with JOURNAL_PATH.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, default=str) + "\n")


def _load_entries() -> List[Dict[str, Any]]:
    if not JOURNAL_PATH.exists():
        return []
    rows: List[Dict[str, Any]] = []
    for line in JOURNAL_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def _primary_universe(ticker: str) -> str:
    membership = ticker_universe_membership(ticker)
    return membership[0] if membership else "active_trading"


def edge_journal_start(
    ticker: str,
    *,
    setup: str = "",
    notes: str = "",
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    confidence = {}
    risk_plan = {}
    try:
        from src.research.edge_scan import build_edge_row

        row = build_edge_row(sym, _primary_universe(sym))
        confidence = {
            "confidence_score": row.get("confidence_score"),
            "confidence_label": row.get("confidence_label"),
        }
    except Exception:
        pass
    try:
        from src.research.ticker_data import load_artifact

        risk_plan = load_artifact(sym, "risk_plan.json") or {}
    except Exception:
        pass

    entry = {
        "entry_id": f"edge_{sym}_{datetime.now().strftime('%Y%m%d')}_{uuid.uuid4().hex[:8]}",
        "event": "start",
        "logged_at": _utc_now(),
        "review_date": _today(),
        "ticker": sym,
        "universe": _primary_universe(sym),
        "setup_type": setup or "research setup",
        "confidence_score_at_entry": confidence.get("confidence_score"),
        "confidence_label_at_entry": confidence.get("confidence_label"),
        "evidence_used": [
            k
            for k, v in {
                "confluence": True,
                "risk_plan": bool(risk_plan.get("target_price")),
                "backtest": True,
            }.items()
            if v
        ],
        "planned_invalidation": risk_plan.get("invalidation_price") or risk_plan.get("invalidation"),
        "planned_target": risk_plan.get("target_price") or risk_plan.get("target"),
        "outcome": None,
        "notes": notes,
        "lesson": None,
        "research_only": True,
    }
    _append(entry)
    return entry


def edge_journal_outcome(
    ticker: str,
    *,
    outcome: str,
    notes: str = "",
    lesson: str = "",
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    oc = outcome.lower().strip()
    if oc not in VALID_OUTCOMES:
        raise ValueError(f"outcome must be one of: {', '.join(sorted(VALID_OUTCOMES))}")

    entries = _load_entries()
    open_entry = None
    for row in reversed(entries):
        if row.get("ticker") == sym and row.get("event") == "start" and not row.get("outcome"):
            open_entry = row
            break

    entry = {
        "entry_id": open_entry.get("entry_id") if open_entry else f"edge_{sym}_{uuid.uuid4().hex[:8]}",
        "event": "outcome",
        "logged_at": _utc_now(),
        "review_date": _today(),
        "ticker": sym,
        "universe": (open_entry or {}).get("universe") or _primary_universe(sym),
        "setup_type": (open_entry or {}).get("setup_type"),
        "confidence_score_at_entry": (open_entry or {}).get("confidence_score_at_entry"),
        "outcome": oc,
        "notes": notes,
        "lesson": lesson or notes,
        "research_only": True,
    }
    _append(entry)
    if open_entry:
        open_entry["outcome"] = oc
        open_entry["outcome_logged_at"] = _utc_now()
    return entry


def journal_confidence_for_ticker(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    outcomes = [
        r
        for r in _load_entries()
        if r.get("ticker") == sym and r.get("outcome") in VALID_OUTCOMES
    ]
    n = len(outcomes)
    if not n:
        return {
            "validation_sample": 0,
            "journal_confidence_label": "no validation sample",
            "observed_outcome_rate": None,
        }
    wins = sum(1 for r in outcomes if r.get("outcome") == "win")
    rate = wins / n
    label = "journal confidence building" if n >= 3 else "requires validation"
    return {
        "validation_sample": n,
        "journal_confidence_label": label,
        "observed_outcome_rate": round(rate, 3),
    }


def journal_confidence_summary(*, universe: Optional[str] = None) -> List[Dict[str, Any]]:
    if universe:
        pairs = resolve_edge_scan_tickers(universe=universe)
        tickers = [p["ticker"] for p in pairs]
    else:
        tickers = sorted({r.get("ticker") for r in _load_entries() if r.get("ticker")})
    rows = []
    for sym in tickers:
        stats = journal_confidence_for_ticker(sym)
        if stats.get("validation_sample"):
            rows.append({"ticker": sym, **stats})
    return rows


def format_edge_journal_summary(rows: List[Dict[str, Any]]) -> str:
    if not rows:
        return "📓 Edge journal: no validation outcomes logged yet."
    lines = ["📓 Edge journal confidence summary", ""]
    for row in rows:
        rate = row.get("observed_outcome_rate")
        rate_txt = f"{float(rate):.0%}" if rate is not None else "—"
        lines.append(
            f"  · {row.get('ticker')}: n={row.get('validation_sample')} "
            f"observed outcome rate {rate_txt} · {row.get('journal_confidence_label')}"
        )
    return "\n".join(lines)
