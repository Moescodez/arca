"""TERMINAL-8 — AI CLI command handlers."""

from __future__ import annotations

import json
import sys
from typing import List, Optional


def _parse_ticker() -> str:
    argv = sys.argv
    if "--ticker" in argv:
        idx = argv.index("--ticker")
        if idx + 1 < len(argv):
            return argv[idx + 1].upper()
    return "AMD"


def _parse_mode(default: str = "auto") -> str:
    argv = sys.argv
    if "--mode" in argv:
        idx = argv.index("--mode")
        if idx + 1 < len(argv):
            return argv[idx + 1]
    return default


def _parse_tickers(default: Optional[List[str]] = None) -> List[str]:
    argv = sys.argv
    if "--tickers" in argv:
        idx = argv.index("--tickers")
        out = []
        for arg in argv[idx + 1 :]:
            if arg.startswith("-"):
                break
            out.append(arg.upper())
        if out:
            return out
    return default or ["PLTR", "AMD", "NVDA", "META", "TSLA"]


def run_ai_status_cmd():
    from src.ai.provider_registry import get_provider_status

    print(json.dumps(get_provider_status(), indent=2))


def run_ai_provider_health_cmd():
    from src.ai.llm_health import run_provider_health

    p = run_provider_health()
    print(f"\n🤖 AI PROVIDER — {p.get('health_label')}")
    print(f"  LLM enabled: {p.get('llm_enabled')}")
    print(f"  Status: {p.get('status')}")
    for b in p.get("blockers") or []:
        print(f"  • {b}")


def run_ai_evidence_packet_cmd():
    from src.ai.evidence_compiler import compile_evidence_packet, save_evidence_packet

    sym = _parse_ticker()
    packet = compile_evidence_packet(sym)
    if "--save" in sys.argv:
        path = save_evidence_packet(sym, packet)
        print(f"✅ Saved: {path}")
    print(json.dumps(packet, indent=2, default=str)[:4000])


def run_ai_research_brief_cmd():
    from src.ai.pipeline import run_ai_research_brief

    sym = _parse_ticker()
    mode = _parse_mode("auto")
    brief = run_ai_research_brief(sym, mode=mode)
    print(f"\n📋 AI Research Brief — {sym} [{brief.get('mode')}]")
    print(f"  Confidence: {brief.get('confidence_label')}")
    print(f"  Summary: {(brief.get('summary') or '')[:300]}")
    print(json.dumps(brief, indent=2, default=str)[:2500])


def run_ai_thesis_refresh_cmd():
    from src.ai.pipeline import run_ai_thesis_refresh

    sym = _parse_ticker()
    mode = _parse_mode("auto")
    thesis = run_ai_thesis_refresh(sym, mode=mode)
    print(f"✅ AI thesis refreshed for {sym} — mode={thesis.get('mode')}")


def run_ai_freshness_check_cmd():
    from src.ai.pipeline import run_ai_freshness_check

    sym = _parse_ticker()
    r = run_ai_freshness_check(sym)
    print(f"\n🕐 AI FRESHNESS — {sym}: {r.get('freshness_label')}")
    if r.get("missing_core"):
        print(f"  Missing: {', '.join(r['missing_core'])}")
    if r.get("stale_sections"):
        print(f"  Stale: {', '.join(r['stale_sections'])}")


def run_ai_verify_output_cmd():
    from src.ai.pipeline import run_ai_verify_output

    sym = _parse_ticker()
    r = run_ai_verify_output(sym)
    print(f"\n✅ VERIFY — {sym}: {r.get('verification_status')}")
    for c in r.get("checks") or []:
        print(f"  [{c.get('status')}] {c.get('check')}")


def run_ai_guardrail_check_cmd():
    run_ai_verify_output_cmd()


def run_ai_batch_review_cmd():
    from src.ai.pipeline import run_ai_batch_review

    tickers = _parse_tickers()
    mode = _parse_mode("rules-only")
    safe = "--unsafe" not in sys.argv
    r = run_ai_batch_review(tickers, mode=mode, safe=safe)
    print(f"\n📦 BATCH REVIEW — {len(r.get('tickers') or [])} tickers ({mode})")
    for row in r.get("tickers") or []:
        print(f"  {row.get('ticker')}: {row.get('status')} {row.get('label') or row.get('error') or ''}")


def run_ai_cost_report_cmd():
    from src.ai.llm_cost_control import cost_report

    print(json.dumps(cost_report(), indent=2))


def run_ai_cache_clear_cmd():
    from src.ai.llm_cache import clear_cache

    sym = _parse_ticker()
    n = clear_cache(sym)
    print(f"✅ Cleared {n} cache entries for {sym}")


def run_ai_cache_status_cmd():
    from src.ai.llm_cache import cache_status

    sym = _parse_ticker() if "--ticker" in sys.argv else None
    print(json.dumps(cache_status(sym), indent=2))


def run_ai_news_brief_cmd():
    from src.ai.pipeline import run_ai_news_brief

    sym = _parse_ticker()
    mode = _parse_mode("auto")
    r = run_ai_news_brief(sym, mode=mode)
    print(json.dumps(r, indent=2, default=str)[:2000])


def run_ai_options_review_cmd():
    from src.ai.pipeline import run_ai_options_review

    sym = _parse_ticker()
    r = run_ai_options_review(sym)
    print(json.dumps(r, indent=2, default=str)[:2000])


def run_ai_confluence_explain_cmd():
    from src.ai.pipeline import run_ai_confluence_explain

    sym = _parse_ticker()
    r = run_ai_confluence_explain(sym)
    print(json.dumps(r, indent=2, default=str)[:2000])


def run_supervisor_ai_status_cmd():
    from src.supervisor.ai_status import format_supervisor_ai_console, run_supervisor_ai_status

    print(format_supervisor_ai_console(run_supervisor_ai_status()))


def run_supervisor_ai_review_cmd():
    from src.supervisor.ai_status import format_supervisor_ai_console, run_supervisor_ai_review

    payload = run_supervisor_ai_review(latest="--latest" in sys.argv or True)
    print(format_supervisor_ai_console(payload))
    print(json.dumps(payload, indent=2, default=str)[:1500])
