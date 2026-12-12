"""Multi-ticker research dashboard — unified state, analyst evaluations, Murphy manifesto."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.research.pipeline_config import load_pipeline_config
from src.research.ticker_data import company_dir, load_stock_profile, resolve_instrument_type
from src.ui.thesisiq_theme import (
    breadcrumbs_html,
    cmd_chip,
    esc,
    page_shell,
)

ROOT = Path(__file__).resolve().parents[2]

MANIFESTO_TAKEAWAYS = [
    {
        "title": "The Myth of Randomness",
        "body": (
            "Markets exhibit recurring structure — trends, ranges, and reversals — "
            "that disciplined chart reading can map for research context, not prediction certainty."
        ),
    },
    {
        "title": "Market Discounts Everything",
        "body": (
            "Price action aggregates known fundamentals, macro shifts, and sentiment. "
            "The chart reflects what participants have already acted upon."
        ),
    },
    {
        "title": "Three-Tier Trend Hierarchy",
        "body": (
            "Murphy's framework: major (200 SMA), intermediate (50 SMA), and minor (20 SMA) trends "
            "often diverge — primary direction can persist while shorter tiers correct."
        ),
    },
    {
        "title": "Volume Confirmation",
        "body": (
            "Trend moves gain credibility when volume expands in the direction of travel. "
            "Price advances on dry volume invite caution — potential divergence or exhaustion."
        ),
    },
    {
        "title": "Reversal Patterns / Traps",
        "body": (
            "Breakouts above resistance or below support without volume or with extreme RSI "
            "can signal bull or bear traps — false moves that reverse quickly."
        ),
    },
]


def _normalize_ticker(ticker: str) -> str:
    sym = str(ticker or "").strip().upper()
    if sym.startswith("$"):
        sym = sym[1:]
    return sym


def _ticker_dir(ticker: str) -> Path:
    return company_dir(_normalize_ticker(ticker))


def _artifact_paths(ticker: str) -> Tuple[Path, Path]:
    d = _ticker_dir(ticker)
    return d / "unified_state.json", d / "analyst_evaluations.json"


def load_ticker_artifacts(ticker: str) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
    unified_path, eval_path = _artifact_paths(ticker)
    unified: Optional[Dict[str, Any]] = None
    evaluations: Optional[Dict[str, Any]] = None

    if unified_path.is_file():
        try:
            unified = json.loads(unified_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            unified = None

    if eval_path.is_file():
        try:
            evaluations = json.loads(eval_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            evaluations = None

    return unified, evaluations


def _research_cmd(ticker: str) -> str:
    sym = _normalize_ticker(ticker)
    if sym == "QQQ":
        return "python main.py research-qqq"
    return f"python main.py research-ticker --ticker {sym}"


def _display_meta(ticker: str, *, is_etf: bool, stock_profile: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    sym = _normalize_ticker(ticker)
    config = load_pipeline_config(sym)
    display_names = config.get("display_names") or {}
    issuer_meta = config.get("issuer_meta") or {}
    meta = issuer_meta.get(sym) or {}
    profile = stock_profile or {}

    if is_etf:
        subtitle = display_names.get(sym) or f"{sym} · rules-only analyst network"
    else:
        company = str(profile.get("company_name") or "").strip()
        subtitle = company or display_names.get(sym) or f"{sym} · rules-only analyst network"

    return {
        "subtitle": subtitle,
        "issuer": meta.get("issuer") or "—",
        "expense_ratio": meta.get("expense_ratio") or "—",
        "aum": meta.get("aum") or "—",
        "company_name": str(profile.get("company_name") or sym),
        "sector": str(profile.get("sector") or "—"),
        "industry": str(profile.get("industry") or "—"),
        "market_cap": profile.get("market_cap"),
    }


def build_ticker_page_payload(ticker: str) -> Dict[str, Any]:
    sym = _normalize_ticker(ticker)
    unified, evaluations = load_ticker_artifacts(sym)
    return {
        "ticker": sym,
        "data_loaded": bool(unified and evaluations),
        "unified_state": unified or {},
        "analyst_evaluations": evaluations or {},
        "load_command": _research_cmd(sym),
        "trigger_api": f"/api/research/trigger-{sym.lower()}",
    }


def build_qqq_page_payload() -> Dict[str, Any]:
    return build_ticker_page_payload("QQQ")


def render_ticker_static_page(ticker: str, *, active_tab: str = "overview") -> str:
    sym = _normalize_ticker(ticker)
    unified, evaluations = load_ticker_artifacts(sym)
    if not unified or not evaluations:
        return render_ticker_empty_page(sym)
    return render_ticker_research_page(sym, unified, evaluations, active_tab=active_tab)


def render_qqq_static_page() -> str:
    return render_ticker_static_page("QQQ")


def _fmt_price(val: Any) -> str:
    try:
        if val is None:
            return "—"
        return f"${float(val):,.2f}"
    except (TypeError, ValueError):
        return esc(val)


def _fmt_pct(val: Any) -> str:
    try:
        if val is None:
            return "—"
        return f"{float(val):.2f}%"
    except (TypeError, ValueError):
        return esc(val)


def _fmt_num(val: Any, *, digits: int = 2) -> str:
    try:
        if val is None:
            return "—"
        return f"{float(val):.{digits}f}"
    except (TypeError, ValueError):
        return esc(val)


def _fmt_market_cap(val: Any) -> str:
    try:
        if val is None:
            return "—"
        v = float(val)
        if v >= 1_000_000_000_000:
            return f"${v / 1_000_000_000_000:.2f}T"
        if v >= 1_000_000_000:
            return f"${v / 1_000_000_000:.2f}B"
        if v >= 1_000_000:
            return f"${v / 1_000_000:.2f}M"
        return f"${v:,.0f}"
    except (TypeError, ValueError):
        return esc(val) if val not in (None, "") else "—"


def _thesis_bias_badge(bias: str) -> str:
    b = (bias or "—").upper().replace("_", " ")
    cls = {
        "BULLISH": "qqq-bias-bullish",
        "BEARISH": "qqq-bias-bearish",
        "NEUTRAL": "qqq-bias-neutral",
        "RISK ON": "qqq-bias-bullish",
        "RISK OFF": "qqq-bias-bearish",
    }.get(b, "qqq-bias-neutral")
    return f'<span class="qqq-bias-badge {cls}">{esc(b)}</span>'


def _trend_badge(trend: str) -> str:
    t = (trend or "—").upper()
    cls = {
        "BULLISH": "qqq-trend-bullish",
        "BEARISH": "qqq-trend-bearish",
        "CONSOLIDATING": "qqq-trend-neutral",
    }.get(t, "qqq-trend-neutral")
    return f'<span class="qqq-trend-badge {cls}">{esc(trend or "—")}</span>'


def _profile_badge(level: str) -> str:
    p = (level or "—").upper()
    cls = {
        "AGGRESSIVE": "qqq-profile-aggressive",
        "CONSERVATIVE": "qqq-profile-conservative",
        "HIGH": "qqq-profile-aggressive",
        "ELEVATED": "qqq-profile-aggressive",
        "MODERATE": "qqq-profile-conservative",
        "LOW": "qqq-profile-conservative",
        "CONFIRMED": "qqq-profile-conservative",
        "DIVERGENCE/WARNING": "qqq-profile-aggressive",
    }.get(p, "qqq-profile-neutral")
    return f'<span class="qqq-profile-badge {cls}">{esc(level or "—")}</span>'


def _closest_below(levels: List[Any], close: float) -> Optional[float]:
    below = [float(l) for l in levels if l is not None and float(l) < close]
    return max(below) if below else None


def _closest_above(levels: List[Any], close: float) -> Optional[float]:
    above = [float(l) for l in levels if l is not None and float(l) > close]
    return min(above) if above else None


def _rsi_gauge(rsi_val: Any, rsi_status: str) -> str:
    try:
        pct = min(100.0, max(0.0, float(rsi_val)))
        rsi_txt = f"{pct:.1f}"
    except (TypeError, ValueError):
        pct = 50.0
        rsi_txt = "—"

    zone = (rsi_status or "").upper()
    if zone == "OVERSOLD" or pct < 30:
        zone_cls = "qqq-rsi-oversold"
        zone_label = "Oversold"
    elif zone == "OVERBOUGHT" or pct > 70:
        zone_cls = "qqq-rsi-overbought"
        zone_label = "Overbought"
    else:
        zone_cls = "qqq-rsi-neutral"
        zone_label = rsi_status.replace("_", " ").title() if rsi_status else "Neutral"

    return f"""<div class="qqq-rsi-block">
      <div class="qqq-rsi-head">
        <span class="qqq-rsi-label">RSI (14)</span>
        <span class="qqq-rsi-value">{esc(rsi_txt)}</span>
        <span class="qqq-rsi-zone {zone_cls}">{esc(zone_label)}</span>
      </div>
      <div class="qqq-rsi-track" aria-hidden="true">
        <div class="qqq-rsi-fill {zone_cls}" style="width:{pct:.1f}%"></div>
        <span class="qqq-rsi-mark qqq-rsi-mark-30"></span>
        <span class="qqq-rsi-mark qqq-rsi-mark-70"></span>
      </div>
    </div>"""


def _sr_table(supports: List[Any], resistances: List[Any], close: Optional[float]) -> str:
    """Legacy S/R table — delegates to HTF table when timeframe blocks are absent."""
    return _sr_table_htf(
        [
            *[{"level": s, "type": "Support", "timeframe": "daily"} for s in supports],
            *[{"level": r, "type": "Resistance", "timeframe": "daily"} for r in resistances],
        ],
        close,
    )


def _sr_trust_badge(timeframe: str) -> str:
    tf = (timeframe or "daily").lower()
    if tf == "weekly":
        return (
            '<span class="sr-trust-badge sr-trust-weekly">'
            "W — Weekly level</span>"
        )
    if tf in ("hourly", "sub_daily", "intraday"):
        return (
            '<span class="sr-trust-badge sr-trust-hourly">'
            "H — Intraday level</span>"
        )
    return (
        '<span class="sr-trust-badge sr-trust-daily">'
        "D — Daily level</span>"
    )


def _sr_table_htf(levels: List[Dict[str, Any]], close: Optional[float]) -> str:
    if not levels:
        return '<p class="muted">No support/resistance levels in lookback window.</p>'

    highlight_support: Optional[float] = None
    highlight_resistance: Optional[float] = None
    if close is not None:
        try:
            c = float(close)
            supports = [float(l["level"]) for l in levels if l.get("type") == "Support" and l.get("level") is not None]
            resistances = [float(l["level"]) for l in levels if l.get("type") == "Resistance" and l.get("level") is not None]
            highlight_support = _closest_below(supports, c)
            highlight_resistance = _closest_above(resistances, c)
        except (TypeError, ValueError):
            pass

    rows: List[str] = []
    sorted_levels = sorted(
        levels,
        key=lambda x: float(x.get("level") or 0),
        reverse=True,
    )
    for item in sorted_levels:
        level = item.get("level")
        if level is None:
            continue
        lvl = float(level)
        kind = str(item.get("type") or "Level")
        tf = str(item.get("timeframe") or "daily")
        cls = ""
        note = ""
        if kind == "Support" and highlight_support is not None and lvl == highlight_support:
            cls = "qqq-level-highlight"
            note = " · nearest support"
        elif kind == "Resistance" and highlight_resistance is not None and lvl == highlight_resistance:
            cls = "qqq-level-highlight"
            note = " · nearest resistance"
        rows.append(
            f"<tr class='{cls}'><td class='num'>{_fmt_price(lvl)}</td>"
            f"<td>{esc(kind)}</td>"
            f"<td>{_sr_trust_badge(tf)}</td>"
            f"<td class='qqq-level-note'>{note}</td></tr>"
        )

    return (
        '<table class="qqq-table qqq-sr-table"><thead><tr>'
        "<th>Level</th><th>Type</th><th>Timeframe</th><th></th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _collect_htf_sr_levels(sr: Dict[str, Any]) -> List[Dict[str, Any]]:
    levels: List[Dict[str, Any]] = []
    weekly = sr.get("weekly") or {}
    daily = sr.get("daily") or {}
    for lvl in weekly.get("supports") or []:
        levels.append({"level": lvl, "type": "Support", "timeframe": "weekly"})
    for lvl in weekly.get("resistances") or []:
        levels.append({"level": lvl, "type": "Resistance", "timeframe": "weekly"})
    for lvl in daily.get("supports") or sr.get("supports") or []:
        levels.append({"level": lvl, "type": "Support", "timeframe": "daily"})
    for lvl in daily.get("resistances") or sr.get("resistances") or []:
        levels.append({"level": lvl, "type": "Resistance", "timeframe": "daily"})
    return levels


def _volume_delta_bar(volume_delta: Dict[str, Any]) -> str:
    buyer = volume_delta.get("buyer_ratio_pct")
    seller = volume_delta.get("seller_ratio_pct")
    if buyer is None or seller is None:
        return '<p class="muted">Candle close-location proxy unavailable for latest bar.</p>'
    try:
        buyer_f = min(100.0, max(0.0, float(buyer)))
        seller_f = min(100.0, max(0.0, float(seller)))
    except (TypeError, ValueError):
        return '<p class="muted">Candle close-location proxy unavailable for latest bar.</p>'
    bar_date = volume_delta.get("bar_date") or "—"
    return f"""<div class="vol-delta-block">
      <div class="vol-delta-head">
        <span class="qqq-meta-label">Candle close-location proxy</span>
        <span class="muted vol-delta-date">Bar: {esc(bar_date)}</span>
      </div>
      <div class="vol-delta-bar" role="img" aria-label="Close {buyer_f:.1f}% from low and {seller_f:.1f}% from high">
        <div class="vol-delta-buyers" style="width:{buyer_f:.1f}%">
          <span>From low {buyer_f:.1f}%</span>
        </div>
        <div class="vol-delta-sellers" style="width:{seller_f:.1f}%">
          <span>From high {seller_f:.1f}%</span>
        </div>
      </div>
      <p class="muted">Position of the close within the candle range; not measured buying/selling volume or order flow.</p>
    </div>"""


def _load_earnings_runup_panel(ticker: str) -> Dict[str, Any]:
    try:
        from src.research.earnings_runup_study import load_latest_earnings_runup_study

        study = load_latest_earnings_runup_study(ticker)
        if not study:
            return {
                "available": False,
                "suggested_command": f"python main.py earnings-runup-study --ticker {ticker}",
            }
        return {
            "available": True,
            "summary": study.get("summary") or {},
            "hypothesis_evaluation": study.get("hypothesis_evaluation") or {},
            "benchmark": study.get("benchmark") or "QQQ",
        }
    except Exception:
        return {
            "available": False,
            "suggested_command": f"python main.py earnings-runup-study --ticker {ticker}",
        }


def _earnings_driver_paragraph(ticker: str, panel: Dict[str, Any]) -> str:
    sym = _normalize_ticker(ticker)
    if not panel.get("available"):
        return (
            f"No historical earnings run-up study on file for {sym}. "
            f"Run the earnings-runup-study command to populate strategic driver context."
        )
    summary = panel.get("summary") or {}
    hyp = panel.get("hypothesis_evaluation") or {}
    bench = panel.get("benchmark") or "QQQ"
    avg_pre = summary.get("avg_30d_pre_return")
    post_pattern = summary.get("post_earnings_pattern") or "unknown post-earnings behavior"
    conclusion = hyp.get("conclusion") or "inconclusive"
    detail = hyp.get("detail") or ""
    avg_txt = f"{float(avg_pre):.2f}%" if avg_pre is not None else "n/a"
    return (
        f"For {sym}, the earnings run-up playbook reads as {conclusion.lower()}: "
        f"historical windows show an average {avg_txt} pre-earnings move with "
        f"{post_pattern}. Versus {bench}, the strategic driver is "
        f"{detail or 'awaiting a larger event sample for conviction.'} "
        f"This is research context for catalyst timing — not a trade instruction."
    )


def _earnings_run_playbook_html(ticker: str) -> str:
    sym = _normalize_ticker(ticker)
    panel = _load_earnings_runup_panel(sym)
    if not panel.get("available"):
        cmd = panel.get("suggested_command") or f"python main.py earnings-runup-study --ticker {sym}"
        return f"""<div class="earnings-playbook-section">
      <h4 class="qqq-subhead">Earnings Run Playbook</h4>
      <p class="muted">No earnings run-up study on file. Run: <code>{esc(cmd)}</code></p>
    </div>"""

    summary = panel.get("summary") or {}
    avg_pre = summary.get("avg_30d_pre_return")
    post1 = summary.get("avg_1d_post_return")
    post5 = summary.get("avg_5d_post_return")
    vol_post = post5 if post5 is not None else post1
    vol_label = "5d post-earnings" if post5 is not None else "1d post-earnings"
    driver = _earnings_driver_paragraph(sym, panel)

    return f"""<div class="earnings-playbook-section">
      <h4 class="qqq-subhead">Earnings Run Playbook</h4>
      <div class="earnings-playbook-summary">
        <div class="earnings-playbook-card">
          <span class="qqq-meta-label">Avg earnings run-up</span>
          <span class="earnings-playbook-value">{_fmt_pct(avg_pre) if avg_pre is not None else "—"}</span>
          <span class="muted">30d pre-earnings</span>
        </div>
        <div class="earnings-playbook-card">
          <span class="qqq-meta-label">Average post-earnings return</span>
          <span class="earnings-playbook-value">{_fmt_pct(vol_post) if vol_post is not None else "—"}</span>
          <span class="muted">{esc(vol_label)} avg move</span>
        </div>
      </div>
      <details class="earnings-playbook-details">
        <summary>Click to Expand: Strategic Earnings Driver ('The Why')</summary>
        <p class="earnings-playbook-why">{esc(driver)}</p>
      </details>
    </div>"""


def _holdings_table(holdings: List[Dict[str, Any]]) -> str:
    if not holdings:
        return '<p class="muted">Holdings data unavailable.</p>'
    rows = []
    for row in holdings[:10]:
        sym = esc(row.get("symbol"))
        wt = _fmt_pct(row.get("weight_pct"))
        rows.append(f"<tr><td>{sym}</td><td class='num'>{wt}</td></tr>")
    return (
        '<table class="qqq-table"><thead><tr><th>Symbol</th><th>Weight</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _meta_value_present(val: Any) -> bool:
    if val is None:
        return False
    s = str(val).strip()
    return bool(s) and s != "—"


def _label_pair(label: str, value: Any, *, fmt: str | None = None) -> str:
    if not _meta_value_present(value):
        return ""
    if fmt == "market_cap":
        display = _fmt_market_cap(value)
    elif fmt == "price":
        display = _fmt_price(value)
    else:
        display = esc(str(value))
    return (
        f'<div class="qqq-label-pair">'
        f'<span class="qqq-meta-label">{esc(label)}</span>'
        f"<span>{display}</span></div>"
    )


def _header_meta_item(label: str, value: Any, *, fmt: str | None = None) -> str:
    if fmt == "price" or label == "Last close":
        display = _fmt_price(value)
    elif not _meta_value_present(value):
        return ""
    elif fmt == "market_cap":
        display = _fmt_market_cap(value)
    else:
        display = esc(str(value))
    return (
        f'<div class="qqq-meta-item">'
        f'<span class="qqq-meta-label">{esc(label)}</span>'
        f"<span>{display}</span></div>"
    )


def _header_meta_grid(items: List[Tuple[str, Any, str | None]]) -> str:
    cells = "".join(_header_meta_item(label, val, fmt=fmt) for label, val, fmt in items)
    if not cells:
        return ""
    return f'<div class="qqq-meta-grid">{cells}</div>'


def _stock_profile_panel(meta: Dict[str, str]) -> str:
    rows = "".join(
        [
            _label_pair("Company", meta.get("company_name")),
            _label_pair("Market cap", meta.get("market_cap"), fmt="market_cap"),
            _label_pair("Sector", meta.get("sector")),
            _label_pair("Industry", meta.get("industry")),
        ]
    )
    if not rows:
        return ""
    return f"""<div class="card qqq-panel">
      <h3 class="qqq-panel-title">Stock profile &amp; fundamentals</h3>
      <div class="qqq-macro-labels">{rows}</div>
    </div>"""


def _events_table(events: List[Dict[str, Any]]) -> str:
    if not events:
        return '<p class="muted">No upcoming events on file.</p>'
    rows = []
    for evt in events:
        rows.append(f"<tr><td>{esc(evt.get('date'))}</td><td>{esc(evt.get('event'))}</td></tr>")
    return (
        '<table class="qqq-table"><thead><tr><th>Date</th><th>Event</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def _get_nested(data: Dict[str, Any], path: str) -> Any:
    cur: Any = data
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _field_value_present(val: Any) -> bool:
    if val is None:
        return False
    if isinstance(val, (list, dict, str)) and not val:
        return False
    return True


# Maps analyst missing-field tokens to the artifact root + dot-path used to verify presence.
# unified_state.json holds market_data / support_resistance; analyst_evaluations.json holds risk targets.
MISSING_FIELD_LOOKUP: Dict[str, Tuple[str, str]] = {
    "market_data.last_close": ("unified", "market_data.last_close"),
    "market_data.rsi_14": ("unified", "market_data.rsi_14"),
    "market_data.volume": ("unified", "market_data.volume"),
    "market_data.avg_volume_20d": ("unified", "market_data.avg_volume_20d"),
    "trend.classification": ("unified", "trend.classification"),
    "support_resistance.supports": ("unified", "support_resistance.supports"),
    "support_resistance.resistances": ("unified", "support_resistance.resistances"),
    "macro.vix": ("unified", "macro.vix"),
    "macro.tnx": ("unified", "macro.tnx"),
    "holdings.top_holdings": ("unified", "holdings.top_holdings"),
    "downside_target": ("evaluations", "risk.downside_target"),
    "upside_target": ("evaluations", "risk.upside_target"),
    "reward_to_risk_ratio": ("evaluations", "risk.reward_to_risk_ratio"),
    "risk.downside_target": ("evaluations", "risk.downside_target"),
    "risk.upside_target": ("evaluations", "risk.upside_target"),
    "thesis.reward_to_risk_ratio": ("evaluations", "risk.reward_to_risk_ratio"),
    "thesis.trend_signal": ("evaluations", "technical.trend_signal"),
}


def _canonical_missing_label(section: str, field: str) -> str:
    token = str(field or "").strip()
    if not token:
        return section
    if token in MISSING_FIELD_LOOKUP:
        if token in ("downside_target", "upside_target", "reward_to_risk_ratio"):
            return f"risk.{token}"
        return token
    if token.startswith(f"{section}."):
        return token
    return f"{section}.{token}"


def _resolve_missing_lookup(section: str, field: str) -> Optional[Tuple[str, str]]:
    token = str(field or "").strip()
    if not token:
        return None
    if token in MISSING_FIELD_LOOKUP:
        return MISSING_FIELD_LOOKUP[token]
    combined = f"{section}.{token}"
    return MISSING_FIELD_LOOKUP.get(combined)


def _collect_missing_fields(
    unified_state: Dict[str, Any],
    analyst_evaluations: Dict[str, Any],
    *,
    is_etf: bool = True,
) -> List[str]:
    roots = {"unified": unified_state, "evaluations": analyst_evaluations}
    missing: List[str] = []
    etf_only_prefixes = ("holdings.", "holdings")
    sections = ("technical", "macro", "holdings", "catalyst", "risk", "final_thesis")
    for section in sections:
        if not is_etf and section == "holdings":
            continue
        block = analyst_evaluations.get(section) or {}
        for field in block.get("missing_fields") or []:
            lookup = _resolve_missing_lookup(section, str(field))
            if lookup:
                root_key, path = lookup
                if _field_value_present(_get_nested(roots[root_key], path)):
                    continue
            label = _canonical_missing_label(section, str(field))
            if not is_etf and (label.startswith("holdings.") or label in etf_only_prefixes):
                continue
            if label not in missing:
                missing.append(label)
    for field in unified_state.get("missing_data") or []:
        label = str(field)
        if not is_etf and (label.startswith("holdings.") or label in etf_only_prefixes):
            continue
        if label not in missing:
            missing.append(label)
    return missing


def _missing_fields_html(missing: List[str]) -> str:
    if not missing:
        return ""
    items = "".join(f"<li>{esc(m)}</li>" for m in missing)
    return f"""<div class="qqq-missing-warn">
      <strong>Missing fields</strong>
      <ul class="qqq-missing-list">{items}</ul>
    </div>"""


def _tab_nav(ticker: str, active: str) -> str:
    sym = _normalize_ticker(ticker)
    base = f"/research/ticker/{sym}"
    tabs = [
        ("overview", "Overview"),
        ("manifesto", "The Chartist's Manifesto"),
    ]
    links = []
    for key, label in tabs:
        cls = "manifesto-tab-active" if key == active else ""
        href = base if key == "overview" else f"{base}?tab=manifesto"
        links.append(f'<a class="manifesto-tab {cls}" href="{href}">{esc(label)}</a>')
    return f'<nav class="manifesto-tabs" aria-label="Research sections">{"".join(links)}</nav>'


def _manifesto_panel() -> str:
    cards = []
    for i, item in enumerate(MANIFESTO_TAKEAWAYS, start=1):
        cards.append(
            f"""<article class="manifesto-card">
              <div class="manifesto-card-num">{i}</div>
              <h3 class="manifesto-card-title">{esc(item["title"])}</h3>
              <p class="manifesto-card-body">{esc(item["body"])}</p>
            </article>"""
        )
    return f"""<section class="manifesto-section card">
      <h2 class="section-title">The Chartist's Manifesto</h2>
      <p class="manifesto-lead muted">
        Murphy-aligned research principles — context for desk panels, not trade instructions.
      </p>
      <div class="manifesto-grid">{"".join(cards)}</div>
    </section>"""


def _murphy_badge(summary: str) -> str:
    if not summary:
        return '<span class="manifesto-murphy-badge manifesto-murphy-neutral">Murphy hierarchy unavailable</span>'
    return f'<span class="manifesto-murphy-badge">{esc(summary)}</span>'


def _volume_card(vol_conf: dict) -> str:
    status = str(vol_conf.get("status") or "Neutral")
    rvol = vol_conf.get("rvol")
    detail = vol_conf.get("detail") or ""
    status_cls = "manifesto-vol-confirmed" if status == "Confirmed" else (
        "manifesto-vol-warning" if "Divergence" in status else "manifesto-vol-neutral"
    )
    return f"""<div class="manifesto-volume-card {status_cls}">
      <div class="manifesto-volume-head">
        <span class="qqq-meta-label">Volume confirmation</span>
        {_profile_badge(status)}
      </div>
      <div class="manifesto-volume-rvol">RVOL: {esc(rvol if rvol is not None else "—")}</div>
      <p class="manifesto-volume-detail muted">{esc(detail)}</p>
    </div>"""


def _trap_alert_html(trap: dict) -> str:
    if not trap.get("flagged"):
        return ""
    flags = []
    if trap.get("bull_trap"):
        flags.append("Bull trap")
    if trap.get("bear_trap"):
        flags.append("Bear trap")
    label = " · ".join(flags) if flags else "Trap alert"
    return f"""<div class="manifesto-trap-alert" role="alert">
      <strong>⚠ Trap alert</strong>
      <span>{esc(label)}</span>
      <p class="muted">{esc(trap.get("detail") or "")}</p>
    </div>"""


def _header_html(
    *,
    ticker: str,
    last_close: Any,
    overall_bias: str,
    tracking_score: Any,
    generated: str,
    aum: str,
    meta: Dict[str, str],
    is_etf: bool,
) -> str:
    score_txt = f"{tracking_score}/10" if tracking_score is not None else "—"
    sym = _normalize_ticker(ticker)

    if is_etf:
        meta_grid = _header_meta_grid(
            [
                ("Issuer", meta.get("issuer"), None),
                ("Expense ratio", meta.get("expense_ratio"), None),
                ("AUM", aum, None),
                ("Last close", last_close, "price"),
            ]
        )
    else:
        meta_grid = _header_meta_grid(
            [
                ("Company", meta.get("company_name"), None),
                ("Market cap", meta.get("market_cap"), "market_cap"),
                ("Sector", meta.get("sector"), None),
                ("Industry", meta.get("industry"), None),
                ("Last close", last_close, "price"),
            ]
        )

    return f"""<header class="qqq-header card">
    <div class="qqq-header-main">
      <div class="qqq-header-identity">
        <h1 class="qqq-ticker">{esc(sym)}</h1>
        <p class="qqq-subtitle">{esc(meta.get("subtitle", ""))}</p>
        {meta_grid}
        <p class="muted qqq-run-meta">Last run: {esc(str(generated)[:19])}</p>
      </div>
      <div class="qqq-header-hero">
        <div class="qqq-score-card">
          <div class="qqq-score-label">Overall rating</div>
          <div class="qqq-score-value">{esc(score_txt)}</div>
          <div class="qqq-score-sub">Tracking score</div>
        </div>
        <div class="qqq-bias-wrap">
          <div class="qqq-bias-label">Final thesis bias</div>
          {_thesis_bias_badge(overall_bias)}
        </div>
      </div>
    </div>
  </header>"""


def render_ticker_empty_page(ticker: str) -> str:
    sym = _normalize_ticker(ticker)
    trigger_url = f"/api/research/trigger-{sym.lower()}"
    body = f"""
  {breadcrumbs_html([("Markets", "/research"), (sym, "")])}
  <section class="hero-compact">
    <h1 class="screener-title">{esc(sym)} Research</h1>
    <p class="screener-subtitle">Research data for {esc(sym)} is not yet initialized.</p>
  </section>
  <div class="empty-state">
    <div class="empty-icon" aria-hidden="true">◇</div>
    <p class="empty-title">No research on file for {esc(sym)}</p>
    <p class="empty-text">Initialize the pipeline to fetch market data, macro context, and desk evaluations.</p>
    <div class="empty-actions">
      <button type="button" class="btn-primary manifesto-init-btn" data-trigger-url="{esc(trigger_url)}">
        Initialize {esc(sym)} Research Pipeline
      </button>
      {cmd_chip(_research_cmd(sym))}
    </div>
    <p class="muted manifesto-init-status" id="manifesto-init-status" hidden></p>
  </div>
  <script>
  (function() {{
    var btn = document.querySelector('.manifesto-init-btn');
    if (!btn) return;
    btn.addEventListener('click', function() {{
      var url = btn.getAttribute('data-trigger-url');
      var status = document.getElementById('manifesto-init-status');
      btn.disabled = true;
      if (status) {{ status.hidden = false; status.textContent = 'Running pipeline…'; }}
      fetch(url, {{ method: 'POST' }})
        .then(function(r) {{ return r.json().then(function(j) {{ return {{ ok: r.ok, body: j }}; }}); }})
        .then(function(res) {{
          if (status) status.textContent = res.ok ? 'Pipeline complete — reloading…' : (res.body.message || 'Pipeline failed');
          if (res.ok) setTimeout(function() {{ location.reload(); }}, 1200);
          else btn.disabled = false;
        }})
        .catch(function() {{
          if (status) status.textContent = 'Request failed — try CLI command instead.';
          btn.disabled = false;
        }});
    }});
  }})();
  </script>
"""
    return page_shell(f"{sym} Research — ARCA", body, nav_active="research")


def render_qqq_empty_page() -> str:
    return render_ticker_empty_page("QQQ")


def render_ticker_research_page(
    ticker: str,
    unified_state: Dict[str, Any],
    analyst_evaluations: Dict[str, Any],
    *,
    active_tab: str = "overview",
) -> str:
    sym = _normalize_ticker(ticker)
    is_etf = resolve_instrument_type(sym, unified_state) == "ETF"
    stock_profile = load_stock_profile(sym) if not is_etf else {}
    meta = _display_meta(sym, is_etf=is_etf, stock_profile=stock_profile)
    market = unified_state.get("market_data") or {}
    macro_raw = unified_state.get("macro") or {}
    holdings_block = unified_state.get("holdings") or {}
    sr = unified_state.get("support_resistance") or {}
    volume_delta = unified_state.get("volume_delta") or {}
    htf_levels = _collect_htf_sr_levels(sr)

    technical = analyst_evaluations.get("technical") or {}
    macro = analyst_evaluations.get("macro") or {}
    holdings = analyst_evaluations.get("holdings") or {}
    catalyst = analyst_evaluations.get("catalyst") or {}
    risk = analyst_evaluations.get("risk") or {}
    thesis = analyst_evaluations.get("final_thesis") or {}

    murphy = technical.get("murphy_trend_hierarchy") or {}
    vol_conf = technical.get("volume_confirmation") or {}
    trap = technical.get("trap_alert") or {}

    tracking_score = thesis.get("tracking_score")
    overall_bias = thesis.get("overall_bias") or "—"
    narrative = thesis.get("narrative") or "No synthesis narrative available."
    generated = analyst_evaluations.get("generated_at") or unified_state.get("generated_at") or "—"
    last_close = market.get("last_close")
    trend_class = (unified_state.get("trend") or {}).get("classification") or technical.get("trend_signal") or "—"

    aum = unified_state.get("aum") or holdings_block.get("aum") or meta.get("aum") or "—"
    missing = _collect_missing_fields(unified_state, analyst_evaluations, is_etf=is_etf)

    header = _header_html(
        ticker=sym,
        last_close=last_close,
        overall_bias=overall_bias,
        tracking_score=tracking_score,
        generated=str(generated),
        aum=str(aum),
        meta=meta,
        is_etf=is_etf,
    )

    technical_panel = f"""<div class="card qqq-panel">
      <h3 class="qqq-panel-title">Technicals</h3>
      {_murphy_badge(str(murphy.get("summary") or ""))}
      {_volume_card(vol_conf)}
      {_trap_alert_html(trap)}
      {_rsi_gauge(market.get("rsi_14"), str(technical.get("rsi_status") or ""))}
      <div class="qqq-tech-row">
        <div class="qqq-tech-stat">
          <span class="qqq-meta-label">Trend</span>
          {_trend_badge(str(trend_class))}
        </div>
        <div class="qqq-tech-stat">
          <span class="qqq-meta-label">Proximity</span>
          <span class="qqq-tech-value">{esc(technical.get("proximity_status"))}</span>
        </div>
        <div class="qqq-tech-stat">
          <span class="qqq-meta-label">SMA 50</span>
          <span class="qqq-tech-value">{_fmt_price(market.get("sma_50"))}</span>
        </div>
        <div class="qqq-tech-stat">
          <span class="qqq-meta-label">SMA 200</span>
          <span class="qqq-tech-value">{_fmt_price(market.get("sma_200"))}</span>
        </div>
      </div>
      <h4 class="qqq-subhead">Support &amp; resistance</h4>
      {_volume_delta_bar(volume_delta)}
      {_sr_table_htf(htf_levels, last_close)}
    </div>"""

    vix = macro_raw.get("vix")
    tnx = macro_raw.get("tnx")
    macro_panel = f"""<div class="card qqq-panel">
      <h3 class="qqq-panel-title">Macro</h3>
      <div class="qqq-macro-cards">
        <div class="qqq-macro-card">
          <div class="qqq-macro-card-label">VIX</div>
          <div class="qqq-macro-card-value">{esc(vix)}</div>
          <div class="qqq-macro-card-sub">{esc(macro.get("volatility_regime"))}</div>
        </div>
        <div class="qqq-macro-card">
          <div class="qqq-macro-card-label">TNX (10Y)</div>
          <div class="qqq-macro-card-value">{esc(tnx)}%</div>
          <div class="qqq-macro-card-sub">{esc(macro.get("yield_impact"))}</div>
        </div>
      </div>
      <div class="qqq-macro-labels">
        <div class="qqq-label-pair">
          <span class="qqq-meta-label">Volatility regime</span>
          <span>{esc(macro.get("volatility_regime"))}</span>
        </div>
        <div class="qqq-label-pair">
          <span class="qqq-meta-label">Yield impact</span>
          <span>{esc(macro.get("yield_impact"))}</span>
        </div>
        <div class="qqq-label-pair">
          <span class="qqq-meta-label">Macro bias</span>
          {_thesis_bias_badge(str(macro.get("macro_bias") or "—"))}
        </div>
      </div>
    </div>"""

    concentration = str(holdings.get("concentration_risk") or "")
    conc_warn = concentration.upper() == "HIGH"
    top_holdings = holdings_block.get("top_holdings") or []
    holdings_panel = ""
    if is_etf:
        holdings_panel = f"""<div class="card qqq-panel">
      <h3 class="qqq-panel-title">Holdings</h3>
      <div class="qqq-concentration-card{' qqq-concentration-warn' if conc_warn else ''}">
        <div class="qqq-concentration-head">
          <span class="qqq-meta-label">Mega-cap concentration</span>
          {_profile_badge(concentration) if concentration else ''}
        </div>
        <div class="qqq-concentration-value">{_fmt_pct(holdings.get("mega_cap_weight_sum"))}</div>
        <div class="qqq-concentration-sub">
          Primary sector: {esc(holdings.get("primary_sector"))}
          · Source: {esc(holdings_block.get("source"))}
        </div>
        {'<p class="qqq-concentration-alert">High mega-cap concentration — monitor single-name risk.</p>' if conc_warn else ''}
      </div>
      <h4 class="qqq-subhead">Top holdings</h4>
      {_holdings_table(top_holdings)}
    </div>"""

    stock_panel = _stock_profile_panel(meta) if not is_etf else ""

    rr = risk.get("reward_to_risk_ratio")
    rr_txt = _fmt_num(rr) if rr is not None else "—"
    risk_panel = f"""<div class="card qqq-panel qqq-risk-panel">
      <h3 class="qqq-panel-title">Risk plan</h3>
      {_trap_alert_html(trap) if trap.get("flagged") else ''}
      <div class="qqq-risk-metrics">
        <div class="qqq-risk-metric qqq-risk-downside">
          <span class="qqq-meta-label">Downside</span>
          <span class="qqq-risk-big">{_fmt_price(risk.get("downside_target"))}</span>
        </div>
        <div class="qqq-risk-metric qqq-risk-upside">
          <span class="qqq-meta-label">Upside</span>
          <span class="qqq-risk-big">{_fmt_price(risk.get("upside_target"))}</span>
        </div>
        <div class="qqq-risk-metric qqq-risk-rr">
          <span class="qqq-meta-label">R:R</span>
          <span class="qqq-risk-big">{esc(rr_txt)}</span>
        </div>
      </div>
      <div class="qqq-risk-profile">{_profile_badge(str(risk.get("risk_profile") or ""))}</div>
      <p class="muted qqq-disclaimer">Scenario levels for monitoring — not trade instructions.</p>
    </div>"""

    catalyst_panel = f"""<div class="card qqq-panel">
      <h3 class="qqq-panel-title">Catalysts</h3>
      <div class="qqq-risk-profile">{_profile_badge(str(catalyst.get("event_risk_level") or "UNKNOWN") if catalyst.get("source_status") == "verified" else "UNKNOWN")}</div>
      {'<p class="muted">Event calendar unverified. Previously cached event dates are withheld; missing events do not imply low risk.</p>' if catalyst.get("source_status") != "verified" else ''}
      {_earnings_run_playbook_html(sym)}
      {_events_table(catalyst.get("upcoming_events") or []) if catalyst.get("source_status") == "verified" else ''}
    </div>"""

    thesis_section = f"""<section class="qqq-thesis card">
      <h2 class="section-title">Final thesis narrative</h2>
      <p class="qqq-narrative">{esc(narrative)}</p>
      <div class="qqq-thesis-footer">
        {_thesis_bias_badge(str(overall_bias))}
        <span class="muted">Confidence: {esc(thesis.get("confidence_level"))}</span>
      </div>
      {_missing_fields_html(missing)}
      <div style="margin-top:12px">{cmd_chip(_research_cmd(sym))}</div>
    </section>"""

    manifesto = _manifesto_panel() if active_tab == "manifesto" else ""
    tab_nav = _tab_nav(sym, active_tab)

    desk_grid = ""
    if active_tab != "manifesto":
        profile_slot = holdings_panel if is_etf else stock_panel
        desk_grid = f"""
  <div class="section-label">Desk panels</div>
  <div class="grid-2 qqq-grid">
    {technical_panel}
    {macro_panel}
    {profile_slot}
    {risk_panel}
    {catalyst_panel}
  </div>"""

    body = f"""
  {breadcrumbs_html([("Markets", "/research"), (sym, "")])}
  {header}
  {tab_nav}
  {manifesto if active_tab == "manifesto" else thesis_section}
  {desk_grid}
"""

    return page_shell(f"{sym} Research — ARCA", body, nav_active="research")


def render_qqq_research_page(
    unified_state: Dict[str, Any],
    analyst_evaluations: Dict[str, Any],
) -> str:
    return render_ticker_research_page("QQQ", unified_state, analyst_evaluations)
