"""
PD1G — Market summary from engine outputs (no invented facts).

DATAEDGE1: safe handling for dict/str/list/None field shapes — never crash on malformed rows.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

from src.journal.scan_summary import build_market_context_summary
from src.opportunity.research_board_export import (
    find_latest_research_board_json,
    load_records_from_full_json,
)

EXPORT_PREFIX = "market_summary"


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")


def _type_name(value: Any) -> str:
    if value is None:
        return "None"
    return type(value).__name__


def _record_malformed(
    malformed: List[Dict[str, str]],
    *,
    field: str,
    expected: str,
    value: Any,
    warning: str,
) -> None:
    malformed.append(
        {
            "malformed_field": field,
            "expected_type": expected,
            "actual_type": _type_name(value),
            "warning": warning,
        }
    )


def _safe_dict(
    value: Any,
    *,
    field: str,
    malformed: List[Dict[str, str]],
    text_key: str = "context",
) -> Dict[str, Any]:
    """Normalize value to dict; strings become {text_key: value}."""
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        text = value.strip()
        _record_malformed(
            malformed,
            field=field,
            expected="dict",
            value=value,
            warning=f"Treated string as text label for {field}",
        )
        return {text_key: text or "neutral", "_raw_text": text}
    if isinstance(value, list):
        _record_malformed(
            malformed,
            field=field,
            expected="dict",
            value=value,
            warning=f"Treated list as missing structured {field}",
        )
        return {}
    _record_malformed(
        malformed,
        field=field,
        expected="dict",
        value=value,
        warning=f"Unsupported type for {field} — using empty dict",
    )
    return {}


def _safe_text(value: Any, *, field: str, malformed: List[Dict[str, str]], default: str = "") -> str:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip() or default
    if isinstance(value, dict):
        for key in ("label", "context", "summary", "text", "name"):
            if value.get(key):
                _record_malformed(
                    malformed,
                    field=field,
                    expected="str",
                    value=value,
                    warning=f"Extracted text from dict field {field}.{key}",
                )
                return str(value[key])
        return default
    if isinstance(value, list):
        parts = [_safe_text(v, field=field, malformed=malformed, default="") for v in value[:6]]
        parts = [p for p in parts if p]
        if parts:
            _record_malformed(
                malformed,
                field=field,
                expected="str",
                value=value,
                warning=f"Joined list items for {field}",
            )
            return "; ".join(parts)
        return default
    _record_malformed(
        malformed,
        field=field,
        expected="str",
        value=value,
        warning=f"Coerced {field} to string",
    )
    return str(value)


def _safe_record_list(records: Sequence[Any], malformed: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for i, item in enumerate(records):
        if isinstance(item, dict):
            out.append(item)
            continue
        _record_malformed(
            malformed,
            field=f"records[{i}]",
            expected="dict",
            value=item,
            warning="Skipped non-dict research record row",
        )
    return out


def _safe_float(value: Any, *, field: str, malformed: List[Dict[str, str]], default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        _record_malformed(
            malformed,
            field=field,
            expected="float",
            value=value,
            warning=f"Could not parse numeric {field}",
        )
        return default


def _extract_macro_context(
    records: Sequence[Dict[str, Any]],
    malformed: List[Dict[str, str]],
) -> Dict[str, Any]:
    macro: Dict[str, Any] = {}
    for rec in records:
        raw = rec.get("macro_context")
        if raw is None:
            continue
        if isinstance(raw, dict):
            macro = raw
            break
        if isinstance(raw, str) and raw.strip():
            macro = _safe_dict(raw, field="macro_context", malformed=malformed)
            break
        _record_malformed(
            malformed,
            field="macro_context",
            expected="dict or str",
            value=raw,
            warning="Ignored unsupported macro_context shape",
        )
    return macro


def _extract_vix(records: Sequence[Dict[str, Any]], malformed: List[Dict[str, str]]) -> float:
    for rec in records:
        if rec.get("vix") is not None:
            return _safe_float(rec["vix"], field="vix", malformed=malformed, default=20.0)
    return 20.0


def _theme_strength(
    records: Sequence[Dict[str, Any]],
    malformed: List[Dict[str, str]],
) -> Dict[str, List[str]]:
    themes: Dict[str, List[str]] = {}
    for rec in records:
        theme = _safe_text(
            rec.get("theme") or rec.get("category"),
            field="theme",
            malformed=malformed,
            default="Other",
        )
        ticker = _safe_text(rec.get("ticker"), field="ticker", malformed=malformed, default="")
        grade = _safe_text(
            rec.get("setup_label") or rec.get("technical_grade"),
            field="setup_label",
            malformed=malformed,
            default="",
        )
        if not ticker:
            continue
        themes.setdefault(theme, []).append(f"{ticker}({grade})")
    ranked = sorted(themes.items(), key=lambda x: len(x[1]), reverse=True)
    strongest = [f"{t}: {', '.join(v[:4])}" for t, v in ranked[:3]]
    weakest = [f"{t}: {', '.join(v[:4])}" for t, v in ranked[-3:]] if len(ranked) >= 3 else []
    return {"strongest": strongest, "weakest": weakest}


def _source_confidence_notes(
    records: Sequence[Dict[str, Any]],
    malformed: List[Dict[str, str]],
) -> List[str]:
    notes: List[str] = []
    for rec in records[:12]:
        ticker = _safe_text(rec.get("ticker"), field="ticker", malformed=malformed, default="?")
        agreement_raw = rec.get("source_agreement_status")
        label_raw = rec.get("source_confidence_label")

        agreement = _safe_text(agreement_raw, field="source_agreement_status", malformed=malformed, default="")
        label = _safe_text(label_raw, field="source_confidence_label", malformed=malformed, default="")

        if agreement_raw is None and label_raw is None:
            _record_malformed(
                malformed,
                field="source_agreement_status",
                expected="str or dict",
                value=None,
                warning=f"{ticker}: source agreement missing — manual review required",
            )
            continue
        if agreement or label:
            notes.append(f"{ticker}: {label or agreement}")
    return notes


def _catalyst_theme_notes(
    records: Sequence[Dict[str, Any]],
    malformed: List[Dict[str, str]],
) -> List[str]:
    lines: List[str] = []
    for rec in records[:12]:
        ticker = _safe_text(rec.get("ticker"), field="ticker", malformed=malformed, default="")
        if not ticker:
            continue
        desk = rec.get("analyst_reports")
        desk = _safe_dict(desk, field="analyst_reports", malformed=malformed) if desk is not None else {}
        catalyst = _safe_dict(desk.get("catalyst_quartr"), field="catalyst_quartr", malformed=malformed)
        label = _safe_text(
            catalyst.get("catalyst_label") or rec.get("catalyst_type"),
            field="catalyst_label",
            malformed=malformed,
            default="",
        )
        if label:
            lines.append(f"{ticker}: {label}")
    return lines


def build_market_summary(
    records: Sequence[Any],
    *,
    tickers: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    malformed: List[Dict[str, str]] = []
    normalized_records = _safe_record_list(records, malformed)

    tickers = [t.upper() for t in (tickers or [])]
    filtered = [
        r
        for r in normalized_records
        if not tickers or _safe_text(r.get("ticker"), field="ticker", malformed=malformed, default="").upper() in tickers
    ]
    if not filtered:
        filtered = list(normalized_records)

    vix = _extract_vix(filtered, malformed)
    macro = _extract_macro_context(filtered, malformed)

    try:
        market_ctx = build_market_context_summary(filtered, macro, vix)
    except Exception as exc:
        _record_malformed(
            malformed,
            field="market_context_summary",
            expected="dict",
            value=str(exc),
            warning=f"Market context build failed — using fallback: {exc}",
        )
        market_ctx = {
            "vix": vix,
            "regime_bias": macro.get("context", "neutral"),
            "summary": "Market context unavailable — missing or malformed inputs.",
            "SPY": None,
            "QQQ": None,
        }

    themes = _theme_strength(filtered, malformed)

    missing_warnings: List[str] = []
    if not market_ctx.get("SPY"):
        missing_warnings.append("SPY OHLCV/context missing from scan records")
    if not market_ctx.get("QQQ"):
        missing_warnings.append("QQQ OHLCV/context missing from scan records")

    # DATAFILL1: fallback to cached market context when scan records lack SPY/QQQ
    if not market_ctx.get("SPY") or not market_ctx.get("QQQ"):
        try:
            from src.data.datafill.refresh_market_context import load_market_context_cache

            cached = load_market_context_cache() or {}
            benchmarks = cached.get("benchmarks") or {}
            if not market_ctx.get("SPY") and benchmarks.get("SPY"):
                spy_b = benchmarks["SPY"]
                market_ctx["SPY"] = f"trend={spy_b.get('trend_20ema')} close={spy_b.get('close')} (cache)"
            if not market_ctx.get("QQQ") and benchmarks.get("QQQ"):
                qqq_b = benchmarks["QQQ"]
                market_ctx["QQQ"] = f"trend={qqq_b.get('trend_20ema')} close={qqq_b.get('close')} (cache)"
            if market_ctx.get("SPY") and "SPY OHLCV/context missing" in (missing_warnings[-1:] or [""])[0]:
                missing_warnings = [w for w in missing_warnings if "SPY" not in w]
            if market_ctx.get("QQQ") and any("QQQ" in w for w in missing_warnings):
                missing_warnings = [w for w in missing_warnings if "QQQ" not in w]
            if cached.get("risk_on_off_label"):
                market_ctx.setdefault("regime_bias", cached.get("risk_on_off_label"))
        except Exception:
            pass

    source_conf = _source_confidence_notes(filtered, malformed)
    catalyst_notes = _catalyst_theme_notes(filtered, malformed)

    movers = sorted(
        filtered,
        key=lambda r: abs(_safe_float(r.get("change_pct"), field="change_pct", malformed=malformed, default=0.0)),
        reverse=True,
    )[:6]
    mover_lines = []
    for r in movers:
        ticker = _safe_text(r.get("ticker"), field="ticker", malformed=malformed, default="")
        if not ticker:
            continue
        change = r.get("change_pct")
        change_txt = change if change is not None else "—"
        grade = _safe_text(r.get("setup_label"), field="setup_label", malformed=malformed, default="")
        mover_lines.append(f"{ticker}: {change_txt}% {grade}")

    return {
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers_requested": list(tickers) if tickers else "all",
        "vix": market_ctx.get("vix"),
        "regime_bias": market_ctx.get("regime_bias"),
        "market_tone": market_ctx.get("summary"),
        "spy_read": market_ctx.get("SPY"),
        "qqq_read": market_ctx.get("QQQ"),
        "strongest_themes": themes.get("strongest"),
        "weakest_themes": themes.get("weakest"),
        "watchlist_movers": mover_lines,
        "technical_regime": market_ctx.get("regime_bias"),
        "catalyst_theme_notes": catalyst_notes,
        "source_confidence_notes": source_conf[:8],
        "missing_data_warnings": missing_warnings,
        "malformed_data_warnings": malformed,
        "this_week_watch_conditions": (
            "Confirm risk gates, backtest evidence, and source confidence before promoting any candidate."
        ),
        "research_only": True,
        "records_used": len(filtered),
    }


def format_market_summary_markdown(payload: Dict[str, Any]) -> str:
    lines = [
        "# Market Summary",
        "",
        "Research only — not financial advice.",
        "",
        f"Generated: {payload.get('generated_at')}",
        "",
        "## Regime",
        f"- VIX: {payload.get('vix', '—')}",
        f"- Regime bias: {payload.get('regime_bias', '—')}",
        f"- Market tone: {payload.get('market_tone', '—')}",
        "",
        "## Index Context",
        f"- SPY: {payload.get('spy_read') or 'missing — manual review required'}",
        f"- QQQ: {payload.get('qqq_read') or 'missing — manual review required'}",
        "",
        "## Themes",
        "**Strongest:**",
    ]
    for t in payload.get("strongest_themes") or []:
        lines.append(f"- {t}")
    lines.extend(["", "**Weakest:**"])
    for t in payload.get("weakest_themes") or []:
        lines.append(f"- {t}")
    lines.extend(["", "## Watchlist Movers"])
    for m in payload.get("watchlist_movers") or []:
        lines.append(f"- {m}")
    if payload.get("catalyst_theme_notes"):
        lines.extend(["", "## Catalyst / Theme Notes"])
        for note in payload["catalyst_theme_notes"]:
            lines.append(f"- {note}")
    if payload.get("source_confidence_notes"):
        lines.extend(["", "## Source Confidence"])
        for note in payload["source_confidence_notes"]:
            lines.append(f"- {note}")
    if payload.get("missing_data_warnings"):
        lines.extend(["", "## Missing Data Warnings"])
        for w in payload["missing_data_warnings"]:
            lines.append(f"- {w}")
    if payload.get("malformed_data_warnings"):
        lines.extend(["", "## Malformed Data Warnings"])
        for w in payload["malformed_data_warnings"]:
            lines.append(
                f"- **{w.get('malformed_field')}** ({w.get('actual_type')} vs {w.get('expected_type')}): "
                f"{w.get('warning')}"
            )
    lines.extend([
        "",
        "## This Week — Watch Conditions",
        payload.get("this_week_watch_conditions", ""),
    ])
    return "\n".join(lines)


def write_market_summary(
    *,
    tickers: Optional[Sequence[str]] = None,
    output_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    out_dir = output_dir or (_repo_root() / "reports")
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = _timestamp()

    json_path_src = find_latest_research_board_json()
    records = load_records_from_full_json(json_path_src) if json_path_src else []
    payload = build_market_summary(records, tickers=tickers)
    payload["source_path"] = str(json_path_src) if json_path_src else None

    json_path = out_dir / f"{EXPORT_PREFIX}_{ts}.json"
    md_path = out_dir / f"{EXPORT_PREFIX}_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(format_market_summary_markdown(payload), encoding="utf-8")
    payload["json_path"] = str(json_path)
    payload["md_path"] = str(md_path)
    return payload
