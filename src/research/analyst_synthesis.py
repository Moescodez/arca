"""
Analyst Synthesis — rules-first historical pattern thesis across analyst desks.

Synthesizes cached desk artifacts (analyst_reports, backtests, weekly expectancy,
desk inspection, journal) into constructive research windows and scenario bands.
Optional LLM prose polish when THESIQ_LLM_ENABLED=true; never fabricates data.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.research.analyst_inspection import inspect_ticker_desks
from src.research.technical_claims import build_current_technical_evidence
from src.research.ticker_data import load_artifact, resolve_universe_tickers

RESEARCH_DISCLAIMER = (
    "Historical pattern thesis — research-only. Constructive windows describe "
    "historical context, not trade instructions. Scenario bands are not forecasts."
)
FORBIDDEN = (
    "buy now",
    "sell now",
    "must enter",
    "guaranteed profit",
    "guaranteed return",
    "place order",
    "strong buy",
    "strong sell",
)

CONSTRUCTIVE_WIN_RATE = 55.0
CONSTRUCTIVE_MIN_SAMPLES = 4


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _safe_float(v: Any) -> Optional[float]:
    try:
        if v is None:
            return None
        f = float(v)
        if math.isnan(f):
            return None
        return f
    except (TypeError, ValueError):
        return None


def _forbidden_check(text: str) -> List[str]:
    low = (text or "").lower()
    return [p for p in FORBIDDEN if p in low]


def _sanitize_text(text: str) -> str:
    out = text or ""
    for phrase in FORBIDDEN:
        out = re.sub(re.escape(phrase), "research review", out, flags=re.IGNORECASE)
    return out


def _load_daily_df(ticker: str) -> Tuple[Optional[pd.DataFrame], str]:
    try:
        from src.data_fetchers.ohlcv_cache import fetch_with_cache

        df, info = fetch_with_cache(ticker, "24mo", "1d", prefer_cache=True, refresh_if_stale=True)
        if df is not None and not df.empty:
            return df, info.get("source") or "cache"
    except Exception:
        pass
    return None, "missing"


def _weekly_calendar_windows(df: pd.DataFrame, *, months: int = 24) -> List[Dict[str, Any]]:
    """ISO week-start buckets with historical return and constructive label."""
    if df is None or df.empty or len(df) < 20:
        return []

    work = df.copy()
    if not isinstance(work.index, pd.DatetimeIndex):
        work.index = pd.to_datetime(work.index)
    work = work.sort_index()
    cutoff = work.index.max() - pd.DateOffset(months=months)
    work = work.loc[work.index >= cutoff]

    weekly = work["Close"].resample("W-MON").agg(["first", "last"])
    weekly = weekly.dropna()
    if weekly.empty:
        return []

    buckets: List[Dict[str, Any]] = []
    for dt, row in weekly.iterrows():
        start = row["first"]
        end = row["last"]
        if not start or not end:
            continue
        ret_pct = round((end / start - 1) * 100, 2)
        week_start = pd.Timestamp(dt).strftime("%Y-%m-%d")
        buckets.append(
            {
                "week_start": week_start,
                "return_pct": ret_pct,
                "positive_week": bool(ret_pct > 0),
                "sample_size": 1,
            }
        )

    # Seasonality: aggregate by ISO week-of-year across years
    woy_stats: Dict[int, Dict[str, Any]] = {}
    for b in buckets:
        woy = int(pd.Timestamp(b["week_start"]).isocalendar().week)
        slot = woy_stats.setdefault(woy, {"wins": 0, "count": 0, "returns": []})
        slot["count"] += 1
        if b["positive_week"]:
            slot["wins"] += 1
        slot["returns"].append(b["return_pct"])

    for b in buckets:
        woy = int(pd.Timestamp(b["week_start"]).isocalendar().week)
        slot = woy_stats.get(woy) or {}
        count = slot.get("count") or 0
        wins = slot.get("wins") or 0
        win_rate = round(wins / count * 100, 1) if count else 0.0
        avg_ret = round(sum(slot.get("returns") or []) / count, 2) if count else 0.0
        constructive = (
            count >= CONSTRUCTIVE_MIN_SAMPLES
            and win_rate >= CONSTRUCTIVE_WIN_RATE
            and avg_ret > 0
        )
        b["week_of_year"] = woy
        b["seasonal_win_rate"] = win_rate
        b["seasonal_avg_return_pct"] = avg_ret
        b["seasonal_sample_size"] = count
        b["constructive_research_window"] = constructive
        b["label"] = (
            "constructive research window"
            if constructive
            else "hold research bias"
            if win_rate >= 45
            else "neutral historical context"
        )

    return buckets[-52:]  # last ~12 months of weekly buckets


def _build_causal_links(
    rec: Dict[str, Any],
    *,
    bt: Dict[str, Any],
    patterns: Dict[str, Any],
    technical_evidence: Dict[str, Any],
    earnings: Dict[str, Any],
    expectancy: Optional[Dict[str, Any]],
    accuracy_patterns: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    links: List[Dict[str, Any]] = []
    reports = rec.get("analyst_reports") or {}
    fund = reports.get("fundamentals") or {}
    opts = reports.get("options") or {}

    current_claims = technical_evidence.get("claims") or []

    def evidence_refs(claim_type: str, *, name_contains: str = "") -> List[Dict[str, Any]]:
        refs: List[Dict[str, Any]] = []
        for claim in current_claims:
            if claim.get("claim_type") != claim_type:
                continue
            if name_contains:
                pattern_name = str((claim.get("value") or {}).get("pattern_name") or "").lower()
                if name_contains not in pattern_name:
                    continue
            refs.append(
                {
                    "claim_id": claim.get("claim_id"),
                    "observed_at": claim.get("observed_at"),
                    "evidence_ref": claim.get("evidence_ref"),
                    "content_sha256": claim.get("content_sha256"),
                }
            )
        return refs

    false_br = _safe_float(bt.get("false_breakout_rate"))
    detected = patterns.get("patterns") or patterns.get("detected_patterns") or []
    has_breakout = any(
        "break" in str(p.get("pattern_name") or p.get("pattern") or p.get("name") or "").lower()
        for p in detected
    )

    if false_br is not None and false_br >= 50 and has_breakout:
        breakout_refs = evidence_refs("detected_pattern", name_contains="break")
        if not breakout_refs:
            has_breakout = False
    if false_br is not None and false_br >= 50 and has_breakout:
        links.append(
            {
                "cause": f"Elevated false-breakout rate ({false_br:.0f}%) with active breakout patterns",
                "effect": "Wider scenario band — treat breakout as research stress-test only",
                "evidence_source": "strategy_backtests.json + patterns.json",
                "technical_evidence": breakout_refs,
                "confidence": "medium" if false_br >= 60 else "low",
            }
        )

    earn_date = earnings.get("earnings_date") or rec.get("next_earnings_date")
    iv_label = str(opts.get("iv_rank_label") or opts.get("iv_label") or "").lower()
    if earn_date and any(x in iv_label for x in ("high", "elevated", "rich")):
        links.append(
            {
                "cause": f"Earnings window ({earn_date}) with elevated implied volatility",
                "effect": "Historical pattern: wider weekly move range around catalyst weeks",
                "evidence_source": "earnings_intel.json + options desk",
                "confidence": "medium",
            }
        )

    win_rate = _safe_float(bt.get("historical_success_rate"))
    if win_rate is not None:
        wr_pct = win_rate * 100 if win_rate <= 1 else win_rate
        rsi_claim = next((c for c in current_claims if c.get("claim_type") == "rsi_14"), None)
        vwap_claim = next((c for c in current_claims if c.get("claim_type") == "vwap"), None)
        positive_alignment = bool(
            rsi_claim
            and vwap_claim
            and rsi_claim.get("direction") in {"above_midline", "overbought_zone"}
            and vwap_claim.get("direction") == "above_vwap"
        )
        aligned_refs = evidence_refs("rsi_14") + evidence_refs("vwap")
        if wr_pct >= 55 and positive_alignment:
            links.append(
                {
                    "cause": f"Current RSI/VWAP observations aligned with {wr_pct:.0f}% historical win rate",
                    "effect": "Constructive research window when desk evidence agrees — not a trade signal",
                    "evidence_source": "technicals.json + strategy_backtests.json",
                    "technical_evidence": aligned_refs,
                    "confidence": "medium" if wr_pct >= 60 else "low",
                }
            )
        elif wr_pct < 45 and positive_alignment:
            links.append(
                {
                    "cause": f"Current RSI/VWAP observations vs {wr_pct:.0f}% historical win rate",
                    "effect": "Hold research bias — desk conflict widens scenario uncertainty",
                    "evidence_source": "technicals.json + strategy_backtests.json",
                    "technical_evidence": aligned_refs,
                    "confidence": "medium",
                }
            )

    fund_label = str(fund.get("foundation_label") or fund.get("fundamentals_label") or "").lower()
    if any(x in fund_label for x in ("weak", "poor", "caution")) and win_rate and win_rate < 0.5:
        links.append(
            {
                "cause": "Weak fundamentals with sub-50% backtest win rate",
                "effect": "Bear-band scenario receives more historical weight in synthesis",
                "evidence_source": "fundamentals.json + strategy_backtests.json",
                "confidence": "medium",
            }
        )

    for ap in accuracy_patterns[:3]:
        matching_refs = []
        target = str(ap.get("pattern") or "").lower()
        for claim in current_claims:
            if claim.get("claim_type") != "detected_pattern":
                continue
            current_name = str((claim.get("value") or {}).get("pattern_name") or "").lower()
            if current_name == target:
                matching_refs.extend(evidence_refs("detected_pattern", name_contains=target))
                break
        if not matching_refs:
            continue
        links.append(
            {
                "cause": f"Pattern '{ap.get('pattern')}' — {ap.get('win_rate_pct', 0):.0f}% win rate (n={ap.get('sample_size', 0)})",
                "effect": f"Historical proof: {ap.get('dependability_label', 'INSUFFICIENT')} dependability",
                "evidence_source": ap.get("source") or "pattern_accuracy_report",
                "technical_evidence": matching_refs,
                "confidence": "high" if ap.get("sample_size", 0) >= 15 else "low",
            }
        )

    if expectancy and expectancy.get("weekly_range_pct"):
        rng = expectancy["weekly_range_pct"]
        links.append(
            {
                "cause": "ATR + desk bias scenario math",
                "effect": f"Scenario band {rng.get('low')}% to {rng.get('high')}% over 5 sessions",
                "evidence_source": "weekly_expectancy + risk_plan",
                "confidence": expectancy.get("supervisor", {}).get("confidence") or "low",
            }
        )

    return links[:10]


def _historical_proof(
    sym: str,
    bt: Dict[str, Any],
    patterns: Dict[str, Any],
    journal: Dict[str, Any],
    technical_evidence: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    citations: List[Dict[str, Any]] = []
    sample = int(bt.get("historical_sample_size") or bt.get("sample_size") or 0)
    win = _safe_float(bt.get("historical_success_rate"))
    if sample:
        wr = round(win * 100, 1) if win is not None and win <= 1 else (win or 0)
        citations.append(
            {
                "claim": f"Strategy backtest win rate {wr}% over {sample} samples",
                "source": "strategy_backtests.json",
                "dependability": bt.get("backtest_edge_label") or bt.get("strategy_confidence") or "INSUFFICIENT",
                "sample_size": sample,
            }
        )

    try:
        from src.backtest.accuracy_lookup import AccuracyLookup

        lookup = AccuracyLookup.from_reports_dir()
        if lookup.available:
            traced_patterns = {
                str((claim.get("value") or {}).get("pattern_name") or "").lower(): claim
                for claim in ((technical_evidence or {}).get("claims") or [])
                if claim.get("claim_type") == "detected_pattern"
            }
            for p in (patterns.get("patterns") or [])[:5]:
                pname = p.get("pattern_name") or p.get("pattern") or p.get("name") or ""
                traced = traced_patterns.get(str(pname).lower())
                if not traced:
                    continue
                stat = lookup.pattern_stats(pname)
                if stat and stat.sample_size >= 3:
                    citations.append(
                        {
                            "claim": f"{pname}: {stat.win_rate_pct}% win rate, {stat.dependability_label} dependability",
                            "source": lookup.source or "pattern_accuracy_report",
                            "dependability": stat.dependability_label,
                            "sample_size": stat.sample_size,
                            "observed_at": traced.get("observed_at"),
                            "evidence_ref": traced.get("evidence_ref"),
                            "content_sha256": traced.get("content_sha256"),
                        }
                    )
            if lookup.best_combos:
                citations.append(
                    {
                        "claim": f"Best combo context: {lookup.best_combos[0]}",
                        "source": lookup.source or "pattern_accuracy_report",
                        "dependability": "reference",
                        "sample_size": 0,
                    }
                )
    except Exception:
        pass

    entries = journal.get("entries") or []
    if entries:
        citations.append(
            {
                "claim": f"{len(entries)} journal entries on record for outcome tracking",
                "source": "journal.json",
                "dependability": "journal",
                "sample_size": len(entries),
            }
        )

    matched = bt.get("matched_rules") or []
    if matched:
        citations.append(
            {
                "claim": f"Matched strategy rules: {', '.join(matched[:4])}",
                "source": "strategy_backtests.json",
                "dependability": bt.get("strategy_confidence") or "WEAK_MATCH",
                "sample_size": sample,
            }
        )

    return citations[:12]


def _expected_move_pct(
    bt: Dict[str, Any],
    expectancy: Optional[Dict[str, Any]],
    df: Optional[pd.DataFrame],
) -> Dict[str, Any]:
    weekly_rng = (expectancy or {}).get("weekly_range_pct") or {}
    atr = _safe_float((expectancy or {}).get("atr_14"))
    price = _safe_float((expectancy or {}).get("current_price"))
    avg_fav = _safe_float(bt.get("average_favorable_move"))

    atr_weekly_pct = None
    if atr and price:
        atr_weekly_pct = round(atr * math.sqrt(5) / price * 100, 2)

    backtest_move = None
    if avg_fav:
        backtest_move = round(avg_fav, 2) if avg_fav > 1 else round(avg_fav * 100, 2)

    low = weekly_rng.get("low")
    high = weekly_rng.get("high")
    if low is None and atr_weekly_pct:
        low = round(-atr_weekly_pct * 0.85, 2)
    if high is None and atr_weekly_pct:
        high = round(atr_weekly_pct * 0.85, 2)

    sources = []
    if weekly_rng:
        sources.append("weekly_expectancy")
    if atr_weekly_pct:
        sources.append("atr_14")
    if backtest_move:
        sources.append("strategy_backtests")

    return {
        "scenario_band_low_pct": low,
        "scenario_band_high_pct": high,
        "atr_weekly_pct": atr_weekly_pct,
        "backtest_avg_move_pct": backtest_move,
        "historical_win_rate_pct": round(
            (_safe_float(bt.get("historical_success_rate")) or 0) * (100 if (_safe_float(bt.get("historical_success_rate")) or 0) <= 1 else 1),
            1,
        )
        if bt.get("historical_success_rate") is not None
        else None,
        "sources": sources,
        "label": (
            f"Scenario band {_fmt_pct(low)} to {_fmt_pct(high)}"
            if low is not None and high is not None
            else "Insufficient move-range data"
        ),
    }


def _fmt_pct(val: Optional[float]) -> str:
    if val is None:
        return "—"
    sign = "+" if val > 0 else ""
    return f"{sign}{val:.1f}%"


def _supervise_synthesis(
    rec: Dict[str, Any],
    *,
    causal_links: List[Dict[str, Any]],
    calendar_windows: List[Dict[str, Any]],
    historical_proof: List[Dict[str, Any]],
    desk_inspection: Dict[str, Any],
    thesis_text: str,
) -> Dict[str, Any]:
    checks: List[str] = []
    missing: List[str] = []
    forbidden_hits = _forbidden_check(thesis_text)

    if not historical_proof:
        missing.append("backtest_citations")
    if not calendar_windows:
        missing.append("weekly_calendar")
    if desk_inspection.get("missing_count", 0) >= 3:
        missing.append("desk_coverage")
        checks.append(f"{desk_inspection.get('missing_count')} analyst desks missing")

    constructive = [w for w in calendar_windows if w.get("constructive_research_window")]
    if constructive:
        checks.append(f"{len(constructive)} week(s) tagged as constructive research windows (seasonal)")

    verdict = "INSUFFICIENT"
    if historical_proof and calendar_windows and desk_inspection.get("present_count", 0) >= 3:
        verdict = "PARTIAL" if missing else "GROUNDED"
    elif historical_proof or calendar_windows:
        verdict = "PARTIAL"

    if forbidden_hits:
        verdict = "BLOCKED"
        checks.append(f"Forbidden language stripped: {', '.join(forbidden_hits)}")

    confidence = "low"
    if verdict == "GROUNDED" and len(causal_links) >= 3:
        confidence = "medium"
    elif verdict == "PARTIAL" and historical_proof:
        confidence = "low"

    mode = "rules_only"
    try:
        from src.ai.provider_registry import is_llm_enabled

        if is_llm_enabled():
            mode = "rules_primary_llm_available"
    except Exception:
        pass

    return {
        "mode": mode,
        "verdict": verdict,
        "confidence": confidence,
        "headline": {
            "GROUNDED": "Desk evidence, backtest proof, and calendar windows align for synthesis.",
            "PARTIAL": "Partial desk data — thesis uses available cached artifacts only.",
            "INSUFFICIENT": "More desk refresh needed before reliable historical thesis.",
            "BLOCKED": "Supervisor blocked output — research-only language enforced.",
        }.get(verdict, "Historical thesis pending"),
        "checks": checks,
        "missing_inputs": missing,
        "manual_review_required": True,
        "research_only": True,
        "generated_at": _now(),
    }


def rules_only_thesis(packet: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministic narrative from evidence packet — no LLM."""
    sym = packet.get("ticker") or "TICKER"
    causal = packet.get("causal_links") or []
    calendar = packet.get("calendar_windows") or []
    proof = packet.get("historical_proof") or []
    move = packet.get("expected_move_pct") or {}
    desk = packet.get("desk_inspection") or {}
    constructive = [w for w in calendar if w.get("constructive_research_window")]
    technical_claims = (packet.get("technical_evidence") or {}).get("claims") or []

    exec_lines = [
        f"{sym} historical pattern thesis synthesizes {desk.get('present_count', 0)} present analyst desks "
        f"with {len(proof)} backtest citations.",
        move.get("label") or "Scenario band pending desk inputs.",
    ]
    if constructive:
        exec_lines.append(
            f"Seasonal scan: {len(constructive)} ISO week(s) show constructive research windows "
            f"(win rate ≥{CONSTRUCTIVE_WIN_RATE}%, n≥{CONSTRUCTIVE_MIN_SAMPLES})."
        )

    bull_lines = []
    bear_lines = []
    neutral_lines = []
    for link in causal:
        effect = link.get("effect") or ""
        if any(x in effect.lower() for x in ("bear", "wider", "conflict", "stress")):
            bear_lines.append(f"{link.get('cause')}: {effect}")
        elif any(x in effect.lower() for x in ("constructive", "aligned", "agrees")):
            bull_lines.append(f"{link.get('cause')}: {effect}")
        else:
            neutral_lines.append(f"{link.get('cause')}: {effect}")

    if not bull_lines and proof:
        bull_lines.append(
            f"Historical win rate {move.get('historical_win_rate_pct') or '—'}% — hold research bias when desks agree."
        )
    if not bear_lines:
        bear_lines.append("Bear-band scenario from ATR + invalidation levels — research stress-test only.")

    risks = [f"Missing desk: {a.get('desk')}" for a in (desk.get("missing_actions") or [])[:4]]
    if packet.get("supervisor", {}).get("missing_inputs"):
        risks.extend(f"Missing input: {m}" for m in packet["supervisor"]["missing_inputs"])

    return {
        "executive_summary": _sanitize_text(" ".join(exec_lines)),
        "bull_case": [_sanitize_text(x) for x in bull_lines[:5]],
        "bear_case": [_sanitize_text(x) for x in bear_lines[:5]],
        "neutral_case": [_sanitize_text(x) for x in neutral_lines[:5]] or ["Hold research bias until more desk evidence loads."],
        "calendar_notes": [
            f"Week of {w.get('week_start')}: {w.get('label')} — seasonal win rate {w.get('seasonal_win_rate')}%"
            for w in constructive[:6]
        ],
        "causality_summary": [_sanitize_text(f"{c.get('cause')} → {c.get('effect')}") for c in causal[:6]],
        "technical_observations": [
            _sanitize_text(str(claim.get("claim_text") or ""))
            for claim in technical_claims
            if claim.get("claim_text")
        ],
        "risks": risks[:8] or ["Manual review required — research-only synthesis."],
        "missing_data": desk.get("missing_actions") or [],
        "mode": "rules_only",
        "research_only": True,
    }


def _maybe_llm_polish(packet: Dict[str, Any], rules_doc: Dict[str, Any]) -> Dict[str, Any]:
    """Optional prose polish — evidence packet in, rules thesis as fallback."""
    try:
        from src.ai.provider_registry import is_llm_enabled
        from src.ai.llm_health import can_call
        from src.ai.prompt_registry import build_prompt
        from src.ai.model_router import call_model

        if not is_llm_enabled():
            return rules_doc
        ok, reason = can_call()
        if not ok:
            rules_doc["llm_skipped"] = reason
            return rules_doc

        import json

        prompt = build_prompt(
            "analyst_synthesis_polish",
            json.dumps({"packet": packet, "rules_thesis": rules_doc}, default=str)[:50000],
        )
        llm_out, status, meta = call_model(prompt, alias="fast")
        if not llm_out or status != "LLM_OK":
            rules_doc["llm_skipped"] = status
            return rules_doc

        polished = {**rules_doc}
        for key in ("executive_summary", "bull_case", "bear_case", "neutral_case", "calendar_notes", "causality_summary"):
            if llm_out.get(key):
                val = llm_out[key]
                if isinstance(val, list):
                    polished[key] = [_sanitize_text(str(x)) for x in val]
                else:
                    polished[key] = _sanitize_text(str(val))
        polished["mode"] = "rules_primary_llm_polish"
        polished["model_used"] = meta.get("model") or meta.get("alias") or "fast"
        return polished
    except Exception as exc:
        rules_doc["llm_skipped"] = str(exc)
        return rules_doc


def build_analyst_synthesis(
    ticker: str,
    record: Dict[str, Any],
    *,
    weekly_expectancy: Optional[Dict[str, Any]] = None,
    df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """Build full analyst synthesis payload from cached desk artifacts."""
    sym = ticker.upper().strip()
    rec = record or {}

    bt = load_artifact(sym, "strategy_backtests.json") or (rec.get("analyst_reports") or {}).get("backtest") or {}
    technicals = load_artifact(sym, "technicals.json") or {}
    patterns = load_artifact(sym, "patterns.json") or {}
    earnings = load_artifact(sym, "earnings_intel.json") or {}
    journal = load_artifact(sym, "journal.json") or {}
    desk_inspection = inspect_ticker_desks(rec)

    ohlcv_df, ohlcv_source = (df, "provided") if df is not None and not df.empty else _load_daily_df(sym)
    calendar_windows = _weekly_calendar_windows(ohlcv_df) if ohlcv_df is not None else []

    expectancy = weekly_expectancy
    if expectancy is None:
        try:
            from src.research.weekly_expectancy import compute_weekly_expectancy

            expectancy = compute_weekly_expectancy(sym, rec, risk_plan=rec.get("risk_plan") or {})
        except Exception:
            expectancy = None

    accuracy_patterns: List[Dict[str, Any]] = []
    try:
        from src.backtest.accuracy_lookup import AccuracyLookup

        lookup = AccuracyLookup.from_reports_dir()
        for p in (patterns.get("patterns") or [])[:5]:
            pname = p.get("pattern_name") or p.get("pattern") or p.get("name") or ""
            stat = lookup.pattern_stats(pname)
            if stat:
                accuracy_patterns.append(
                    {
                        "pattern": pname,
                        "win_rate_pct": stat.win_rate_pct,
                        "sample_size": stat.sample_size,
                        "dependability_label": stat.dependability_label,
                        "source": lookup.source,
                    }
                )
    except Exception:
        pass

    technical_evidence = build_current_technical_evidence(sym, technicals, patterns)

    causal_links = _build_causal_links(
        rec,
        bt=bt,
        patterns=patterns,
        technical_evidence=technical_evidence,
        earnings=earnings,
        expectancy=expectancy,
        accuracy_patterns=accuracy_patterns,
    )
    historical_proof = _historical_proof(
        sym,
        bt,
        patterns,
        journal,
        technical_evidence=technical_evidence,
    )
    expected_move_pct = _expected_move_pct(bt, expectancy, ohlcv_df)

    evidence_packet = {
        "ticker": sym,
        "causal_links": causal_links,
        "calendar_windows": calendar_windows,
        "historical_proof": historical_proof,
        "expected_move_pct": expected_move_pct,
        "technical_evidence": technical_evidence,
        "desk_inspection": desk_inspection,
        "inputs_used": {
            "ohlcv_source": ohlcv_source,
            "strategy_backtests": bool(bt),
            "technical_claims": technical_evidence.get("claim_count", 0),
            "patterns": bool(patterns.get("patterns") or patterns.get("manual_patterns")),
            "earnings_intel": bool(earnings),
            "journal_entries": len(journal.get("entries") or []),
            "weekly_expectancy": bool(expectancy and expectancy.get("scenario")),
        },
        "generated_at": _now(),
    }

    rules_doc = rules_only_thesis({**evidence_packet, "supervisor": {}})
    supervisor = _supervise_synthesis(
        rec,
        causal_links=causal_links,
        calendar_windows=calendar_windows,
        historical_proof=historical_proof,
        desk_inspection=desk_inspection,
        thesis_text=rules_doc.get("executive_summary") or "",
    )
    evidence_packet["supervisor"] = supervisor

    thesis_document = _maybe_llm_polish(evidence_packet, rules_doc)
    thesis_document["supervisor_verdict"] = supervisor.get("verdict")
    thesis_document["disclaimer"] = RESEARCH_DISCLAIMER

    constructive_count = sum(1 for w in calendar_windows if w.get("constructive_research_window"))

    return {
        "ticker": sym,
        "source_status": "ok" if historical_proof and calendar_windows else ("partial" if historical_proof or calendar_windows else "missing"),
        "causal_links": causal_links,
        "calendar_windows": calendar_windows,
        "historical_proof": historical_proof,
        "expected_move_pct": expected_move_pct,
        "technical_evidence": technical_evidence,
        "thesis_document": thesis_document,
        "desk_inspection": desk_inspection,
        "supervisor": supervisor,
        "display": {
            "headline": supervisor.get("headline") or "Historical pattern thesis",
            "subheadline": (
                f"{constructive_count} constructive research window(s) · "
                f"{len(causal_links)} causal link(s) · {expected_move_pct.get('label') or 'band pending'}"
            ),
            "move_range_label": expected_move_pct.get("label") or "—",
            "constructive_weeks": constructive_count,
            "desk_score": f"{desk_inspection.get('present_count', 0)}/{len(desk_inspection.get('desks') or [])}",
        },
        "inputs_used": evidence_packet["inputs_used"],
        "disclaimer": RESEARCH_DISCLAIMER,
        "research_only": True,
        "refresh_command": f"python main.py analyst-synthesis --ticker {sym}",
        "generated_at": _now(),
    }


def build_universe_synthesis(
    universe_key: str = "core_watchlist",
    *,
    limit: Optional[int] = None,
    safe: bool = True,
) -> Dict[str, Any]:
    """Batch analyst synthesis for universe tickers."""
    from src.app.ticker_terminal import load_ticker_record

    tickers = resolve_universe_tickers(universe_key)
    if limit:
        tickers = tickers[:limit]

    rows: List[Dict[str, Any]] = []
    for sym in tickers:
        rec = load_ticker_record(sym)
        if not rec:
            rows.append({"ticker": sym, "source_status": "missing", "error": "no_record"})
            continue
        try:
            syn = build_analyst_synthesis(sym, rec)
            rows.append(
                {
                    "ticker": sym,
                    "source_status": syn.get("source_status"),
                    "verdict": syn.get("supervisor", {}).get("verdict"),
                    "constructive_weeks": syn.get("display", {}).get("constructive_weeks"),
                    "move_range": syn.get("display", {}).get("move_range_label"),
                }
            )
        except Exception as exc:
            rows.append({"ticker": sym, "source_status": "error", "error": str(exc)})

    return {
        "universe": universe_key,
        "ticker_count": len(rows),
        "tickers": rows,
        "safe": safe,
        "research_only": True,
        "generated_at": _now(),
        "next_command": f"python main.py analyst-synthesis --universe {universe_key}",
    }
