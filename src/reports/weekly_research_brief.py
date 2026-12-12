"""
WR1 — Weekly Market Research Brief generator (research-only, evidence-bound).
"""

from __future__ import annotations

import csv
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

DEFAULT_TICKERS: Tuple[str, ...] = (
    "AMD",
    "NVDA",
    "PLTR",
    "UNH",
    "COIN",
    "TSLA",
    "SPY",
    "QQQ",
    "MSFT",
    "AMZN",
    "META",
    "GOOGL",
    "ORCL",
    "AVGO",
)

CLASSIFICATION_BUCKETS: Tuple[str, ...] = (
    "High-Quality Candidate",
    "Strong Watchlist Candidate",
    "Needs More Confirmation",
    "Risk Problem",
    "Avoid / Poor Evidence",
    "Weak Evidence",
)

BANNED_RE = re.compile(
    r"\b(buy|sell|take trade|guaranteed|automatic signal|entry now|final decision)\b",
    re.I,
)


def _latest(path: Path, pattern: str) -> Optional[Path]:
    if not path.exists():
        return None
    files = sorted(path.rglob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[0] if files else None


def _load_json(path: Optional[Path]) -> Optional[Dict[str, Any]]:
    if not path or not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def parse_week_range(week: Optional[str] = None) -> Tuple[date, date]:
    if week:
        anchor = datetime.strptime(week[:10], "%Y-%m-%d").date()
    else:
        anchor = date.today()
    start = anchor - timedelta(days=anchor.weekday())
    end = start + timedelta(days=6)
    return start, end


def load_source_files() -> Dict[str, Optional[str]]:
    return {
        "research_board_json": str(_latest(REPORTS, "research_board_full_*.json") or ""),
        "research_board_csv": str(_latest(REPORTS, "research_board_export_*.csv") or ""),
        "research_session_md": str(_latest(REPORTS, "research_session_*.md") or ""),
        "research_session_json": str(_latest(REPORTS, "research_session_*.json") or ""),
        "validation_lab": str(_latest(REPORTS, "professional_validation_lab_report_*.json") or ""),
        "data_intelligence": str(_latest(REPORTS, "data_intelligence_report_*.json") or ""),
        "backtest": str(_latest(REPORTS, "research_board_backtest_*.json") or ""),
        "attribution": str(_latest(REPORTS, "strategy_attribution_*.json") or ""),
        "failure_analysis": str(_latest(REPORTS, "failure_analysis_*.json") or ""),
        "edge_discovery": str(_latest(REPORTS, "edge_discovery_*.json") or ""),
        "rule_suggestions": str(_latest(REPORTS, "research_rule_improvement_suggestions_*.json") or ""),
        "validation_dashboard": str(_latest(REPORTS, "validation_dashboard_latest.json") or ""),
        "notion_sync": str(ROOT / "logs" / "notion_sync" / "latest_sync.json"),
    }


def load_research_board_rows(csv_path: Optional[Path], json_path: Optional[Path]) -> List[Dict[str, str]]:
    rows: List[Dict[str, str]] = []
    if csv_path and csv_path.exists():
        with open(csv_path, encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
    if rows:
        return rows
    data = _load_json(json_path)
    if not data:
        return []
    for rec in data.get("records") or []:
        board = (rec.get("analyst_reports") or {}).get("research_board") or rec.get("research_board_summary") or {}
        rows.append(
            {
                "ticker": rec.get("ticker", ""),
                "research_classification": board.get("research_classification", ""),
                "analyst_consensus": board.get("analyst_consensus", ""),
                "fundamentals_label": (rec.get("analyst_reports") or {}).get("fundamentals", {}).get("fundamentals_label", ""),
                "technical_grade": (rec.get("analyst_reports") or {}).get("technical", {}).get("technical_grade", ""),
                "technical_bias": rec.get("trade_bias", ""),
                "catalyst_label": (rec.get("analyst_reports") or {}).get("catalyst", {}).get("catalyst_label", ""),
                "risk_label": (rec.get("analyst_reports") or {}).get("risk", {}).get("risk_label", ""),
                "source_confidence_label": rec.get("source_confidence_label", ""),
                "final_research_summary": board.get("final_research_summary", ""),
            }
        )
    return rows


def _weekly_return_pct(ticker: str) -> Optional[float]:
    try:
        from src.data_fetchers.ohlcv_cache import fetch_with_cache

        df, info = fetch_with_cache(ticker, "1mo", "1d", prefer_cache=True)
        if df is None or len(df) < 6:
            return None
        close = df["Close"].astype(float)
        last = float(close.iloc[-1])
        prev = float(close.iloc[-6])
        if prev == 0:
            return None
        return round((last - prev) / prev * 100, 2)
    except Exception:
        return None


def build_market_recap(
    tickers: Sequence[str],
    *,
    no_news: bool = False,
) -> Dict[str, Any]:
    recap: Dict[str, Any] = {
        "spy_weekly_pct": _weekly_return_pct("SPY"),
        "qqq_weekly_pct": _weekly_return_pct("QQQ"),
        "vix_weekly_pct": _weekly_return_pct("^VIX"),
        "watchlist_moves": {},
        "news_available": False,
        "news_headlines": [],
        "volatility_regime": "unknown",
        "market_tone": "mixed — manual confirmation required",
    }
    for sym in tickers:
        if sym in ("SPY", "QQQ"):
            continue
        chg = _weekly_return_pct(sym)
        if chg is not None:
            recap["watchlist_moves"][sym] = chg

    vix = recap.get("vix_weekly_pct")
    if vix is not None:
        if abs(vix) > 8:
            recap["volatility_regime"] = "elevated volatility"
        else:
            recap["volatility_regime"] = "moderate volatility"

    spy = recap.get("spy_weekly_pct")
    qqq = recap.get("qqq_weekly_pct")
    if spy is not None and qqq is not None:
        if spy > 0.5 and qqq > 0.5:
            recap["market_tone"] = "risk-on bias in benchmarks (research context only)"
        elif spy < -0.5 and qqq < -0.5:
            recap["market_tone"] = "risk-off bias in benchmarks (research context only)"
        else:
            recap["market_tone"] = "mixed benchmark tone — validation required"

    if not no_news:
        try:
            from src.data_fetchers.news_fetcher import NewsDataFetcher

            fetcher = NewsDataFetcher()
            headlines = fetcher.get_headlines(
                query="stock market Federal Reserve earnings semiconductor",
                days_back=7,
            )
            if headlines:
                recap["news_available"] = True
                recap["news_headlines"] = headlines[:8]
        except Exception:
            recap["news_available"] = False
    else:
        recap["news_note"] = "news skipped (--no-news)"

    return recap


def _bucket_rows(rows: List[Dict[str, str]]) -> Dict[str, List[Dict[str, str]]]:
    buckets: Dict[str, List[Dict[str, str]]] = {b: [] for b in CLASSIFICATION_BUCKETS}
    buckets["Unclassified"] = []
    for row in rows:
        rc = row.get("research_classification") or "Unclassified"
        if rc == "Weak Evidence":
            rc = "Avoid / Poor Evidence"
        if rc not in buckets:
            buckets["Unclassified"].append(row)
        else:
            buckets[rc].append(row)
    return buckets


def _strategy_type(row: Dict[str, str]) -> str:
    tech = (row.get("technical_grade") or "").upper()
    cat = (row.get("catalyst_label") or "").lower()
    risk = (row.get("risk_label") or "").upper()
    opts = (row.get("options_label") or "").lower()
    if "BAD" in risk:
        return "risk-gate repair"
    if "chain" in opts or "option" in opts:
        return "options-chain manual review"
    if "earn" in cat:
        return "catalyst follow-through"
    if tech in ("A", "B") and (row.get("technical_bias") or "").lower() == "long":
        return "trend continuation"
    if tech in ("C", "D", "F"):
        return "reversal watch"
    return "data-quality watch"


def build_strategy_candidates(rows: List[Dict[str, str]]) -> List[Dict[str, Any]]:
    candidates: List[Dict[str, Any]] = []
    monitor_classes = (
        "High-Quality Candidate",
        "Strong Watchlist Candidate",
        "Needs More Confirmation",
        "Risk Problem",
    )
    for row in rows:
        rc = row.get("research_classification") or ""
        if rc not in monitor_classes and rc != "Weak Evidence":
            continue
        ticker = row.get("ticker") or "?"
        candidates.append(
            {
                "ticker": ticker,
                "research_thesis": row.get("final_research_summary") or "manual review required",
                "evidence_supporting": [
                    f"classification: {rc}",
                    f"fundamentals: {row.get('fundamentals_label', 'missing')}",
                    f"technical: {row.get('technical_grade', 'missing')} / {row.get('technical_bias', 'missing')}",
                    f"catalyst: {row.get('catalyst_label', 'missing')}",
                    f"source confidence: {row.get('source_confidence_label', 'missing')}",
                ],
                "would_improve_setup": row.get("confirmation_needed") or "confirm data + risk gate",
                "would_invalidate_interest": row.get("key_risks") or "risk gate failure or weak validation",
                "manual_checks_required": [
                    "options chain manual review" if "option" in (row.get("options_label") or "").lower() else "desk review",
                    "document check (Quartr / TradingView notes) if catalyst-driven",
                ],
                "risk_gate_status": row.get("risk_label") or "unknown",
                "validation_context": "see Validation Lab section — human approval required for rule changes",
                "strategy_type": _strategy_type(row),
            }
        )
    return candidates[:12]


def build_manual_checks(rows: List[Dict[str, str]], validation: Dict[str, Any]) -> List[str]:
    checks = [
        "Quartr / TradingView document review for catalyst names",
        "Options chain manual review for names with options suitability",
        "Data confidence verification on source_confidence_label warnings",
        "Risk gate repair review where risk_label is BAD_RISK",
        "Log outcomes with log-outcome after manual review",
    ]
    for row in rows[:8]:
        if row.get("manual_verification_needed", "").lower() in ("yes", "true", "1"):
            checks.append(f"Manual verification: {row.get('ticker')} — data confidence")
    if validation.get("overfitting_warnings"):
        checks.append("Review validation overfitting warnings before rule changes")
    return checks


def build_evidence_bundle(
    *,
    week_start: date,
    week_end: date,
    rows: List[Dict[str, str]],
    market_recap: Dict[str, Any],
    validation: Dict[str, Any],
    data_intel: Dict[str, Any],
    sources: Dict[str, Optional[str]],
) -> Dict[str, Any]:
    return {
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "research_board_rows": rows,
        "market_recap": market_recap,
        "validation_summary": validation,
        "data_intelligence": data_intel,
        "source_files": sources,
        "disclaimer": "Research-only — not financial advice.",
    }


def build_deterministic_openai_fallback(
    *,
    market_recap: Dict[str, Any],
    rows: List[Dict[str, str]],
    validation: Dict[str, Any],
    data_intel: Dict[str, Any],
) -> Dict[str, Any]:
    buckets = _bucket_rows(rows)
    top_themes: List[str] = []
    for row in rows[:20]:
        theme = row.get("theme") or row.get("category")
        if theme:
            top_themes.append(str(theme))
    exec_lines = [
        f"[executive_summary] Market tone: {market_recap.get('market_tone', 'unknown')}",
        f"[executive_summary] SPY weekly: {market_recap.get('spy_weekly_pct', 'missing')}% | QQQ: {market_recap.get('qqq_weekly_pct', 'missing')}%",
        f"[executive_summary] High-quality candidates: {len(buckets.get('High-Quality Candidate', []))} — manual review required",
        f"[executive_summary] Strong watchlist: {len(buckets.get('Strong Watchlist Candidate', []))}",
        f"[executive_summary] Validation samples: {(validation.get('research_board_backtest') or {}).get('samples', 'missing')}",
        f"[executive_summary] Data/news: news={'available' if market_recap.get('news_available') else 'unavailable'}",
    ]
    return {
        "executive_summary": exec_lines,
        "market_recap": [
            f"[market_recap] Volatility regime: {market_recap.get('volatility_regime')}",
            f"[market_recap] Watchlist moves: {market_recap.get('watchlist_moves')}",
        ],
        "this_week_focus": [
            f"[this_week_focus] Review tickers: {', '.join(sorted({r.get('ticker','') for r in rows if r.get('ticker')})[:12])}",
            f"[this_week_focus] Data confidence issues: see data intelligence report",
        ],
        "strategy_candidates": [],
        "contradictions_or_warnings": validation.get("overfitting_warnings") or [],
        "manual_checks": build_manual_checks(rows, validation),
        "human_approval_required": [
            "Rule suggestions — human approval required",
            "Notion live sync — manual only",
            "Scoring / validation weight changes — not automated",
        ],
        "confidence": "Medium",
        "unsupported_claims_removed": [],
    }


def render_markdown_brief(
    *,
    week_start: date,
    week_end: date,
    payload: Dict[str, Any],
    openai_sections: Optional[Dict[str, Any]],
) -> str:
    oa = openai_sections or {}
    lines = [
        f"# Weekly Market Research Brief — {week_start.isoformat()} to {week_end.isoformat()}",
        "",
        "## 1. Executive Summary",
        "",
    ]
    for item in oa.get("executive_summary") or payload.get("executive_summary") or []:
        lines.append(f"- {item}")
    lines.extend(["", "## 2. Last Week Market Recap", ""])
    recap = payload.get("market_recap") or {}
    lines.append(f"- SPY weekly change: {recap.get('spy_weekly_pct', 'missing')}%")
    lines.append(f"- QQQ weekly change: {recap.get('qqq_weekly_pct', 'missing')}%")
    lines.append(f"- VIX proxy weekly change: {recap.get('vix_weekly_pct', 'missing')}%")
    lines.append(f"- Volatility regime: {recap.get('volatility_regime')}")
    lines.append(f"- Market tone: {recap.get('market_tone')}")
    if recap.get("watchlist_moves"):
        lines.append("- Watchlist moves (1w, cached OHLCV):")
        for sym, pct in sorted(recap["watchlist_moves"].items(), key=lambda x: -abs(x[1]))[:12]:
            lines.append(f"  - {sym}: {pct}%")
    if recap.get("news_available"):
        lines.append("- Notable headlines (NewsAPI, if configured):")
        for h in recap.get("news_headlines") or []:
            lines.append(f"  - {h.get('title', '')[:120]}")
    else:
        lines.append("- News: unavailable or skipped — manual verification required")

    lines.extend(["", "## 3. This Week Research Focus", ""])
    for item in oa.get("this_week_focus") or []:
        lines.append(f"- {item}")

    lines.extend(["", "## 4. Research Board Summary", ""])
    for bucket, bucket_rows in (payload.get("research_board_summary") or {}).items():
        if not bucket_rows:
            continue
        lines.append(f"### {bucket}")
        for row in bucket_rows:
            lines.append(
                f"- **{row.get('ticker')}** | {row.get('research_classification')} | "
                f"consensus {row.get('analyst_consensus')} | fundamentals {row.get('fundamentals_label')} | "
                f"technical {row.get('technical_grade')}/{row.get('technical_bias')} | catalyst {row.get('catalyst_label')} | "
                f"risk {row.get('risk_label')} | confidence {row.get('source_confidence_label')} — "
                f"{(row.get('final_research_summary') or '')[:200]}"
            )

    lines.extend(["", "## 5. Strategy Candidates to Monitor", ""])
    lines.append("*Research-only strategy candidates — not trade recommendations.*")
    lines.append("")
    for cand in payload.get("strategy_candidates") or []:
        lines.append(f"### {cand.get('ticker')} — {cand.get('strategy_type')}")
        lines.append(f"- Thesis: {cand.get('research_thesis')}")
        lines.append(f"- Evidence: {', '.join(cand.get('evidence_supporting') or [])}")
        lines.append(f"- Would improve: {cand.get('would_improve_setup')}")
        lines.append(f"- Invalidation: {cand.get('would_invalidate_interest')}")
        lines.append(f"- Manual checks: {', '.join(cand.get('manual_checks_required') or [])}")
        lines.append(f"- Risk gate: {cand.get('risk_gate_status')}")
        lines.append(f"- Validation: {cand.get('validation_context')}")
        lines.append("")

    lines.extend(["", "## 6. Validation Lab Context", ""])
    vc = payload.get("validation_context") or {}
    for k, v in vc.items():
        lines.append(f"- {k}: {v}")

    lines.extend(["", "## 7. Data Intelligence / Source Confidence", ""])
    dc = payload.get("data_confidence") or {}
    for k, v in dc.items():
        if isinstance(v, list):
            lines.append(f"- {k}:")
            for item in v:
                lines.append(f"  - {item}")
        else:
            lines.append(f"- {k}: {v}")

    lines.extend(["", "## 8. Manual Review Checklist", ""])
    for item in payload.get("manual_checks") or []:
        lines.append(f"- [ ] {item}")

    lines.extend(["", "## 9. This Week Watch Conditions", ""])
    for wc in payload.get("watch_conditions") or []:
        lines.append(f"### {wc.get('ticker')}")
        lines.append(f"- Improve evidence: {wc.get('improve')}")
        lines.append(f"- Weaken evidence: {wc.get('weaken')}")
        lines.append(f"- Manual check: {wc.get('manual')}")
        lines.append(f"- Next trigger: {wc.get('trigger')}")

    lines.extend(["", "## 10. Human Approval Required", ""])
    for item in payload.get("human_approval_required") or []:
        lines.append(f"- {item}")

    lines.extend(
        [
            "",
            "## 11. Terminal Commands for the Week",
            "",
            "```bash",
            "cd ~/soxl_ultimate",
            "source .venv/bin/activate",
            "",
            "python3 main.py doctor",
            "python3 main.py daily --tickers AMD NVDA PLTR UNH COIN TSLA --no-notion",
            "python3 main.py export-research-board --latest",
            "python3 main.py sync-research-board --latest --dry-run --dedupe-ticker",
            "python3 main.py backtest-research-board --tickers AMD NVDA PLTR --period 1y --fast --no-news",
            "python3 main.py validation-summary",
            "python3 main.py weekly-brief --sync-notion --dry-run",
            "```",
            "",
            "## 12. Research-Only Disclaimer",
            "",
            payload.get("disclaimer", ""),
            "",
        ]
    )
    text = "\n".join(lines)
    if BANNED_RE.search(text):
        text = BANNED_RE.sub("[removed]", text)
    return text


def build_weekly_brief(
    *,
    week: Optional[str] = None,
    tickers: Optional[Sequence[str]] = None,
    no_news: bool = False,
    use_openai: bool = True,
) -> Dict[str, Any]:
    from src.backtest.validation_lab.validation_summary import build_validation_summary

    week_start, week_end = parse_week_range(week)
    symbols = [t.upper() for t in (tickers or DEFAULT_TICKERS)]
    sources = load_source_files()

    csv_path = Path(sources["research_board_csv"]) if sources.get("research_board_csv") else None
    json_path = Path(sources["research_board_json"]) if sources.get("research_board_json") else None
    rows = load_research_board_rows(csv_path, json_path)

    market_recap = build_market_recap(symbols, no_news=no_news)
    validation = build_validation_summary()
    bt_data = _load_json(Path(sources["backtest"])) if sources.get("backtest") else None
    if bt_data:
        validation = {
            **validation,
            "research_board_backtest": {
                "samples": bt_data.get("sample_count"),
                "no_lookahead": bt_data.get("no_lookahead"),
            },
        }
    fail_data = _load_json(Path(sources["failure_analysis"])) if sources.get("failure_analysis") else None
    edge_data = _load_json(Path(sources["edge_discovery"])) if sources.get("edge_discovery") else None
    sugg_data = _load_json(Path(sources["rule_suggestions"])) if sources.get("rule_suggestions") else None
    if fail_data:
        validation.setdefault("failure_analysis", {})["failure_rate_pct"] = fail_data.get("failure_rate_pct")
        validation["failure_analysis"]["top_causes"] = fail_data.get("top_causes")
    if edge_data:
        validation.setdefault("edge_discovery", {})["validated_count"] = len(
            edge_data.get("validated_edges") or []
        )
    if sugg_data:
        validation["rule_suggestions_count"] = len(sugg_data.get("suggestions") or [])
    data_intel = _load_json(Path(sources["data_intelligence"])) if sources.get("data_intelligence") else {}
    buckets = _bucket_rows(rows)
    strategy_candidates = build_strategy_candidates(rows)

    validation_context = {
        "sample_count": (validation.get("research_board_backtest") or {}).get("samples"),
        "walk_forward": (validation.get("walk_forward") or {}).get("robustness_label"),
        "validated_edges": (validation.get("edge_discovery") or {}).get("validated_count"),
        "failure_rate_pct": (validation.get("failure_analysis") or {}).get("failure_rate_pct"),
        "risk_gate_useful": (validation.get("attribution") or {}).get("risk_gate_useful"),
        "rule_suggestions": validation.get("rule_suggestions_count"),
        "overfitting_warnings": validation.get("overfitting_warnings"),
        "requires_human_approval": True,
    }

    data_confidence = {
        "cache": (data_intel or {}).get("cache_status"),
        "market_data": (data_intel or {}).get("market_data_confidence"),
        "missing_risks": (data_intel or {}).get("missing_data_risks"),
        "pit_note": "PIT fundamentals: use pit-fundamentals-status — current-data warning when not cached",
        "news": "available" if market_recap.get("news_available") else "unavailable",
    }

    watch_conditions = []
    for row in rows[:10]:
        ticker = row.get("ticker")
        if not ticker:
            continue
        watch_conditions.append(
            {
                "ticker": ticker,
                "improve": row.get("what_would_improve_setup") or row.get("confirmation_needed") or "confirm desks",
                "weaken": row.get("key_risks") or "risk gate fail",
                "manual": row.get("next_manual_check") or "manual review required",
                "trigger": "re-scan after new data or validation run",
            }
        )

    evidence = build_evidence_bundle(
        week_start=week_start,
        week_end=week_end,
        rows=rows,
        market_recap=market_recap,
        validation=validation,
        data_intel=data_intel or {},
        sources=sources,
    )

    openai_sections = None
    openai_used = False
    if use_openai:
        from src.config.settings import get_settings
        from src.ai.openai_weekly_validator import generate_weekly_brief_with_openai

        settings = get_settings()
        openai_sections = generate_weekly_brief_with_openai(
            evidence, api_key=settings.openai_api_key
        )
        openai_used = openai_sections is not None

    if not openai_sections:
        openai_sections = build_deterministic_openai_fallback(
            market_recap=market_recap,
            rows=rows,
            validation=validation,
            data_intel=data_intel or {},
        )

    payload: Dict[str, Any] = {
        "week_start": week_start.isoformat(),
        "week_end": week_end.isoformat(),
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_files_used": sources,
        "openai_used": openai_used,
        "openai_confidence": openai_sections.get("confidence"),
        "executive_summary": openai_sections.get("executive_summary"),
        "market_recap": market_recap,
        "research_board_summary": buckets,
        "strategy_candidates": strategy_candidates,
        "validation_context": validation_context,
        "data_confidence": data_confidence,
        "manual_checks": openai_sections.get("manual_checks") or build_manual_checks(rows, validation),
        "human_approval_required": openai_sections.get("human_approval_required")
        or [
            "Rule suggestions from improve-research-rules",
            "Notion live sync",
            "Validation rule changes",
        ],
        "watch_conditions": watch_conditions,
        "disclaimer": (
            "This is a research operations brief generated from the Research Analyst Network. "
            "It is not financial advice, not a buy/sell recommendation, and not an automated "
            "trading signal. Manual review is required."
        ),
    }

    md = render_markdown_brief(
        week_start=week_start,
        week_end=week_end,
        payload=payload,
        openai_sections=openai_sections,
    )
    payload["markdown"] = md
    payload["title"] = f"Weekly Market Research Brief — {week_start.isoformat()} to {week_end.isoformat()}"
    return payload


def write_weekly_brief_reports(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d")
    json_path = REPORTS / f"weekly_research_brief_{ts}.json"
    md_path = REPORTS / f"weekly_research_brief_{ts}.md"
    out = {k: v for k, v in payload.items() if k != "markdown"}
    json_path.write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
    md_path.write_text(payload.get("markdown") or "", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
