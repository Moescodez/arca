"""
FULL TERMINAL — normalized per-ticker research data layout.

Runtime artifacts under data/research/companies/{TICKER}/ — not committed.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from src.utils.instrument_id import contained_instrument_dir, normalize_instrument_id

ROOT = Path(__file__).resolve().parents[2]
COMPANIES_ROOT = ROOT / "data" / "research" / "companies"

ARTIFACT_FILES = (
    "profile.json",
    "fundamentals.json",
    "technicals.json",
    "patterns.json",
    "strategy_backtests.json",
    "risk_plan.json",
    "news.json",
    "catalysts.json",
    "earnings_intel.json",
    "analysts.json",
    "ai_thesis.json",
    "journal.json",
    "manual_patterns.json",
    "options_chain.json",
    "options_research.json",
    "options_liquidity.json",
    "options_strategy_match.json",
    "confluence.json",
    "setup_quality.json",
    "source_health.json",
    "workspace.json",
    "llm_research_packet.json",
    "ai_evaluation.json",
    "ai_evidence_packet.json",
    "ai_research_brief.json",
)


def company_dir(ticker: str) -> Path:
    return contained_instrument_dir(COMPANIES_ROOT, ticker)


def artifact_path(ticker: str, name: str) -> Path:
    if Path(name).name != name or not name.endswith(".json"):
        raise ValueError("Ticker artifact name must be a JSON filename")
    return company_dir(ticker) / name


def _read_json(path: Path) -> Optional[Dict[str, Any]]:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")


def load_artifact(ticker: str, name: str) -> Optional[Dict[str, Any]]:
    return _read_json(artifact_path(ticker, name))


def save_artifact(ticker: str, name: str, payload: Dict[str, Any]) -> Path:
    path = artifact_path(ticker, name)
    payload.setdefault("ticker", normalize_instrument_id(ticker))
    payload.setdefault("updated_at", datetime.now(timezone.utc).replace(microsecond=0).isoformat())
    payload.setdefault("research_only", True)
    _write_json(path, payload)
    return path


def list_artifacts(ticker: str) -> Dict[str, str]:
    """Return artifact name -> status (present/missing)."""
    sym = ticker.upper()
    out: Dict[str, str] = {}
    for name in ARTIFACT_FILES:
        p = artifact_path(sym, name)
        out[name] = "present" if p.exists() else "missing"
    return out


def load_ticker_bundle(ticker: str) -> Dict[str, Any]:
    """Load all present artifacts for a ticker."""
    sym = ticker.upper()
    bundle: Dict[str, Any] = {"ticker": sym, "artifacts": list_artifacts(sym)}
    for name in ARTIFACT_FILES:
        key = name.replace(".json", "")
        data = load_artifact(sym, name)
        if data is not None:
            bundle[key] = data
    return bundle


def ensure_company_structure(ticker: str) -> Path:
    d = company_dir(ticker)
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_user_strategy() -> Dict[str, Any]:
    path = ROOT / "configs" / "user_strategy.yaml"
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def load_universes_config() -> Dict[str, Any]:
    path = ROOT / "configs" / "universes.yaml"
    if not path.exists():
        return {"universes": {}}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {"universes": {}}


def resolve_universe_tickers(universe_key: str) -> List[str]:
    cfg = load_universes_config()
    universes = cfg.get("universes") or {}
    entry = universes.get(universe_key) or {}
    tickers = list(entry.get("tickers") or [])
    override = ROOT / "data" / "universes" / f"{universe_key}.json"
    if override.exists():
        try:
            data = json.loads(override.read_text(encoding="utf-8"))
            if data.get("tickers"):
                tickers = list(data["tickers"])
        except Exception:
            pass
    return [str(t).upper() for t in tickers if t and isinstance(t, (str, int))]


def list_universes() -> List[Dict[str, Any]]:
    cfg = load_universes_config()
    universes = cfg.get("universes") or {}
    rows = []
    for key, entry in universes.items():
        tickers = resolve_universe_tickers(key)
        rows.append(
            {
                "key": key,
                "label": entry.get("label") or key,
                "description": entry.get("description") or "",
                "ticker_count": len(tickers),
                "tickers": tickers[:10],
            }
        )
    return rows


def source_status_for_artifact(data: Optional[Dict[str, Any]]) -> str:
    if data is None:
        return "missing"
    return str(data.get("source_status") or data.get("data_status") or "verified")


def resolve_instrument_type(ticker: str, unified_state: Optional[Dict[str, Any]] = None) -> str:
    """Return ``ETF`` or ``STOCK`` from unified state, fundamentals, or pipeline config."""
    state = unified_state or {}
    explicit = str(state.get("type") or state.get("instrument_type") or "").upper()
    if explicit in ("ETF", "STOCK"):
        return explicit

    sym = str(ticker or state.get("ticker") or "").strip().upper()
    if sym.startswith("$"):
        sym = sym[1:]

    from configs.company_evaluation import KNOWN_ETF_TICKERS

    if sym in KNOWN_ETF_TICKERS:
        return "ETF"

    holdings_block = state.get("holdings") or {}
    top = holdings_block.get("top_holdings") or []
    source = str(holdings_block.get("source") or "")
    if top and source in ("live", "fallback"):
        return "ETF"

    fundamentals = load_artifact(sym, "fundamentals.json") or {}
    if fundamentals.get("is_etf") is True or str(fundamentals.get("quote_type") or "").upper() == "ETF":
        return "ETF"
    if fundamentals.get("is_etf") is False:
        return "STOCK"

    from src.research.pipeline_config import load_pipeline_config

    config = load_pipeline_config(sym)
    if sym in (config.get("etf_holdings_fallback") or {}):
        return "ETF"
    if sym in (config.get("issuer_meta") or {}):
        return "ETF"

    return "STOCK"


def load_stock_profile(ticker: str) -> Dict[str, Any]:
    """Company name, sector, industry, and market cap from profile/fundamentals artifacts."""
    sym = ticker.upper().strip()
    profile = load_artifact(sym, "profile.json") or {}
    fundamentals = load_artifact(sym, "fundamentals.json") or {}
    overview = profile.get("overview") or {}

    return {
        "company_name": (
            overview.get("company_name")
            or fundamentals.get("company_name")
            or fundamentals.get("shortName")
            or ""
        ),
        "sector": overview.get("sector") or fundamentals.get("sector") or "—",
        "industry": overview.get("industry") or fundamentals.get("industry") or "—",
        "market_cap": overview.get("market_cap") or fundamentals.get("market_cap"),
    }
