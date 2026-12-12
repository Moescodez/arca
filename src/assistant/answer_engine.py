"""Phase 9 — rules-only answer engine over local artifacts."""

from __future__ import annotations

from typing import List, Optional

from src.ai.provider_registry import is_llm_enabled
from src.assistant.assistant_schemas import AssistantAnswer, SourceChunk
from src.assistant.query_router import route_query
from src.assistant.retriever import detect_tickers, retrieve
from src.research.board_sync import board_health, ensure_ticker_board_record
from src.research.ticker_data import load_artifact, resolve_universe_tickers, source_status_for_artifact


def ask(
    question: str,
    *,
    ticker: Optional[str] = None,
    mode: str = "rules-only",
) -> AssistantAnswer:
    if mode in ("llm", "LLM") and not is_llm_enabled():
        return AssistantAnswer(
            question=question,
            direct_answer="LLM_DISABLED_RULES_ONLY_AVAILABLE",
            mode="rules_only",
            suggested_commands=[
                "python main.py ai-status",
                f'python main.py thesis-assistant ask "{question}" --mode rules-only',
            ],
            manual_review_required=True,
        )

    route, _ = route_query(question)
    tickers = detect_tickers(question, hint=ticker)
    chunks = retrieve(question, ticker=ticker or (tickers[0] if tickers else None))
    missing: List[str] = []
    stale: List[str] = []
    views = {}
    cmds: List[str] = []
    manual = False

    if route == "thesis":
        sym = tickers[0] if tickers else (ticker or "TICKER")
        ai = load_artifact(sym, "ai_thesis.json") or load_artifact(sym, "ai_research_brief.json")
        if not ai:
            missing.append(f"{sym}: ai_thesis.json missing")
            manual = True
            answer = f"No AI thesis artifact for {sym}. Run evidence packet refresh first."
        else:
            answer = str(ai.get("ai_research_brief") or ai.get("summary") or "Thesis summary unavailable in artifact.")
            views["AI Thesis"] = answer[:500]
            if ai.get("bullish_thesis"):
                views["Bull case"] = str(ai.get("bullish_thesis"))[:300]
            if ai.get("bearish_thesis"):
                views["Bear case"] = str(ai.get("bearish_thesis"))[:300]
        cmds.append(f"python main.py ai-evidence-packet --ticker {sym} --save")
        cmds.append(f"python main.py ai-thesis-refresh --ticker {sym}")

    elif route == "blocked":
        sym = tickers[0] if tickers else (ticker or "TICKER")
        from src.research.gate_explain import explain_gate

        ge = explain_gate(sym, profile="strict")
        status = ge.get("final_status") or "Manual Review Required"
        failed = ge.get("failed_gates") or []
        missing_g = ge.get("missing_data_gates") or []
        top = ge.get("top_blocker")
        if status == "Data Missing / Not Evaluated":
            answer = (
                f"{sym} is **Data Missing / Not Evaluated** — not the same as a rejected setup. "
                f"Missing: {'; '.join(missing_g[:4]) or 'board artifacts'}. "
                f"{ge.get('next_action')}"
            )
            manual = True
        elif not failed and not top:
            answer = f"No explicit strategy blockers for {sym}. Status: {status}. Manual review still required."
            manual = True
        else:
            answer = (
                f"{sym} status: {status}. Top blocker: {top or 'none'}. "
                f"Failed gates: {'; '.join(failed[:5]) or 'none'}. "
                f"{ge.get('next_action')}"
            )
        views["Gate Explanation"] = status
        views["Top blocker"] = str(top or "—")
        cmds.append(ge.get("exact_review_command") or f"python main.py gate-explain --ticker {sym}")
        cmds.append(ge.get("exact_refresh_command") or f"python main.py ticker-refresh --ticker {sym} --safe")

    elif route == "strictness":
        from src.research.strategy_calibration import run_strategy_calibration

        cal = run_strategy_calibration(tickers=["AMD", "PLTR"], save_report=False)
        verdict = cal.get("bottleneck_verdict") or "Run strategy-calibration for full comparison."
        strict = (cal.get("profile_summaries") or {}).get("strict", {}).get("counts", {})
        balanced = (cal.get("profile_summaries") or {}).get("balanced", {}).get("counts", {})
        answer = (
            f"Strictness calibration (sample): {verdict} "
            f"Strict profile — Research: {strict.get('research_candidates', 0)}, "
            f"Watchlist: {strict.get('watchlist_candidates', 0)}, "
            f"Blocked: {strict.get('blocked', 0)}, Data Missing: {strict.get('data_missing', 0)}. "
            f"Balanced adds Watchlist visibility without lowering Research Candidate gates."
        )
        views["Bottleneck"] = verdict
        cmds.append("python main.py strategy-calibration --watchlist core --save-report")

    elif route == "data_bottleneck":
        from src.research.gate_explain import build_gate_summary_for_tickers

        syms = tickers or resolve_universe_tickers("core_watchlist")
        gs = build_gate_summary_for_tickers(syms[:12])
        answer = (
            f"{gs.get('bottleneck_verdict')} "
            f"Data Missing: {gs.get('counts', {}).get('data_missing', 0)} · "
            f"Blocked: {gs.get('counts', {}).get('blocked', 0)}. "
            "Missing data tickers are not promoted — refresh artifacts first."
        )
        views["Gate summary"] = str(gs.get("top_blockers") or [])[:200]
        cmds.append(gs.get("gate_explain_command") or "python main.py gate-explain --watchlist core")

    elif route == "gate_summary":
        from src.research.gate_explain import build_gate_summary_for_tickers

        syms = tickers or resolve_universe_tickers("core_watchlist")
        gs = build_gate_summary_for_tickers(syms[:15])
        tops = gs.get("top_blockers") or []
        if tops:
            answer = "Top recurring blockers: " + "; ".join(f"{t['blocker']} ({t['count']})" for t in tops[:3])
        else:
            answer = "No recurring blockers in sample — run gate-explain on your watchlist."
            manual = True
        views["Counts"] = str(gs.get("counts") or {})
        cmds.append("python main.py gate-explain --watchlist core --save-report")

    elif route == "risk":
        sym = tickers[0] if tickers else (ticker or "TICKER")
        risk = load_artifact(sym, "risk_plan.json")
        if not risk:
            missing.append(f"{sym}: risk_plan.json missing")
            manual = True
            answer = f"Risk plan not loaded for {sym}."
        else:
            answer = (
                f"Risk plan for {sym}: label={risk.get('risk_label') or 'unknown'}, "
                f"invalidation={risk.get('invalidation') or 'unknown'}, "
                f"target={risk.get('target') or 'unknown'}, R/R={risk.get('estimated_rr') or 'unknown'}."
            )
            views["Risk Plan"] = answer
        cmds.append(f"python main.py build-risk-plan --ticker {sym} --latest")

    elif route == "options":
        syms = tickers or resolve_universe_tickers("core_watchlist")
        candidates = []
        for sym in syms[:10]:
            opt = load_artifact(sym, "options_research.json")
            if opt and source_status_for_artifact(opt) != "missing":
                candidates.append(f"{sym} ({opt.get('strategy_label') or 'research'})")
        if not candidates:
            answer = "No options research artifacts found for queried tickers."
            missing.append("options_research.json across watchlist")
            manual = True
        else:
            answer = "Options research candidates: " + ", ".join(candidates)
        cmds.append("python main.py options-universe-scan --universe core_watchlist --safe")

    elif route == "confluence":
        if len(tickers) >= 2:
            parts = []
            for sym in tickers[:4]:
                c = load_artifact(sym, "confluence.json") or {}
                parts.append(f"{sym}: score={c.get('confluence_score') or 'unknown'}, label={c.get('confluence_label') or 'unknown'}")
            answer = "Confluence comparison — " + " | ".join(parts)
        else:
            sym = tickers[0] if tickers else (ticker or "TICKER")
            c = load_artifact(sym, "confluence.json") or {}
            answer = f"{sym} confluence: {c.get('confluence_score') or 'unknown'} — {c.get('confluence_label') or 'unknown'}"
            if not c:
                missing.append(f"{sym}: confluence.json missing")
                manual = True
        cmds.append(f"python main.py confluence-report --tickers {' '.join(tickers[:4] or ['AMD', 'PLTR'])}")

    elif route == "stale_news":
        syms = tickers or resolve_universe_tickers("core_watchlist")
        stale_syms = []
        for sym in syms:
            news = load_artifact(sym, "news.json")
            if not news or source_status_for_artifact(news) == "missing":
                stale_syms.append(sym)
            elif not (news.get("items") or []):
                stale_syms.append(sym)
        answer = "Tickers with missing/stale news: " + (", ".join(stale_syms) if stale_syms else "none detected in sample")
        cmds.append("python main.py news-impact-report --ticker AMD")

    elif route == "market_pulse":
        from src.research.market_pulse import format_market_pulse_console, is_market_pulse_fresh, load_latest_market_pulse

        pulse = load_latest_market_pulse()
        if not is_market_pulse_fresh(pulse):
            answer = (
                "I need a fresh market-pulse run before giving a clean market read. "
                "Run market-pulse --save to refresh rules-only context."
            )
            missing.append("market_pulse/latest.json stale or missing")
            manual = True
            cmds.append("python main.py market-pulse --save")
        else:
            mood = pulse.get("market_mood") or "Mixed"
            risk = pulse.get("risk_mode") or "Not Clean"
            final = pulse.get("final_label") or "Keep Watching"
            watch = pulse.get("what_to_watch") or []
            answer = (
                f"Market mood (rules-only, research context): {mood}. "
                f"Risk mode: {risk}. Read: {final}."
            )
            if watch:
                answer += " Watch: " + "; ".join(watch[:3]) + "."
            views["Market Pulse"] = format_market_pulse_console(pulse)[:400]
        cmds.append("python main.py market-pulse --save")
        cmds.append("Open /research/market-pulse for full dashboard view.")

    elif route == "edge_review":
        from src.research.edge_dashboard import run_edge_dashboard

        dash = run_edge_dashboard(safe=True)
        worth = dash.get("today_review_list") or []
        if not worth:
            answer = (
                "No tickers are in the worth-reviewing bucket today. "
                "This may mean data is missing or gates are blocking promotion — not necessarily that the system is too strict. "
                "Run edge-dashboard and populate-workspace to refresh artifacts."
            )
            manual = True
        else:
            names = ", ".join(
                f"{r['ticker']} (conf {r.get('confidence_score')}, {r.get('status')})" for r in worth[:5]
            )
            answer = f"Worth reviewing today (research-only): {names}. Manual review required."
        views["Edge narrative"] = dash.get("narrative") or ""
        cmds.extend(["python main.py edge-dashboard", "python main.py edge-scan --all-universes"])

    elif route == "edge_strictness":
        from src.research.edge_scan import run_edge_scan

        scan = run_edge_scan(all_universes=True)
        blocked = (scan.get("bucket_keys") or {}).get("blocked_missing_data") or []
        waiting = (scan.get("bucket_keys") or {}).get("watchlist_waiting") or []
        answer = (
            f"Blocked/missing: {len(blocked)} tickers · waiting for confirmation: {len(waiting)}. "
            "Missing data is separated from rejected setups. "
            "If most blockers cite missing desks, run populate-workspace — not a global gate loosening issue."
        )
        manual = bool(blocked)
        cmds.extend(["python main.py freshness --watchlist", "python main.py populate-workspace --watchlist --safe --fast"])

    elif route == "edge_sandbox":
        from src.research.edge_scan import run_edge_scan

        scan = run_edge_scan(universe="volatility_sandbox")
        sandbox = (scan.get("bucket_keys") or {}).get("volatility_sandbox_only") or []
        if not sandbox:
            answer = "No volatility sandbox study candidates with current artifacts."
            manual = True
        else:
            parts = [
                f"{r['ticker']} ({r.get('status')}) — backtest: {r.get('backtest_confidence')}"
                for r in sandbox[:6]
            ]
            answer = (
                "Sandbox names are study-only — cannot appear as Core Research Candidate. "
                + "; ".join(parts)
            )
        cmds.append("python main.py edge-scan --universe volatility_sandbox")

    elif route == "edge_backtest":
        from src.research.backtest_confidence import run_backtest_confidence

        bt = run_backtest_confidence(universe="active_trading", safe=True)
        ranked = sorted(
            bt.get("rows") or [],
            key=lambda r: int(r.get("sample_size") or 0),
            reverse=True,
        )
        if not ranked:
            answer = "No backtest confidence rows — refresh pattern backtests first."
            manual = True
        else:
            top = ranked[0]
            answer = (
                f"Best backtest confidence (observed tendency, requires validation): "
                f"{top.get('ticker')} n={top.get('sample_size')} · {top.get('confidence_label')} · "
                f"{top.get('dependability_label')}."
            )
        cmds.append("python main.py backtest-confidence --universe active_trading")

    elif route == "live_readiness":
        from src.research.live_readiness import run_live_readiness

        sym = None
        for token in question.upper().split():
            if len(token) <= 5 and token.isalpha() and token not in ("IS", "THIS", "WHAT", "LIVE", "READY", "THE"):
                sym = token
                break
        payload = run_live_readiness(
            ticker=sym,
            universe="active_trading" if not sym else None,
            safe=True,
        )
        rows = payload.get("rows") or []
        if not rows:
            answer = "No canonical reliability rows are available. Run the ticker reliability audit first."
            manual = True
        elif sym and len(rows) == 1:
            row = rows[0]
            missing = row.get("missing_before_live") or []
            answer = (
                f"{sym} canonical research reliability: "
                f"{row.get('canonical_reliability_status')} — {row.get('user_label')}. "
                f"Verified gates {row.get('gates_passed_count')}/{row.get('gates_total')} with no live authority."
            )
            if missing:
                answer += " Blockers: " + "; ".join(missing[:5]) + "."
            manual = True
        else:
            ready = [r for r in rows if r.get("canonical_reliability_status") == "EVAL_READY"]
            not_ready = [r for r in rows if r.get("status") == "NOT_READY"]
            answer = (
                f"Canonical reliability scan: {len(ready)} EVAL_READY research-evidence result(s), "
                f"{len(not_ready)} without software-granted authority. The legacy live-ready label is retired."
            )
            if not_ready:
                sample = not_ready[0]
                answer += f" Example gap: {sample.get('ticker')} — {', '.join((sample.get('missing_before_live') or [])[:3])}."
            manual = True
        cmds.append(
            f"python main.py reliability-audit --ticker {sym}" if sym else "python main.py live-readiness --universe active_trading"
        )

    elif route == "edge_avoid":
        from src.research.edge_scan import run_edge_scan

        scan = run_edge_scan(all_universes=True)
        blocked = (scan.get("bucket_keys") or {}).get("blocked_missing_data") or []
        sandbox = (scan.get("bucket_keys") or {}).get("volatility_sandbox_only") or []
        avoid = blocked[:4] + [r for r in sandbox if "insufficient" in str(r.get("backtest_confidence", "")).lower()][:2]
        if not avoid:
            answer = "No explicit avoid list — check blocked bucket after edge-scan."
        else:
            answer = "Research caution today: " + ", ".join(
                f"{r['ticker']} ({r.get('top_blocker') or r.get('status')})" for r in avoid[:6]
            )
        manual = True
        cmds.append("python main.py edge-dashboard")

    elif route == "review_next":
        health = board_health()
        missing_exports = [r["ticker"] for r in health.get("tickers", []) if r.get("status") == "artifacts_only"]
        answer = "Review synthesized-only tickers first, then run board-sync and daily-report."
        if missing_exports:
            answer += " Priority: " + ", ".join(missing_exports[:5])
        cmds.extend(
            [
                "python main.py board-health",
                "python main.py supervisor-daily --safe",
                "python main.py daily-report",
            ]
        )
        manual = True

    elif route == "watchlist_blockers":
        blockers = []
        for sym in resolve_universe_tickers("core_watchlist"):
            rec = ensure_ticker_board_record(sym)
            if rec.get("watch_reason") or rec.get("data_status") in ("WARNING", "MISSING_DATA"):
                blockers.append(f"{sym}: {rec.get('watch_reason') or rec.get('data_status')}")
        answer = "Watchlist blockers/warnings: " + ("; ".join(blockers[:8]) if blockers else "none flagged")
        manual = bool(blockers)

    elif route == "chart_timeframe":
        sym = tickers[0] if tickers else (ticker or "AMD")
        import re as _re

        tf_match = _re.search(r"\b(1m|5m|15m|30m|1h|4h|1d|1w|1m_tf|1mo)\b", question.lower())
        tf = (tf_match.group(1).upper() if tf_match else "1D").replace("1MO", "1M")
        tech = load_artifact(sym, "technicals_by_timeframe.json") or {}
        block = (tech.get("timeframes") or {}).get(tf) or {}
        if not block:
            missing.append(f"{sym}: technicals_by_timeframe.json missing for {tf}")
            manual = True
            answer = f"No local {tf} technical artifact for {sym}. Run chart-refresh and technicals-refresh."
        else:
            answer = (
                f"{sym} {tf} structure: {block.get('structure_label') or block.get('status')}; "
                f"price={block.get('price')}; chart_status={block.get('chart_status')}."
            )
            views["Technical View"] = answer
        cmds.append(f"python main.py chart-refresh --ticker {sym} --timeframe {tf}")
        cmds.append(f"python main.py technicals-refresh --ticker {sym} --timeframe {tf}")

    elif route == "strongest_timeframe":
        sym = tickers[0] if tickers else (ticker or "AMD")
        tech = load_artifact(sym, "technicals_by_timeframe.json") or {}
        strongest = tech.get("strongest_timeframe")
        if not strongest:
            missing.append(f"{sym}: technicals_by_timeframe.json missing")
            manual = True
            answer = f"Strongest timeframe unknown for {sym} — refresh multi-timeframe technicals."
        else:
            block = (tech.get("timeframes") or {}).get(strongest) or {}
            answer = f"Strongest technical timeframe for {sym}: {strongest} ({block.get('structure_label') or 'structure pending'})."
        cmds.append(f"python main.py technicals-refresh --ticker {sym} --all-timeframes")

    elif route == "patterns":
        sym = tickers[0] if tickers else (ticker or "AMD")
        pat = load_artifact(sym, "patterns_by_timeframe.json") or {}
        patterns = pat.get("patterns") or []
        if not patterns:
            answer = f"No pattern candidates stored for {sym}. Run pattern-scan after chart-refresh."
            missing.append(f"{sym}: patterns_by_timeframe.json empty")
            manual = True
        else:
            names = [f"{p.get('pattern_name')} ({p.get('timeframe')})" for p in patterns[:5]]
            answer = f"{sym} pattern candidates: " + ", ".join(names)
        cmds.append(f"python main.py pattern-scan --ticker {sym} --timeframe 1D")
        cmds.append(f"python main.py pattern-qa --ticker {sym}")

    elif route == "pattern_qa":
        sym = tickers[0] if tickers else (ticker or "AMD")
        from src.research.pattern_qa import run_pattern_qa

        qa = run_pattern_qa(sym)
        answer = f"Pattern QA for {sym}: {qa.get('result')} — {len(qa.get('errors') or [])} errors, {len(qa.get('warnings') or [])} warnings."
        if qa.get("errors"):
            answer += " " + "; ".join(qa["errors"][:3])
        manual = qa.get("result") == "FAIL"
        cmds.append(f"python main.py pattern-qa --ticker {sym}")

    elif route == "chart_compare":
        sym = tickers[0] if tickers else (ticker or "AMD")
        tech = load_artifact(sym, "technicals_by_timeframe.json") or {}
        d = (tech.get("timeframes") or {}).get("1D") or {}
        w = (tech.get("timeframes") or {}).get("1W") or {}
        answer = (
            f"{sym} structure compare — 1D: {d.get('structure_label') or d.get('status') or 'missing'}; "
            f"1W: {w.get('structure_label') or w.get('status') or 'missing'}."
        )
        if not d or not w:
            missing.append(f"{sym}: missing 1D or 1W technicals")
            manual = True
        cmds.append(f"python main.py technicals-refresh --ticker {sym} --timeframes 1D 1W")

    else:
        if chunks:
            top = chunks[0]
            answer = f"Based on local artifacts ({top.section} / {top.field_path}): {top.summary}"
        else:
            answer = "No matching local evidence found. Refresh ticker artifacts or specify --ticker."
            manual = True
        if tickers:
            cmds.append(f"python main.py ticker-refresh --ticker {tickers[0]} --safe")

    for c in chunks:
        if c.freshness == "missing":
            stale.append(f"{c.ticker}: {c.artifact_path}")

    if not chunks and not missing:
        missing.append("No retrieved evidence chunks")

    return AssistantAnswer(
        question=question,
        direct_answer=answer,
        evidence=chunks,
        missing_data=missing,
        stale_data=stale,
        suggested_commands=cmds[:6],
        mode="rules_only",
        manual_review_required=manual,
        views=views,
    )


def sources_for_ticker(ticker: str) -> List[SourceChunk]:
    from src.assistant.local_index import index_ticker

    return index_ticker(ticker.upper())
