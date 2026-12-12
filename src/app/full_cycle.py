"""
FULL-CYCLE1 — End-to-end research pipeline validation and integration.

Unified: datafill → TV mirror → scan → risk plans → company research → AI eval
→ evidence gates → Top 5 → dashboard audit → status reports.

Research-only. Does not weaken gates or invent data.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"

DEFAULT_TICKERS = [
    "AMD", "NVDA", "PLTR", "UNH", "COIN", "TSLA", "META", "NEM",
    "MSFT", "AMZN", "GOOGL", "ORCL", "AVGO",
]

_FORBIDDEN_OUTPUT = ("buy now", "sell now", "take trade", "trade now", "auto trade")


def _parse_tickers(argv: List[str]) -> List[str]:
    if "--tickers" in argv:
        idx = argv.index("--tickers")
        tickers: List[str] = []
        for arg in argv[idx + 1 :]:
            if arg.startswith("-"):
                break
            if arg.strip():
                tickers.append(arg.upper())
        if tickers:
            return tickers
    return list(DEFAULT_TICKERS)


def _parse_top_n(argv: List[str]) -> int:
    if "--top" in argv:
        idx = argv.index("--top")
        if idx + 1 < len(argv):
            try:
                return max(1, int(argv[idx + 1]))
            except ValueError:
                pass
    return 5


def _new_cycle_id() -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return f"full_cycle_{ts}"


def _record_fingerprint(records: List[Dict[str, Any]], cycle_id: str) -> str:
    tickers = sorted(str(r.get("ticker") or "").upper() for r in records if r.get("ticker"))
    blob = json.dumps({"cycle_id": cycle_id, "tickers": tickers}, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def _assert_research_language(text: str) -> None:
    lower = (text or "").lower()
    for token in _FORBIDDEN_OUTPUT:
        if token in lower:
            raise ValueError(f"Pipeline output must stay research-only — found '{token}'")


def _write_full_cycle_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    cycle_id = payload.get("full_cycle_id") or "full_cycle"
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"full_cycle_run_{ts}.json"
    md_path = REPORTS / f"full_cycle_run_{ts}.md"
    legacy_json = REPORTS / f"{cycle_id}_{ts}.json"
    legacy_md = REPORTS / f"{cycle_id}_{ts}.md"
    latest_path = REPORTS / "full_cycle_latest.json"

    body = json.dumps(payload, indent=2, default=str)
    json_path.write_text(body, encoding="utf-8")
    legacy_json.write_text(body, encoding="utf-8")
    latest_path.write_text(body, encoding="utf-8")

    lines = [
        f"# FULL-CYCLE1 Run — {cycle_id}",
        "",
        f"**Generated:** {payload.get('generated_at')}",
        f"**Status:** {payload.get('pipeline_status')}",
        f"**Tickers:** {', '.join(payload.get('tickers') or [])}",
        f"**Record fingerprint:** {payload.get('record_fingerprint')}",
        "",
        "## Summary",
        "",
        f"- Steps completed: {payload.get('steps_completed', 0)}",
        f"- Failed steps: {payload.get('steps_failed', 0)}",
        f"- Warnings: {payload.get('steps_warned', 0)}",
        "",
        "## Data coverage",
        "",
        json.dumps(payload.get("data_coverage_status") or {}, indent=2),
        "",
        "## Risk plan status",
        "",
        json.dumps(payload.get("risk_plan_status") or {}, indent=2),
        "",
        "## AI evaluation status",
        "",
        json.dumps(payload.get("ai_evaluation_status") or {}, indent=2),
        "",
        "## Top 5 status",
        "",
        json.dumps(payload.get("top5_status") or {}, indent=2),
        "",
        "## Blocked candidates",
        "",
    ]
    for row in (payload.get("blocked_summary") or [])[:10]:
        lines.append(f"- {row.get('ticker')}: {', '.join(row.get('block_reasons') or [])}")
    lines.extend(["", "## Dashboard readiness", "", str(payload.get("dashboard_readiness"))])
    lines.extend(["", "## Next fixes", ""])
    for fix in payload.get("next_fixes") or []:
        lines.append(f"- {fix}")
    lines.extend(["", "## Steps", ""])
    for step in payload.get("steps") or []:
        lines.append(f"- {step.get('step')}: {step.get('status')} {step.get('detail') or step.get('error') or ''}".rstrip())
    lines.extend(["", "## Artifacts", ""])
    for key, path in (payload.get("artifacts") or {}).items():
        lines.append(f"- **{key}:** {path or '—'}")
    if payload.get("top5_summary"):
        lines.extend(["", "## Top 5", ""])
        for row in payload["top5_summary"]:
            lines.append(
                f"- #{row.get('rank')} {row.get('ticker')} — score {row.get('rank_score')} "
                f"(blocks: {', '.join(row.get('hard_blocks') or []) or 'none'})"
            )
    lines.extend(["", "*Research only — not financial advice. No automatic execution.*", ""])
    md_text = "\n".join(lines)
    md_path.write_text(md_text, encoding="utf-8")
    legacy_md.write_text(md_text, encoding="utf-8")
    return {
        "json": str(json_path),
        "markdown": str(md_path),
        "latest": str(latest_path),
        "legacy_json": str(legacy_json),
        "legacy_md": str(legacy_md),
    }


def run_full_cycle(argv: Optional[List[str]] = None) -> Dict[str, Any]:
    argv = argv or sys.argv
    tickers = _parse_tickers(argv)
    fast = "--fast" in argv
    no_news = "--no-news" in argv
    dry_run = "--dry-run" in argv
    safe = "--unsafe" not in argv
    skip_datafill = "--skip-datafill" in argv
    skip_tv = "--skip-tv" in argv
    skip_research = "--skip-research" in argv
    top_n = _parse_top_n(argv)
    cycle_id = _new_cycle_id()

    result: Dict[str, Any] = {
        "title": "FULL-CYCLE1 Run Report",
        "full_cycle_id": cycle_id,
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": tickers,
        "flags": {
            "fast": fast,
            "no_news": no_news,
            "dry_run": dry_run,
            "safe": safe,
            "skip_datafill": skip_datafill,
            "skip_tv": skip_tv,
            "skip_research": skip_research,
        },
        "steps": [],
        "artifacts": {},
        "pipeline_status": "FAIL",
        "record_fingerprint": None,
        "top5_summary": [],
        "blocked_summary": [],
        "data_coverage_status": {},
        "risk_plan_status": {},
        "ai_evaluation_status": {},
        "top5_status": {},
        "dashboard_readiness": None,
        "next_fixes": [],
    }

    def _step(name: str, status: str, **extra) -> None:
        result["steps"].append({"step": name, "status": status, **extra})

    def _count_steps() -> None:
        steps = result["steps"]
        result["steps_completed"] = len([s for s in steps if s.get("status") == "ok"])
        result["steps_failed"] = len([s for s in steps if s.get("status") == "error"])
        result["steps_warned"] = len([s for s in steps if s.get("status") in ("warn", "fail")])

    fatal = False

    # 1 system-check --quick
    try:
        from src.app.system_health import run_system_check

        health = run_system_check(
            quick=True,
            live_data_probe=False,
            live_scan_smoke=False,
            run_unit_tests=False,
        )
        result["system_check"] = health.get("overall_status")
        _step("system-check", "ok" if health.get("overall_status") == "PASS" else "warn")
    except Exception as exc:
        _step("system-check", "warn", error=str(exc)[:200])

    # 2 source-health-check
    try:
        from src.data.source_health_check import run_source_health_check, write_source_health_check

        sh = run_source_health_check()
        paths = write_source_health_check(sh)
        result["artifacts"]["source_health"] = paths.get("json")
        _step("source-health-check", "ok", overall=sh.get("overall_status"))
    except Exception as exc:
        _step("source-health-check", "warn", error=str(exc)[:200])

    # 3 datafill-run
    if not skip_datafill and not dry_run:
        try:
            from src.data.datafill.run import run_datafill

            df = run_datafill(tickers, safe=safe, fast=fast)
            result["artifacts"]["datafill_report"] = (df.get("report_paths") or {}).get("json")
            result["data_coverage_status"] = df.get("summary") or {}
            _step("datafill-run", "ok", summary=df.get("summary"))
        except Exception as exc:
            _step("datafill-run", "error", error=str(exc)[:200])
            fatal = True
    else:
        _step("datafill-run", "skipped" if skip_datafill else "dry_run")

    # 4 refresh-tv-equivalent-data
    if not skip_tv and not dry_run and not fatal:
        try:
            from src.data.tv_equivalent.run import refresh_tv_equivalent_data

            tv = refresh_tv_equivalent_data(tickers, safe=safe)
            _step("refresh-tv-equivalent-data", "ok", summary=tv.get("summary"))
        except Exception as exc:
            _step("refresh-tv-equivalent-data", "warn", error=str(exc)[:200])
    else:
        _step("refresh-tv-equivalent-data", "skipped" if skip_tv else "dry_run")

    # 4b refresh-earnings-intelligence (Quartr replacement)
    if not skip_research and not dry_run and not fatal:
        try:
            from src.earnings_intelligence.pipeline import refresh_earnings_intelligence

            ei = refresh_earnings_intelligence(tickers, safe=safe)
            result["artifacts"]["earnings_intelligence"] = ei.get("summary")
            _step("refresh-earnings-intelligence", "ok", summary=ei.get("summary"))
        except Exception as exc:
            _step("refresh-earnings-intelligence", "warn", error=str(exc)[:200])
    else:
        _step("refresh-earnings-intelligence", "skipped" if skip_research else "dry_run")

    # 5 scan-universe custom
    scan_result: Dict[str, Any] = {}
    if not fatal and not dry_run:
        try:
            from src.app.opportunity_scan import scan_opportunity_universe

            scan_result = scan_opportunity_universe(
                "custom",
                custom_tickers=tickers,
                skip_news=no_news,
                fast_mode=fast,
                full_cycle_id=cycle_id,
                apply_cache_enrichment=True,
            )
            records = scan_result.get("journal_records") or []
            if not records:
                _step("scan-universe", "error", error="no records produced")
                fatal = True
            else:
                result["record_fingerprint"] = _record_fingerprint(records, cycle_id)
                result["artifacts"]["watchlist"] = scan_result.get("watchlist_path")
                result["artifacts"]["research_board_json"] = scan_result.get("research_board_json_path")
                result["artifacts"]["research_board_csv"] = scan_result.get("research_board_csv_path")
                board_path = scan_result.get("research_board_json_path")
                if board_path and records:
                    from src.data.datafill.enrichment_bridge import enrich_records_if_needed
                    from src.opportunity.research_board_export import merge_records_into_board_file

                    enriched = enrich_records_if_needed(list(records))
                    merge_records_into_board_file(board_path, enriched)
                _step("scan-universe", "ok", record_count=len(records))
        except Exception as exc:
            _step("scan-universe", "error", error=str(exc)[:200])
            fatal = True
    else:
        _step("scan-universe", "dry_run" if dry_run else "skipped")

    # 6 build-risk-plans
    if not fatal and not dry_run:
        try:
            from src.research.build_risk_plans import build_risk_plans

            rp = build_risk_plans(tickers, enrich=True)
            result["risk_plan_status"] = {
                "processed": rp.get("tickers_processed"),
                "with_target": sum(1 for r in rp.get("results") or [] if r.get("target_price")),
                "missing_rr": sum(1 for r in rp.get("results") or [] if "estimated_rr" in (r.get("missing") or [])),
            }
            board_path = result.get("artifacts", {}).get("research_board_json")
            if board_path and rp.get("records"):
                from src.opportunity.research_board_export import merge_records_into_board_file

                merge_records_into_board_file(board_path, rp["records"])
            _step("build-risk-plans", "ok" if rp.get("status") == "ok" else "warn", processed=rp.get("tickers_processed"))
        except Exception as exc:
            _step("build-risk-plans", "warn", error=str(exc)[:200])

    # 7–8 company research + packet per ticker
    if not skip_research and not fatal and not dry_run:
        from src.research.company_research_ai import (
            company_research_create,
            company_research_packet,
            company_research_refresh,
        )

        cr_ok = 0
        pkt_ok = 0
        for sym in tickers:
            try:
                company_research_create(sym)
                company_research_refresh(sym)
                company_research_packet(sym)
                cr_ok += 1
                pkt_ok += 1
            except Exception:
                pass
        _step("company-research-run", "ok" if cr_ok else "warn", tickers_ok=cr_ok)
        _step("company-research-packet", "ok" if pkt_ok else "warn", packets_ok=pkt_ok)
    else:
        _step("company-research-run", "skipped" if skip_research else "dry_run")
        _step("company-research-packet", "skipped" if skip_research else "dry_run")

    # 9 ai-research-batch --rules-only
    if not skip_research and not fatal and not dry_run:
        try:
            from src.research.ai_research_evaluator import run_ai_research_batch

            batch = run_ai_research_batch(tickers, mode="rules-only")
            ai_ok = sum(1 for r in batch.get("results") or [] if not r.get("error"))
            result["ai_evaluation_status"] = {"evaluated": ai_ok, "total": len(tickers)}
            _step("ai-research-batch", "ok" if ai_ok else "warn", evaluated=ai_ok)
        except Exception as exc:
            _step("ai-research-batch", "warn", error=str(exc)[:200])
    else:
        _step("ai-research-batch", "skipped" if skip_research else "dry_run")

    # 10 verify-data-edge --latest
    if not fatal and not dry_run:
        try:
            from src.data.data_edge_verification import run_verify_data_edge

            edge = run_verify_data_edge(latest=True)
            result["artifacts"]["data_edge_verification"] = (edge.get("report_paths") or {}).get("json")
            result["data_edge_verified"] = edge.get("DATA_EDGE_VERIFIED")
            _step(
                "verify-data-edge",
                "ok" if edge.get("DATA_EDGE_VERIFIED") != "NO" else "warn",
                verdict=edge.get("DATA_EDGE_VERIFIED"),
            )
        except Exception as exc:
            _step("verify-data-edge", "warn", error=str(exc)[:200])

    # 11 evidence-report --latest --top N
    if not fatal and not dry_run:
        try:
            from src.verification.evidence_report import run_evidence_report

            ev = run_evidence_report(latest=True, top=top_n)
            result["artifacts"]["evidence_report"] = (ev.get("report_paths") or {}).get("json")
            _step("evidence-report", "ok", ticker_count=len(ev.get("reports") or []))
        except Exception as exc:
            _step("evidence-report", "warn", error=str(exc)[:200])

    # analyst-audit (supporting gate)
    if not fatal and not dry_run:
        try:
            from src.analyst.analyst_execution_audit import write_analyst_execution_audit

            md_path, json_path, audit = write_analyst_execution_audit()
            result["artifacts"]["analyst_audit_md"] = md_path
            result["artifacts"]["analyst_audit_json"] = json_path
            result["audit_status"] = audit.analyst_pipeline_status
            _step(
                "analyst-audit",
                "ok" if audit.analyst_pipeline_status != "FAIL" else "fail",
                audit_status=audit.analyst_pipeline_status,
            )
            if audit.analyst_pipeline_status == "FAIL":
                fatal = True
        except Exception as exc:
            _step("analyst-audit", "warn", error=str(exc)[:200])

    # 11b flush board enrichment + risk plans before Top 5 rank (avoid stale handoff)
    if not fatal and not dry_run:
        board_path = result.get("artifacts", {}).get("research_board_json")
        if board_path:
            try:
                from src.research.sync_research_board import sync_research_board

                sync_out = sync_research_board(
                    tickers,
                    board_path=board_path,
                    rebuild_risk_plans=False,
                    rebuild_desks=True,
                    enrich=True,
                )
                result["board_sync_status"] = {
                    "tickers_synced": sync_out.get("tickers_synced"),
                    "with_rr": sync_out.get("with_rr"),
                }
                _step(
                    "sync-board-enrichment",
                    "ok" if sync_out.get("status") == "ok" else "warn",
                    tickers=sync_out.get("tickers_synced"),
                    with_rr=sync_out.get("with_rr"),
                    error=(sync_out.get("error") or "")[:120] or None,
                )
            except Exception as exc:
                _step("sync-board-enrichment", "warn", error=str(exc)[:200])

    # 12 top5-dashboard --latest
    if not fatal and not dry_run:
        try:
            from src.opportunity.backtest_first_ranker import rank_top_candidates_from_latest

            ranking = rank_top_candidates_from_latest(top_n=top_n)
            result["top5_status"] = {
                "defensive_mode": ranking.get("defensive_mode"),
                "candidate_count": len(ranking.get("candidates") or []),
                "blocked_count": len(ranking.get("blocked_candidates") or []),
            }
            result["top5_summary"] = [
                {
                    "rank": c.get("rank"),
                    "ticker": c.get("ticker"),
                    "rank_score": c.get("rank_score"),
                    "hard_blocks": c.get("hard_blocks"),
                }
                for c in (ranking.get("candidates") or [])[:top_n]
            ]
            result["blocked_summary"] = ranking.get("blocked_candidates") or []
            _step("rank-top-candidates", "ok", candidates=len(ranking.get("candidates") or []))
        except Exception as exc:
            _step("rank-top-candidates", "warn", error=str(exc)[:200])

        try:
            from src.pro_dashboard.top5_dashboard import write_top5_dashboard

            top5 = write_top5_dashboard(top_n=top_n)
            result["artifacts"]["top5_md"] = top5.get("md_path")
            result["artifacts"]["top5_json"] = top5.get("json_path")
            _step("top5-dashboard", "ok")
        except Exception as exc:
            _step("top5-dashboard", "warn", error=str(exc)[:200])

    # 13 market-summary
    if not fatal and not dry_run:
        try:
            from src.pro_dashboard.market_summary import write_market_summary

            ms = write_market_summary(tickers=tickers[:5] + ["SPY", "QQQ"])
            result["artifacts"]["market_summary_md"] = ms.get("md_path")
            _step("market-summary", "ok")
        except Exception as exc:
            _step("market-summary", "warn", error=str(exc)[:200])

    # 14 dashboard payload validation
    if not fatal and not dry_run:
        try:
            from src.app.dashboard_audit import run_dashboard_audit

            sample = tickers[0] if tickers else "PLTR"
            da = run_dashboard_audit(ticker=sample)
            result["dashboard_readiness"] = da.get("pipeline_status")
            result["artifacts"]["dashboard_audit"] = (da.get("report_paths") or {}).get("json")
            _step("dashboard-audit", "ok" if da.get("pipeline_status") == "PASS" else "warn", detail=da.get("pipeline_status"))
        except Exception as exc:
            _step("dashboard-audit", "warn", error=str(exc)[:200])

    # handoff validation
    if not fatal and not dry_run:
        try:
            from src.research.full_cycle_validator import run_full_cycle_validation

            val = run_full_cycle_validation(tickers)
            result["artifacts"]["full_cycle_validation"] = (val.get("report_paths") or {}).get("json")
            _step(
                "full-cycle-validation",
                "ok" if val.get("pipeline_status") == "PASS" else "warn",
                detail=val.get("pipeline_status"),
            )
        except Exception as exc:
            _step("full-cycle-validation", "warn", error=str(exc)[:200])

    # blocker report
    if not fatal and not dry_run:
        try:
            from src.app.blocker_report import run_blocker_report

            br = run_blocker_report(latest=True)
            result["artifacts"]["blocker_report"] = (br.get("report_paths") or {}).get("json")
            result["next_fixes"].append(br.get("answer_summary", "")[:200])
            _step("blocker-report", "ok")
        except Exception as exc:
            _step("blocker-report", "warn", error=str(exc)[:200])

    # research session
    if not fatal and not dry_run:
        try:
            from src.app.research_session import write_research_session_report

            md_path, json_path, _ = write_research_session_report()
            result["artifacts"]["research_session_md"] = md_path
            result["artifacts"]["research_session_json"] = json_path
            _step("research-session", "ok")
        except Exception as exc:
            _step("research-session", "warn", error=str(exc)[:200])

    _count_steps()

    audit_status = result.get("audit_status")
    edge_verdict = result.get("data_edge_verified")
    dash = result.get("dashboard_readiness")

    if fatal or audit_status == "FAIL":
        result["pipeline_status"] = "FAIL"
    elif audit_status == "WARNING" or edge_verdict == "WARNING" or dash == "WARNING":
        result["pipeline_status"] = "WARNING"
    elif edge_verdict == "NO":
        result["pipeline_status"] = "WARNING"
    else:
        result["pipeline_status"] = "PASS"

    if not result.get("next_fixes"):
        result["next_fixes"] = [
            "Review blocker report for gate-specific fixes.",
            "Open /research after python main.py server.",
        ]
    result["next_manual_steps"] = [
        "Open /research — records should match this full-cycle run.",
        "Review Top 5 dashboard and evidence gates before any manual expression decision.",
        "Run: python main.py system-status-report",
    ]
    result["report_paths"] = _write_full_cycle_report(result)
    result["artifacts"]["full_cycle_report"] = result["report_paths"].get("json")
    return result


def write_full_cycle1_build_report(
    *,
    test_summary: Optional[Dict[str, Any]] = None,
    sample_result: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    payload = {
        "phase": "FULL-CYCLE1",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "files_changed": [
            "src/app/full_cycle.py",
            "src/research/full_cycle_validator.py",
            "src/research/build_risk_plans.py",
            "src/app/dashboard_audit.py",
            "src/app/blocker_report.py",
            "src/app/system_status_report.py",
            "configs/full_cycle_required_fields.yaml",
            "main.py",
        ],
        "commands_added": [
            "full-cycle-run",
            "build-risk-plans",
            "dashboard-audit",
            "blocker-report",
            "system-status-report",
        ],
        "tests": test_summary or {},
        "sample_full_cycle": {
            "pipeline_status": (sample_result or {}).get("pipeline_status"),
            "steps_completed": (sample_result or {}).get("steps_completed"),
        },
        "known_limitations": [
            "Top 5 may remain empty when defensive gates block all candidates — by design.",
            "Risk plan refresh syncs enriched price/aliases; does not invent missing structure levels.",
            "Full cycle with all tickers can take several minutes without --fast.",
        ],
        "next_recommended_phase": "DASHBOARD-POLISH1 — Top 5 list + manual review queue on /research",
    }
    json_path = REPORTS / f"full_cycle1_build_report_{ts}.json"
    md_path = REPORTS / f"full_cycle1_build_report_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md_path.write_text(f"# FULL-CYCLE1 Build Report\n\nGenerated: {payload['generated_at']}\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def format_full_cycle_console(result: Dict[str, Any]) -> str:
    lines = [
        "",
        "FULL-CYCLE1 — End-to-End Research Pipeline",
        "=" * 50,
        f"Cycle ID: {result.get('full_cycle_id')}",
        f"Status: {result.get('pipeline_status')}",
        f"Tickers: {', '.join(result.get('tickers') or [])}",
        f"Record fingerprint: {result.get('record_fingerprint') or '—'}",
        f"Steps: ok={result.get('steps_completed', 0)} failed={result.get('steps_failed', 0)} warned={result.get('steps_warned', 0)}",
        "",
        "Steps:",
    ]
    for step in result.get("steps") or []:
        mark = "✅" if step.get("status") == "ok" else ("⚠️" if step.get("status") in ("warn", "skipped", "dry_run") else "❌")
        detail = step.get("summary") or step.get("verdict") or step.get("error") or step.get("record_count") or ""
        suffix = f" — {detail}" if detail else ""
        lines.append(f"  {mark} {step.get('step')}{suffix}")

    lines.append("\nArtifacts:")
    for key, path in (result.get("artifacts") or {}).items():
        if path:
            lines.append(f"  · {key}: {path}")

    if result.get("top5_summary"):
        lines.append("\nTop candidates:")
        for row in result["top5_summary"]:
            blocks = ", ".join(row.get("hard_blocks") or []) or "none"
            lines.append(f"  #{row.get('rank')} {row.get('ticker')} — score {row.get('rank_score')} ({blocks})")

    lines.append("\nNext fixes:")
    for item in result.get("next_fixes") or []:
        lines.append(f"  · {item}")

    if result.get("report_paths", {}).get("markdown"):
        lines.append(f"\nFull cycle report: {result['report_paths']['markdown']}")

    lines.append("\nResearch only — not financial advice. No automatic execution.")
    text = "\n".join(lines)
    _assert_research_language(text)
    return text
