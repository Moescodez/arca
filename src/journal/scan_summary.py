"""
Final scan decision summary (Phase 12).

Aggregates rules-first journal records into actionable end-of-scan output.
Research / decision-support only — no execution.
"""

from __future__ import annotations

from typing import Dict, List, Literal, Optional, TYPE_CHECKING

from configs.settings import MIN_RR, SCAN_GROUP_MARKET_CONTEXT, SCAN_GROUP_PRIMARY_LEVERAGED

if TYPE_CHECKING:
    from src.backtest.accuracy_lookup import AccuracyLookup

FinalAction = Literal["TRADE", "WATCH", "NO TRADE"]


def _rr_value(record: Dict) -> Optional[float]:
    rp = record.get("risk_plan") or {}
    rr = rp.get("risk_reward_ratio")
    if rr is None:
        return None
    try:
        return float(rr)
    except (TypeError, ValueError):
        return None


def _is_top_setup(record: Dict) -> bool:
    return (
        record.get("data_status") == "OK"
        and record.get("setup_label") in ("A", "B")
        and record.get("risk_status") != "BAD_RISK"
    )


def _top_setup_sort_key(record: Dict) -> tuple:
    rr = _rr_value(record)
    trade_yes = 0 if record.get("trade_allowed") else 1
    rr_distance = abs(rr - MIN_RR) if rr is not None else 999.0
    grade_rank = 0 if record.get("setup_label") == "A" else 1
    return (trade_yes, rr_distance, grade_rank, record.get("ticker", ""))


def _compact_setup(record: Dict) -> Dict:
    rp = record.get("risk_plan") or {}
    return {
        "ticker": record.get("ticker"),
        "scan_group": record.get("scan_group"),
        "rules_grade": record.get("setup_label"),
        "bias": record.get("trade_bias"),
        "phase": record.get("market_phase"),
        "data_status": record.get("data_status"),
        "risk_status": record.get("risk_status"),
        "trade_allowed": record.get("trade_allowed", False),
        "rr": rp.get("risk_reward_ratio"),
        "rr_quality": rp.get("rr_quality") or record.get("rr_quality"),
        "invalidation": rp.get("invalidation_price"),
        "target": rp.get("target_price"),
        "confidence": record.get("data_confidence_score"),
    }


def _improvement_hints(block_reasons: List[str]) -> str:
    hints: List[str] = []
    for reason in block_reasons:
        lower = reason.lower()
        if "r/r" in lower:
            hints.append(f"Need R/R ≥ {MIN_RR} (tighter invalidation or higher target)")
        elif "invalidation distance too far" in lower:
            hints.append("Need closer structure invalidation (≤15% from price)")
        elif "target price missing" in lower:
            hints.append("Need identifiable resistance/support target")
        elif "max loss" in lower:
            hints.append("Need defined invalidation / max loss per share")
        elif "data_status" in lower:
            hints.append("Need clean OHLCV data (data_status OK)")
        elif "position size too small" in lower:
            hints.append("Need wider stop or larger paper account for viable size")
        elif "setup grade" in lower:
            hints.append("Need rules grade A or B")
        elif "bias" in lower:
            hints.append("Need actionable long/short bias")
    if not hints:
        hints.append("Resolve risk gate blockers")
    return "; ".join(dict.fromkeys(hints))


def build_top_setups(records: List[Dict]) -> List[Dict]:
    """Tickers with OK data, A/B grade, risk not BAD_RISK; best R/R first."""
    candidates = [r for r in records if _is_top_setup(r)]
    ranked = sorted(candidates, key=_top_setup_sort_key)
    return [_compact_setup(r) for r in ranked]


def build_blocked_interesting(records: List[Dict]) -> List[Dict]:
    """A/B setups that failed the trade gate but remain research-worthy."""
    blocked: List[Dict] = []
    for record in records:
        if record.get("setup_label") not in ("A", "B"):
            continue
        if record.get("data_status") == "BAD_DATA":
            continue
        if record.get("trade_allowed"):
            continue
        reasons = record.get("block_reasons") or []
        if not reasons and record.get("trade_block_reason"):
            reasons = [record["trade_block_reason"]]
        blocked.append(
            {
                "ticker": record.get("ticker"),
                "scan_group": record.get("scan_group"),
                "rules_grade": record.get("setup_label"),
                "bias": record.get("trade_bias"),
                "data_status": record.get("data_status"),
                "risk_status": record.get("risk_status"),
                "reason_blocked": "; ".join(reasons) if reasons else "trade gate blocked",
                "would_need_to_improve": _improvement_hints(reasons),
                "rr": _rr_value(record),
            }
        )
    blocked.sort(key=lambda x: (0 if x["rules_grade"] == "A" else 1, x.get("ticker", "")))
    return blocked


def _ticker_read(record: Optional[Dict]) -> Optional[Dict]:
    if not record:
        return None
    rp = record.get("risk_plan") or {}
    return {
        "ticker": record.get("ticker"),
        "rules_grade": record.get("setup_label"),
        "bias": record.get("trade_bias"),
        "phase": record.get("market_phase"),
        "primary_trend": record.get("primary_trend"),
        "data_status": record.get("data_status"),
        "risk_status": record.get("risk_status"),
        "trade_allowed": record.get("trade_allowed", False),
        "rr": rp.get("risk_reward_ratio"),
        "summary": (
            f"{record.get('setup_label')} {str(record.get('trade_bias', '')).upper()} | "
            f"Data {record.get('data_status')} | Risk {record.get('risk_status')} | "
            f"Trade {'YES' if record.get('trade_allowed') else 'NO'}"
        ),
    }


def build_primary_soxl_soxs_read(records: List[Dict]) -> Dict:
    by_ticker = {r["ticker"]: r for r in records if r.get("ticker") in SCAN_GROUP_PRIMARY_LEVERAGED}
    soxl = _ticker_read(by_ticker.get("SOXL"))
    soxs = _ticker_read(by_ticker.get("SOXS"))

    preferred = None
    trade_candidates = []
    for ticker in ("SOXL", "SOXS"):
        rec = by_ticker.get(ticker)
        if rec and rec.get("trade_allowed"):
            trade_candidates.append(ticker)
    if len(trade_candidates) == 1:
        preferred = trade_candidates[0]
    elif len(trade_candidates) == 2:
        preferred = "SOXL" if by_ticker["SOXL"].get("setup_label") == "A" else "SOXS"

    lines = []
    for ticker in ("SOXL", "SOXS"):
        read = soxl if ticker == "SOXL" else soxs
        if read:
            lines.append(f"{ticker}: {read['summary']}")
        else:
            lines.append(f"{ticker}: not scanned")

    if preferred:
        read_line = f"Preferred leveraged ETF: {preferred} (paper research only)"
    elif soxl or soxs:
        read_line = "Preferred leveraged ETF: NONE (both blocked or unavailable)"
    else:
        read_line = "Preferred leveraged ETF: not scanned"

    return {
        "SOXL": soxl,
        "SOXS": soxs,
        "preferred_leveraged_etf": preferred,
        "read": read_line,
        "lines": lines,
    }


def build_semiconductor_bias(records: List[Dict]) -> Dict:
    group_records = [r for r in records if r.get("scan_group") == "semiconductor_leaders"]
    actionable = [r for r in group_records if r.get("setup_label") in ("A", "B", "C")]
    longs = sum(1 for r in actionable if r.get("trade_bias") == "long")
    shorts = sum(1 for r in actionable if r.get("trade_bias") == "short")
    watch = sum(1 for r in actionable if r.get("trade_bias") in ("watch", "neutral"))
    dominant = "mixed"
    if longs > shorts and longs > watch:
        dominant = "bullish"
    elif shorts > longs and shorts > watch:
        dominant = "bearish"
    elif watch >= longs and watch >= shorts:
        dominant = "neutral"
    return {
        "dominant_bias": dominant,
        "long_count": longs,
        "short_count": shorts,
        "watch_count": watch,
        "summary": f"{longs} LONG | {shorts} SHORT | {watch} WATCH/NEUTRAL",
    }


def build_market_context_summary(records: List[Dict], macro_ctx: Optional[dict], vix: float) -> Dict:
    macro_ctx = macro_ctx or {}
    by_ticker = {r["ticker"]: r for r in records if r.get("ticker") in SCAN_GROUP_MARKET_CONTEXT}
    context_reads = {}
    for ticker in SCAN_GROUP_MARKET_CONTEXT:
        rec = by_ticker.get(ticker)
        if rec:
            context_reads[ticker] = _ticker_read(rec)
    return {
        "vix": vix,
        "regime_bias": macro_ctx.get("context", "neutral"),
        "macro_context": macro_ctx.get("context", "neutral"),
        "SPY": context_reads.get("SPY"),
        "QQQ": context_reads.get("QQQ"),
        "summary": (
            f"VIX {vix:.1f} | Regime {str(macro_ctx.get('context', 'neutral')).upper()} | "
            + " | ".join(
                f"{t} {context_reads[t]['rules_grade']} {str(context_reads[t]['bias']).upper()}"
                for t in SCAN_GROUP_MARKET_CONTEXT
                if t in context_reads and context_reads[t]
            )
        ),
    }


def collect_data_warnings(records: List[Dict]) -> List[str]:
    warnings: List[str] = []
    for record in records:
        status = record.get("data_status")
        if status in ("WARNING", "BAD_DATA"):
            ticker = record.get("ticker", "?")
            detail = "; ".join(record.get("data_warnings") or []) or status
            warnings.append(f"{ticker}: {detail}")
    return warnings


def collect_risk_warnings(records: List[Dict]) -> List[str]:
    warnings: List[str] = []
    for record in records:
        if record.get("risk_warning"):
            warnings.append(f"{record.get('ticker', '?')}: {record['risk_warning']}")
        elif record.get("risk_status") == "BAD_RISK" and record.get("block_reasons"):
            warnings.append(
                f"{record.get('ticker', '?')}: {'; '.join(record['block_reasons'][:2])}"
            )
    return list(dict.fromkeys(warnings))


def derive_final_action(top_setups: List[Dict], blocked_interesting: List[Dict], records: List[Dict]) -> FinalAction:
    if any(s.get("trade_allowed") for s in top_setups):
        return "TRADE"
    if blocked_interesting:
        return "WATCH"
    if any(r.get("setup_label") in ("A", "B", "C") for r in records):
        return "WATCH"
    return "NO TRADE"


def build_scan_summary(
    records: List[Dict],
    *,
    macro_ctx: Optional[dict] = None,
    vix: float = 20.0,
    group_summary: Optional[Dict] = None,
    accuracy_lookup: Optional["AccuracyLookup"] = None,
) -> Dict:
    """Build full end-of-scan decision summary payload."""
    from src.journal.backtest_context import build_backtest_scan_summary

    top_setups = build_top_setups(records)
    blocked_interesting = build_blocked_interesting(records)
    primary_soxl_soxs_read = build_primary_soxl_soxs_read(records)
    semiconductor_bias = build_semiconductor_bias(records)
    market_context = build_market_context_summary(records, macro_ctx, vix)
    data_warnings = collect_data_warnings(records)
    risk_warnings = collect_risk_warnings(records)
    final_action = derive_final_action(top_setups, blocked_interesting, records)
    backtest_summary = (
        build_backtest_scan_summary(records, accuracy_lookup)
        if accuracy_lookup is not None
        else {"backtest_report_available": False}
    )

    return {
        "final_action": final_action,
        "primary_soxl_soxs_read": primary_soxl_soxs_read,
        "semiconductor_bias": semiconductor_bias,
        "market_context": market_context,
        "top_setups": top_setups,
        "blocked_interesting": blocked_interesting,
        "best_valid_setups": top_setups,
        "blocked_ab_setups": blocked_interesting,
        "data_warnings": data_warnings,
        "risk_warnings": risk_warnings,
        "group_summary": group_summary or {},
        **backtest_summary,
    }


def format_scan_summary_console(summary: Dict) -> str:
    """Render the research board summary for terminal output."""
    from configs.research_labels import (
        CONSOLE_SECTION_HEADERS,
        display_research_classification,
        display_risk_gate,
    )

    lines = [
        "",
        "=" * 60,
        CONSOLE_SECTION_HEADERS["FINAL_DECISION_SUMMARY"],
        "=" * 60,
        f"Market: {summary.get('market_context', {}).get('summary', 'N/A')}",
        f"Semiconductor bias: {summary.get('semiconductor_bias', {}).get('summary', 'N/A')}",
        "",
        "Primary SOXL/SOXS read:",
    ]
    for line in summary.get("primary_soxl_soxs_read", {}).get("lines", []):
        lines.append(f"  {line}")
    lines.append(f"  {summary.get('primary_soxl_soxs_read', {}).get('read', '')}")

    lines.extend(["", f"{CONSOLE_SECTION_HEADERS['TOP_SETUPS']} (research only):"])
    top = summary.get("top_setups") or []
    if top:
        for item in top[:5]:
            gate = display_risk_gate(bool(item.get("trade_allowed")))
            lines.append(
                f"  {item['ticker']} | {item['rules_grade']} {str(item['bias']).upper()} | "
                f"R/R {item.get('rr', 'N/A')} | {gate}"
            )
    else:
        lines.append("  (none today)")

    lines.extend(["", f"{CONSOLE_SECTION_HEADERS['BLOCKED_BUT_INTERESTING']}:"])
    blocked = summary.get("blocked_interesting") or []
    if blocked:
        for item in blocked[:8]:
            lines.append(
                f"  {item['ticker']} | {str(item['bias']).upper()} | "
                f"{item.get('reason_blocked', 'blocked')}"
            )
            lines.append(f"    → {item.get('would_need_to_improve', '')}")
    else:
        lines.append("  (none today)")

    data_warn = summary.get("data_warnings") or []
    if data_warn:
        lines.extend(["", "Data warnings:"])
        for w in data_warn[:5]:
            lines.append(f"  ⚠️  {w}")

    risk_warn = summary.get("risk_warnings") or []
    if risk_warn:
        lines.extend(["", "Risk warnings:"])
        for w in risk_warn[:5]:
            lines.append(f"  ⚠️  {w}")

    lines.extend(
        [
            "",
            f"{CONSOLE_SECTION_HEADERS['FINAL_ACTION']}: "
            f"{display_research_classification(summary.get('final_action', 'NO TRADE'))}",
        ]
    )

    if summary.get("backtest_report_available"):
        lines.extend(["", "Backtest history (latest accuracy report):"])
        strongest = summary.get("strongest_historically_supported_setup")
        if strongest:
            lines.append(
                f"  Strongest supported: {strongest.get('ticker')} — {strongest.get('pattern')} "
                f"({strongest.get('label')}, {strongest.get('win_rate')}% win, n={strongest.get('sample_size')})"
            )
        weak = summary.get("historically_weak_avoid_patterns") or []
        if weak:
            lines.append("  Historically weak/avoid:")
            for item in weak[:5]:
                lines.append(f"    · {item}")
        need_n = summary.get("setups_needing_more_sample_size") or []
        if need_n:
            lines.append("  Needs more sample size:")
            for item in need_n[:5]:
                lines.append(f"    · {item}")
    elif summary.get("backtest_report_available") is False:
        lines.extend(
            [
                "",
                "Backtest history: No backtest accuracy report found — run pattern backtest first.",
            ]
        )

    lines.extend(["=" * 60])
    return "\n".join(lines)
