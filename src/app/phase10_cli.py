"""Phase 10 — CLI handlers for multi-timeframe charts and pattern QA."""

from __future__ import annotations

import json
import sys
from typing import List, Optional


def _arg_value(flag: str) -> Optional[str]:
    if flag in sys.argv:
        i = sys.argv.index(flag)
        if i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def _values_after(flag: str) -> List[str]:
    if flag not in sys.argv:
        return []
    i = sys.argv.index(flag)
    out = []
    for tok in sys.argv[i + 1 :]:
        if tok.startswith("-"):
            break
        out.append(tok)
    return out


def run_chart_timeframes_cmd():
    from src.research.timeframes import list_timeframes

    print(json.dumps({"timeframes": list_timeframes(), "research_only": True}, indent=2))


def run_chart_refresh_cmd():
    from src.research.chart_timeframe_loader import load_chart_timeframe, refresh_timeframes

    sym = (_arg_value("--ticker") or "AMD").upper()
    safe = "--safe" in sys.argv or True
    if "--all-timeframes" in sys.argv:
        result = refresh_timeframes(sym, all_timeframes=True, safe=safe)
        print(json.dumps(result, indent=2))
        return
    tfs = _values_after("--timeframes")
    if tfs:
        result = refresh_timeframes(sym, timeframes=tfs, safe=safe)
        print(json.dumps(result, indent=2))
        return
    tf = _arg_value("--timeframe") or "1D"
    _, meta = load_chart_timeframe(sym, tf, safe=safe, refresh=not safe, persist=True)
    print(json.dumps(meta, indent=2))


def run_chart_status_cmd():
    from src.research.chart_cache import chart_status_summary

    sym = (_arg_value("--ticker") or "AMD").upper()
    print(json.dumps(chart_status_summary(sym), indent=2))


def run_chart_export_cmd():
    from src.research.chart_cache import load_chart_artifact

    sym = (_arg_value("--ticker") or "AMD").upper()
    tf = _arg_value("--timeframe") or "1D"
    art = load_chart_artifact(sym, tf)
    if not art:
        print(json.dumps({"ticker": sym, "timeframe": tf, "status": "missing"}, indent=2))
        return
    print(json.dumps(art, indent=2))


def run_technicals_refresh_cmd():
    from src.research.technicals_by_timeframe import refresh_technicals

    sym = (_arg_value("--ticker") or "AMD").upper()
    safe = "--safe" in sys.argv or True
    if "--all-timeframes" in sys.argv:
        print(json.dumps(refresh_technicals(sym, all_timeframes=True, safe=safe), indent=2))
        return
    tf = _arg_value("--timeframe") or "1D"
    print(json.dumps(refresh_technicals(sym, timeframe=tf, safe=safe), indent=2))


def run_technicals_status_cmd():
    from src.research.technicals_by_timeframe import technicals_status

    sym = (_arg_value("--ticker") or "AMD").upper()
    print(json.dumps(technicals_status(sym), indent=2))


def run_pattern_scan_cmd():
    from src.research.pattern_engine import scan_patterns

    sym = (_arg_value("--ticker") or "AMD").upper()
    safe = "--safe" in sys.argv or True
    if "--all-timeframes" in sys.argv:
        print(json.dumps(scan_patterns(sym, all_timeframes=True, safe=safe), indent=2))
        return
    tf = _arg_value("--timeframe") or "1D"
    print(json.dumps(scan_patterns(sym, timeframe=tf, safe=safe), indent=2))


def run_pattern_status_cmd():
    from src.research.pattern_engine import pattern_status

    sym = (_arg_value("--ticker") or "AMD").upper()
    print(json.dumps(pattern_status(sym), indent=2))


def run_pattern_report_cmd():
    from src.research.pattern_engine import pattern_status, scan_patterns

    sym = (_arg_value("--ticker") or "AMD").upper()
    data = scan_patterns(sym, all_timeframes=False, timeframe=_arg_value("--timeframe") or "1D", safe=True)
    status = pattern_status(sym)
    print(json.dumps({"status": status, "scan": data}, indent=2))


def run_pattern_qa_cmd():
    from src.research.pattern_qa import run_pattern_qa

    sym = (_arg_value("--ticker") or "AMD").upper()
    tf = _arg_value("--timeframe")
    print(json.dumps(run_pattern_qa(sym, timeframe=tf), indent=2))


def run_ai_chart_review_cmd():
    from src.ai.chart_reviewer import review_chart_llm, review_chart_rules_only

    sym = (_arg_value("--ticker") or "AMD").upper()
    mode = (_arg_value("--mode") or "rules-only").lower()
    if mode == "llm":
        print(json.dumps(review_chart_llm(sym), indent=2))
    else:
        print(json.dumps(review_chart_rules_only(sym), indent=2))


def run_ai_chart_loop_cmd():
    from src.ai.chart_reviewer import run_chart_loop

    sym = (_arg_value("--ticker") or "AMD").upper()
    mode = (_arg_value("--mode") or "rules-only").lower()
    safe = "--safe" in sys.argv or True
    max_iter = int(_arg_value("--max-iterations") or "1")
    tfs = _values_after("--timeframes") or ["1D"]
    print(json.dumps(run_chart_loop(sym, mode=mode, max_iterations=max_iter, safe=safe, timeframes=tfs), indent=2))


def run_phase10_report_cmd():
    from src.app.phase10_report import write_phase10_report

    paths = write_phase10_report()
    print(json.dumps(paths, indent=2))
