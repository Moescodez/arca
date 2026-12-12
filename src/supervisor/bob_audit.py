"""Bob — ThesisIQ Supervisor audit agent for ticker artifact gaps."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.research.ticker_data import COMPANIES_ROOT, load_artifact
from src.ui.ticker_manifest_page import _collect_missing_fields

CRITICAL_UNIFIED_PATHS: Tuple[Tuple[str, str], ...] = (
    ("market_data.last_close", "market_data.last_close"),
    ("market_data.rsi_14", "market_data.rsi_14"),
    ("holdings.top_holdings", "holdings.top_holdings"),
    ("support_resistance.supports", "support_resistance.supports"),
    ("support_resistance.resistances", "support_resistance.resistances"),
    ("macro.vix", "macro.vix"),
)

CRITICAL_EVAL_PATHS: Tuple[Tuple[str, str], ...] = (
    ("risk.downside_target", "risk.downside_target"),
    ("risk.upside_target", "risk.upside_target"),
    ("technical.trend_signal", "technical.trend_signal"),
)


def _get_nested(data: Dict[str, Any], path: str) -> Any:
    cur: Any = data
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _present(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, (list, dict, str)) and not val:
        return False
    return True


def _is_ticker_dir(path: Path) -> bool:
    if not path.is_dir() or path.name.startswith("."):
        return False
    sym = path.name.upper()
    if " " in sym or len(sym) > 6:
        return False
    return sym.replace(".", "").isalnum()


def list_initialized_tickers() -> List[str]:
    """Tickers under data/research/companies/ with unified_state or analyst_evaluations."""
    if not COMPANIES_ROOT.exists():
        return []
    out: List[str] = []
    for p in sorted(COMPANIES_ROOT.iterdir()):
        if not _is_ticker_dir(p):
            continue
        if (p / "unified_state.json").is_file() or (p / "analyst_evaluations.json").is_file():
            out.append(p.name.upper())
    return out


def _file_age_hours(path: Path) -> Optional[float]:
    try:
        mtime = path.stat().st_mtime
        return (datetime.now(timezone.utc).timestamp() - mtime) / 3600.0
    except OSError:
        return None


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def _load_ticker_artifacts(ticker: str) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    d = COMPANIES_ROOT / ticker.upper()
    return _read_json(d / "unified_state.json"), _read_json(d / "analyst_evaluations.json")


def _collect_gaps(ticker: str) -> Tuple[List[str], Dict[str, Any]]:
    unified, evaluations = _load_ticker_artifacts(ticker)
    meta: Dict[str, Any] = {
        "has_unified": bool(unified),
        "has_evaluations": bool(evaluations),
        "unified_age_h": None,
        "eval_age_h": None,
    }
    ticker_dir = COMPANIES_ROOT / ticker.upper()
    u_path = ticker_dir / "unified_state.json"
    e_path = ticker_dir / "analyst_evaluations.json"
    if u_path.is_file():
        meta["unified_age_h"] = _file_age_hours(u_path)
    if e_path.is_file():
        meta["eval_age_h"] = _file_age_hours(e_path)

    missing: List[str] = []
    if not unified:
        missing.append("unified_state.json")
    if not evaluations:
        missing.append("analyst_evaluations.json")

    if unified and evaluations:
        missing.extend(_collect_missing_fields(unified, evaluations))

    if unified:
        for label, path in CRITICAL_UNIFIED_PATHS:
            if not _present(_get_nested(unified, path)) and label not in missing:
                missing.append(label)
    if evaluations:
        for label, path in CRITICAL_EVAL_PATHS:
            if not _present(_get_nested(evaluations, path)) and label not in missing:
                missing.append(label)

    from src.research.ticker_data import resolve_instrument_type

    if resolve_instrument_type(ticker, unified) == "STOCK":
        missing = [field for field in missing if not field.startswith("holdings.")]

    # Deduplicate while preserving order.
    seen: set[str] = set()
    ordered: List[str] = []
    for field in missing:
        if field not in seen:
            seen.add(field)
            ordered.append(field)
    return ordered, meta


def _weekend_note() -> bool:
    return datetime.now(timezone.utc).weekday() >= 5


def _diagnose_field(field: str, ticker: str, meta: Dict[str, Any]) -> str:
    sym = ticker.upper()
    if field == "unified_state.json":
        return (
            f"{sym} has a company workspace but no unified_state.json — "
            "the research pipeline has not exported market/macro/holdings data yet."
        )
    if field == "analyst_evaluations.json":
        return (
            f"{sym} is missing analyst_evaluations.json — "
            "the six-desk analyst network has not run (or export failed)."
        )

    # Price / OHLCV gaps
    if "last_close" in field:
        if _weekend_note():
            return (
                "Session close is empty — US equity markets are typically closed on weekends; "
                "Yahoo Finance may not publish a fresh last_close until the next session."
            )
        age = meta.get("unified_age_h")
        if age is not None and age > 72:
            return (
                f"unified_state.json is ~{int(age)}h old and last_close is empty — "
                "stale cache or a failed OHLCV refresh (common after Yahoo rate limits)."
            )
        return (
            "OHLCV fetch returned no last_close — likely Yahoo empty response, "
            "HTTP 429 rate limit, or a network timeout during research-ticker."
        )

    if "rsi_14" in field or "market_data" in field:
        return (
            "Technical indicators depend on OHLCV history — "
            "missing price bars block RSI/SMA computation."
        )

    if "top_holdings" in field:
        fund = load_artifact(sym, "fundamentals.json") or {}
        if fund.get("is_etf") is False:
            return (
                f"{sym} is treated as a single-name equity — top_holdings is ETF-specific "
                "and may remain empty by design."
            )
        return (
            "Holdings block is empty — ETF constituent feed unavailable, "
            "or holdings desk not run after unified state export."
        )

    if "support_resistance" in field:
        return (
            "Pivot/support-resistance scan needs sufficient daily OHLCV — "
            "short history or missing closes prevent level detection."
        )

    if "downside_target" in field or "upside_target" in field or "risk." in field:
        return (
            "Risk desk cannot set scenario targets without valid support/resistance levels "
            "and a reference last_close."
        )

    if "vix" in field or "macro" in field:
        return (
            "Macro snapshot missing VIX/TNX — Yahoo macro tickers (^VIX, ^TNX) "
            "may be unreachable or throttled."
        )

    if "trend_signal" in field or "technical" in field:
        return (
            "Technical analyst output incomplete — usually follows missing market_data "
            "or an interrupted analyst-network pass."
        )

    age = meta.get("unified_age_h")
    if age is not None and age > 168:
        return f"Artifact gap with week-old unified_state (~{int(age)}h) — data likely stale."
    return f"Critical field `{field}` is missing or empty in cached research artifacts."


def _prescribe_for_fields(ticker: str, fields: List[str]) -> str:
    sym = ticker.upper()
    cmds: List[str] = []
    if "unified_state.json" in fields or any(
        f.startswith(("market_data", "holdings", "support_resistance", "macro")) for f in fields
    ):
        cmds.append(f"python main.py research-ticker --ticker {sym}")
    if "analyst_evaluations.json" in fields or any(
        f.startswith(("risk.", "technical.", "macro.", "holdings.", "catalyst.", "final_thesis"))
        for f in fields
    ):
        cmds.append(f"python main.py research-ticker --ticker {sym}")
    if any("fundamentals" in f or "top_holdings" in f for f in fields):
        cmds.append(f"python main.py populate-workspace --tickers {sym} --safe --fast")
    if any("vix" in f or "macro" in f for f in fields):
        cmds.append("Verify Yahoo Finance access; retry after rate-limit cooldown (~15 min).")
    if not cmds:
        cmds.append(f"python main.py auto-improve --once --safe --tickers {sym}")
    else:
        cmds.append(f"python main.py auto-improve --once --safe --tickers {sym}")
    # Deduplicate commands
    seen: set[str] = set()
    unique: List[str] = []
    for c in cmds:
        if c not in seen:
            seen.add(c)
            unique.append(c)
    return " · ".join(unique[:4])


def run_bob_audit(*, tickers: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """
    Scan initialized tickers for missing critical research fields.

    Returns one dict per ticker with gaps:
      ticker, missing_fields, diagnostic, prescription, generated_at
    """
    universe = [t.upper() for t in tickers] if tickers else list_initialized_tickers()
    results: List[Dict[str, Any]] = []
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()

    for sym in universe:
        fields, meta = _collect_gaps(sym)
        if not fields:
            continue
        diagnostics = [_diagnose_field(f, sym, meta) for f in fields[:6]]
        diagnostic = " ".join(diagnostics[:2])
        if len(diagnostics) > 2:
            diagnostic += f" (+{len(fields) - 2} more gap(s): {', '.join(fields[2:5])})"

        results.append(
            {
                "ticker": sym,
                "missing_fields": fields,
                "diagnostic": diagnostic,
                "prescription": _prescribe_for_fields(sym, fields),
                "artifact_meta": meta,
                "generated_at": now,
            }
        )

    return results


def load_bob_audit_cached() -> List[Dict[str, Any]]:
    """Read-only helper for tests — runs live scan (no separate cache file)."""
    return run_bob_audit()
