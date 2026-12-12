"""
DATAEDGE1 — Fetch gap planner: prioritized actions for missing data.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.analyst_data_requirements import ALL_REQUIREMENTS, FieldRequirement
from src.data.data_coverage_audit import audit_ticker_coverage

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

PRIORITY_ORDER = {"Critical": 0, "High": 1, "Medium": 2, "Low": 3}

OHLCV_TECH_FIELDS = frozenset(
    {
        "ohlcv_history",
        "current_price",
        "ema_20",
        "ema_50",
        "ema_200",
        "rsi",
        "atr",
        "volume_trend",
        "support_levels",
        "resistance_levels",
        "trend_structure",
        "market_phase",
        "price_action",
        "timeframe_alignment",
        "benchmark_spy_qqq",
        "sector_etf_context",
        "data_quality",
        "volatility_atr",
        "gap_risk",
    }
)

FUNDAMENTALS_FIELDS = frozenset(
    {
        "revenue",
        "revenue_growth",
        "eps",
        "net_income",
        "gross_margin",
        "operating_margin",
        "net_margin",
        "free_cash_flow",
        "cash",
        "debt",
        "debt_to_equity",
        "valuation_ratios",
        "trailing_pe",
        "forward_pe",
        "price_to_sales",
        "market_cap",
        "sector",
        "industry",
        "business_description",
        "risk_flags",
    }
)

CATALYST_FIELDS = frozenset(
    {
        "earnings_date",
        "earnings_beat_miss",
        "earnings_calendar",
        "latest_news",
        "sec_filing_summaries",
        "analyst_rating_changes",
        "company_events",
        "macro_sector_catalyst",
        "guidance_catalyst_notes",
        "manual_quartr_notes",
        "manual_notion_notes",
    }
)

OPTIONS_FIELDS = frozenset(
    {
        "options_chain",
        "bid_ask_spread",
        "volume",
        "open_interest",
        "implied_volatility",
        "greeks",
        "expiration_date",
        "dte",
        "liquidity_flags",
        "manual_contract_checklist",
        "options_liquidity_risk",
    }
)

PATTERN_BACKTEST_FIELDS = frozenset(
    {
        "detected_pattern",
        "detected_patterns",
        "primary_pattern",
        "pattern_direction",
        "pattern_quality",
        "pattern_target",
        "historical_sample_size",
        "historical_win_rate",
        "avg_forward_return",
        "false_breakout_rate",
        "avg_realized_rr",
        "pattern_dependability_label",
        "pattern_warning",
    }
)

RISK_FIELDS = frozenset(
    {
        "invalidation_level",
        "target_level",
        "risk_reward",
        "invalidation",
        "invalidation_distance",
        "position_risk",
        "data_confidence_risk",
        "swing_risk_status",
        "daily_risk_gate_status",
        "earnings_event_risk",
    }
)


def _cli_command(*tokens: str) -> str:
    """Build a copy-paste-safe CLI command with single spaces between tokens."""
    return " ".join(str(t).strip() for t in tokens if str(t).strip())


def _normalize_command_spacing(text: str) -> str:
    """Fix common spacing concatenation bugs in generated commands."""
    if not text:
        return text
    lines = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.lower().startswith(("note:", "alt:", "set ", "manual review:", "options chain", "review preferred")):
            lines.append(line)
            continue
        line = re.sub(r"pythonmain\.py", "python main.py", line, flags=re.IGNORECASE)
        line = re.sub(r"main\.py([a-zA-Z])", r"main.py \1", line)
        line = re.sub(r"(\S)--([a-zA-Z])", r"\1 --\2", line)
        line = re.sub(r"(\w)(python\s+main\.py)", r"\1 \2", line)
        line = re.sub(r"\s+", " ", line).strip()
        lines.append(line)
    return "\n".join(lines)


def _priority(req: FieldRequirement, missing: bool) -> str:
    if not missing:
        return "Low"
    if req.required_for_high_conviction and req.missing_behavior == "FAIL":
        return "Critical"
    if req.required_for_high_conviction:
        return "High"
    if req.required_for_grade:
        return "Medium"
    return "Low"


def _command_action(req: FieldRequirement, *, ticker: str = "TICKER") -> str:
    """Map missing field to the correct refresh command family (not OHLCV for fundamentals/options)."""
    field = req.field_name
    sym = (ticker or "TICKER").strip().upper()

    if field in OHLCV_TECH_FIELDS:
        primary = _cli_command("python", "main.py", "cache-ohlcv", "--tickers", sym)
        alt = _cli_command("python", "main.py", "refresh-multi-source-data", "--tickers", sym, "--safe")
        return _normalize_command_spacing(f"{primary}\nAlt: {alt}")

    if field in FUNDAMENTALS_FIELDS:
        cmd = _cli_command("python", "main.py", "refresh-multi-source-data", "--tickers", sym, "--safe")
        note = (
            "Note: No dedicated fundamentals refresh command found — use refresh-multi-source-data "
            "or manually verify via SEC/Yahoo/Alpha Vantage."
        )
        return _normalize_command_spacing(f"{cmd}\n{note}")

    if field in CATALYST_FIELDS:
        cmd = _cli_command("python", "main.py", "catalyst-research", sym)
        if req.preferred_source == "sec_edgar":
            return _normalize_command_spacing(f"Set SEC_EDGAR_USER_AGENT and run: {cmd}")
        if req.preferred_source in ("finnhub", "newsapi"):
            key = "FINNHUB_API_KEY" if req.preferred_source == "finnhub" else "NEWS_API_KEY"
            return _normalize_command_spacing(f"Set {key} and run: {cmd}")
        return _normalize_command_spacing(cmd)

    if field in OPTIONS_FIELDS:
        if req.preferred_source.startswith("manual_"):
            return "Options chain source required — manual broker chain review required."
        cmd = _cli_command("python", "main.py", "refresh-multi-source-data", "--tickers", sym, "--safe")
        note = "Note: Options chain source required — manual broker chain review required."
        return _normalize_command_spacing(f"{cmd}\n{note}")

    if field in PATTERN_BACKTEST_FIELDS:
        return _normalize_command_spacing(_cli_command("python", "main.py", "pattern-accuracy", "--ticker", sym))

    if field in RISK_FIELDS:
        if req.preferred_source == "risk_plan":
            return "Review preferred source: risk_plan / evidence_completeness_gate / source_confidence"
        if req.preferred_source in ("local_ohlcv_cache", "yahoo_finance"):
            primary = _cli_command("python", "main.py", "cache-ohlcv", "--tickers", sym)
            alt = _cli_command("python", "main.py", "refresh-multi-source-data", "--tickers", sym, "--safe")
            return _normalize_command_spacing(f"{primary}\nAlt: {alt}")
        return "Review preferred source: risk_plan"

    src = req.preferred_source
    if src.startswith("manual_"):
        return f"Manual review: import {src.replace('manual_', '')} notes"
    if src == "local_pattern_accuracy":
        return _normalize_command_spacing(_cli_command("python", "main.py", "pattern-accuracy", "--ticker", sym))
    if src in ("finnhub", "sec_edgar", "newsapi"):
        key = {"finnhub": "FINNHUB_API_KEY", "sec_edgar": "SEC_EDGAR_USER_AGENT", "newsapi": "NEWS_API_KEY"}[src]
        cmd = _cli_command("python", "main.py", "catalyst-research", sym)
        return _normalize_command_spacing(f"Set {key} and run: {cmd}")
    if src in ("local_ohlcv_cache", "polygon"):
        primary = _cli_command("python", "main.py", "cache-ohlcv", "--tickers", sym)
        alt = _cli_command("python", "main.py", "refresh-multi-source-data", "--tickers", sym, "--safe")
        return _normalize_command_spacing(f"{primary}\nAlt: {alt}")
    return f"Review preferred source: {src}"


def build_fetch_gap_plan(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    coverage = audit_ticker_coverage(record)
    missing_all = set()
    for desk in coverage.get("desks", {}).values():
        missing_all.update(desk.get("missing_fields") or [])

    plans: List[Dict[str, Any]] = []
    for req in ALL_REQUIREMENTS:
        if req.field_name not in missing_all:
            continue
        backup = req.backup_sources[0] if req.backup_sources else ""
        ticker = str(record.get("ticker") or "").strip().upper()
        plans.append(
            {
                "ticker": record.get("ticker"),
                "missing_field": req.field_name,
                "analyst_desk": req.analyst_desk,
                "priority": _priority(req, True),
                "why_it_matters": req.notes or f"Required for {req.analyst_desk} desk scoring",
                "preferred_source": req.preferred_source,
                "backup_source": backup,
                "command_or_manual_action": _command_action(req, ticker=ticker),
                "expected_impact_on_grade": "May improve confidence" if req.required_for_grade else "Optional enrichment",
                "required_for_high_conviction": req.required_for_high_conviction,
                "current_status": req.missing_behavior,
                "manual_review_required": req.preferred_source.startswith("manual_") or req.missing_behavior == "WARNING",
            }
        )

    plans.sort(key=lambda p: PRIORITY_ORDER.get(str(p.get("priority")), 9))
    return plans


def run_fetch_gap_plan(
    *,
    ticker: Optional[str] = None,
    latest: bool = False,
    top: Optional[int] = None,
) -> Dict[str, Any]:
    from src.verification.common import resolve_records

    records, source = resolve_records(ticker=ticker, latest=latest, top=top)
    all_plans: List[Dict[str, Any]] = []
    for rec in records:
        all_plans.extend(build_fetch_gap_plan(rec))

    return {
        "title": "Fetch Gap Plan (DATAEDGE1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "plans": all_plans,
        "summary": f"{len(all_plans)} gap actions across {len(records)} ticker(s)",
    }


def _format_plan_markdown_entry(plan: Dict[str, Any]) -> List[str]:
    """Render one gap plan row with copy-paste-safe command lines."""
    header = (
        f"- **{plan.get('ticker')}** | {plan.get('missing_field')} | {plan.get('analyst_desk')} | "
        f"{plan.get('priority')}"
    )
    lines = [header]
    action = _normalize_command_spacing(str(plan.get("command_or_manual_action") or ""))
    for part in action.splitlines():
        part = part.strip()
        if not part:
            continue
        lower = part.lower()
        if lower.startswith("alt:"):
            cmd = _normalize_command_spacing(part.split(":", 1)[1].strip())
            lines.append(f"  - Alt: `{cmd}`")
        elif "and run:" in lower:
            prefix, cmd = part.split("and run:", 1)
            cmd = _normalize_command_spacing(cmd.strip())
            lines.append(f"  - {prefix.strip()} and run: `{cmd}`")
        elif lower.startswith(("note:", "manual review:", "options chain", "review preferred")):
            lines.append(f"  - {part}")
        else:
            lines.append(f"  - `{part}`")
    return lines


def write_fetch_gap_plan(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    import json

    js = REPORTS / f"fetch_gap_plan_{ts}.json"
    md = REPORTS / f"fetch_gap_plan_{ts}.md"
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# {payload.get('title')}", "", f"**Generated:** {payload.get('generated_at')}", ""]
    for p in payload.get("plans") or []:
        lines.extend(_format_plan_markdown_entry(p))
        lines.append("")
    md.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    return {"json": str(js), "markdown": str(md)}


def format_fetch_gap_console(payload: Dict[str, Any]) -> str:
    lines = ["", "FETCH GAP PLAN", "=" * 50, payload.get("summary", "")]
    for p in (payload.get("plans") or [])[:15]:
        lines.append(f"  {p.get('ticker')} | {p.get('missing_field')} | {p.get('priority')} | {p.get('preferred_source')}")
    return "\n".join(lines)
