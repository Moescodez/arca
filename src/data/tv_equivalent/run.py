"""TV-MIRROR1 — capabilities, refresh, coverage, and full pipeline orchestration."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from configs.tradingview_equivalent_field_map import (
    build_tradingview_equivalent_field_map,
    field_map_summary,
    fields_for_group,
)
from src.data.datafill.report_utils import write_report
from src.data.tradingview_equivalent_router import (
    GROUP_FETCHERS,
    load_tv_equivalent_cache,
    refresh_tv_equivalent_ticker,
)

ROOT = Path(__file__).resolve().parents[3]
TV_CACHE = ROOT / "data" / "cache" / "tv_equivalent"


def build_capabilities_report() -> Dict[str, Any]:
    fields = build_tradingview_equivalent_field_map()
    summary = field_map_summary()
    by_status: Dict[str, int] = {}
    licensed_only: List[str] = []
    for f in fields:
        by_status[f.tradingview_direct_pull_status] = by_status.get(f.tradingview_direct_pull_status, 0) + 1
        if f.tradingview_direct_pull_status == "unavailable_without_license":
            licensed_only.append(f.canonical_field_name)

    return {
        "title": "TradingView-Equivalent Capabilities (TV-MIRROR1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "no_scraping_policy": True,
        "tradingview_role": "schema_blueprint_and_webhook_alerts_only",
        "summary": summary,
        "pull_status_counts": by_status,
        "fields_unavailable_without_license": licensed_only,
        "field_groups": list(GROUP_FETCHERS.keys()),
        "total_mapped_fields": len(fields),
        "guardrails": [
            "no TradingView page scraping",
            "no Selenium/Playwright login",
            "no bulk paid TradingView table extraction",
            "webhook alerts observation-only",
        ],
        "research_only": True,
    }


def write_capabilities_report() -> Dict[str, str]:
    payload = build_capabilities_report()
    md = [
        f"# {payload['title']}",
        "",
        f"**Generated:** {payload['generated_at']}",
        "",
        "## Policy",
        "",
        "- TradingView defines the data schema visually.",
        "- Machine-readable data comes from official providers only.",
        "- No TradingView scraping or login automation.",
        "",
        "## Summary",
        "",
        f"- Total mapped fields: {payload['total_mapped_fields']}",
        f"- Field groups: {', '.join(payload['field_groups'])}",
        f"- Unavailable without license: {len(payload['fields_unavailable_without_license'])}",
        "",
        "## Guardrails",
        "",
    ]
    for g in payload["guardrails"]:
        md.append(f"- {g}")
    md.append("")
    md.append("*Research-only — not a trade recommendation.*")
    paths = write_report("tv_equivalent_capabilities", payload, md_lines=md)
    return paths


def refresh_tv_equivalent_data(tickers: List[str], *, safe: bool = True) -> Dict[str, Any]:
    rows = []
    for t in tickers:
        try:
            row = refresh_tv_equivalent_ticker(t)
            row["status"] = "ok"
            rows.append(row)
        except Exception as exc:
            rows.append({"ticker": t.upper(), "status": "ERROR", "error": str(exc)[:120]})
    return {
        "title": "TradingView-Equivalent Data Refresh",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "safe_mode": safe,
        "tickers": rows,
        "summary": f"{len(rows)} tickers refreshed into {TV_CACHE}",
        "research_only": True,
    }


def build_coverage_report(ticker: Optional[str] = None, *, latest_board: bool = False) -> Dict[str, Any]:
    tickers: List[str] = []
    if ticker:
        tickers = [ticker.upper()]
    elif latest_board:
        try:
            from src.app.research_dashboard import load_latest_research_records

            records, _, _ = load_latest_research_records()
            tickers = [str(r.get("ticker")).upper() for r in records if r.get("ticker")][:20]
        except Exception:
            tickers = []
    if not tickers:
        tickers = ["PLTR"]

    rows: List[Dict[str, Any]] = []
    for sym in tickers:
        group_cov: Dict[str, Any] = {}
        total_missing = 0
        total_conflicts = 0
        for g in GROUP_FETCHERS:
            cached = load_tv_equivalent_cache(sym, g)
            if not cached:
                group_cov[g] = {"status": "missing_cache", "coverage_pct": 0}
                continue
            expected = len(fields_for_group(g))
            missing = len(cached.get("missing_fields") or [])
            conflicts = len(cached.get("conflicting_fields") or [])
            total_missing += missing
            total_conflicts += conflicts
            cov = round(100.0 * max(0, expected - missing) / expected, 2) if expected else 0
            group_cov[g] = {
                "coverage_pct": cov,
                "missing": missing,
                "conflicts": conflicts,
                "agreement": cached.get("source_agreement"),
            }
        rows.append(
            {
                "ticker": sym,
                "groups": group_cov,
                "total_missing_fields": total_missing,
                "total_conflicts": total_conflicts,
            }
        )

    return {
        "title": "TradingView-Equivalent Coverage",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": rows,
        "research_only": True,
    }


def write_coverage_report(ticker: Optional[str] = None, *, latest: bool = False) -> Dict[str, Any]:
    payload = build_coverage_report(ticker, latest_board=latest)
    md = [f"# {payload['title']}", "", f"**Generated:** {payload['generated_at']}", ""]
    for row in payload["tickers"]:
        md.append(f"## {row['ticker']}")
        for g, info in (row.get("groups") or {}).items():
            md.append(f"- **{g}**: {info.get('coverage_pct', 0)}% coverage · agreement={info.get('agreement', '—')}")
        md.append("")
    paths = write_report("tv_equivalent_coverage", payload, md_lines=md)
    payload["report_paths"] = paths
    return payload


def run_tv_equivalent_pipeline(tickers: List[str], *, safe: bool = True) -> Dict[str, Any]:
    steps: List[Dict[str, Any]] = []

    def _step(name: str, fn):
        try:
            result = fn()
            steps.append({"step": name, "status": "ok", "detail": str(result)[:200]})
            return result
        except Exception as exc:
            steps.append({"step": name, "status": "ERROR", "detail": str(exc)[:200]})
            return None

    cap_paths = _step("capabilities", write_capabilities_report)
    refresh = _step("refresh", lambda: refresh_tv_equivalent_data(tickers, safe=safe))
    coverage = _step("coverage", lambda: write_coverage_report(latest=True))

    for extra in (
        ("datafill_fundamentals", lambda: __import__("src.data.datafill.refresh_fundamentals", fromlist=["refresh_fundamentals"]).refresh_fundamentals(tickers, safe=safe)),
        ("verify_data_edge", lambda: __import__("src.data.data_edge_verification", fromlist=["run_verify_data_edge"]).run_verify_data_edge(latest=True)),
    ):
        _step(extra[0], extra[1])

    payload = {
        "title": "TV-MIRROR1 Pipeline Run",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": tickers,
        "safe_mode": safe,
        "steps": steps,
        "capabilities_report": cap_paths,
        "refresh_summary": refresh.get("summary") if isinstance(refresh, dict) else None,
        "coverage_report": coverage.get("report_paths") if isinstance(coverage, dict) else None,
        "research_only": True,
    }
    paths = write_report("tv_mirror1_build_report", payload, md_lines=_pipeline_md(payload))
    payload["report_paths"] = paths
    return payload


def _pipeline_md(payload: Dict[str, Any]) -> List[str]:
    lines = [
        f"# {payload['title']}",
        "",
        f"**Generated:** {payload['generated_at']}",
        f"**Tickers:** {', '.join(payload.get('tickers') or [])}",
        "",
        "## Steps",
        "",
    ]
    for s in payload.get("steps") or []:
        lines.append(f"- {s.get('step')}: {s.get('status')} — {s.get('detail', '')[:120]}")
    lines.extend(["", "*Research-only — no TradingView scraping.*", ""])
    return lines


def run_tv_mirror_tests() -> Dict[str, Any]:
    cmd = [sys.executable, "-m", "pytest", "tests/", "-q", "-k", "tv_equivalent or canonical_field"]
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
    return {
        "exit_code": proc.returncode,
        "stdout": proc.stdout[-2000:],
        "stderr": proc.stderr[-1000:],
        "passed": proc.returncode == 0,
    }


def ticker_hub_payload(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    groups: Dict[str, Any] = {}
    for g in GROUP_FETCHERS:
        cached = load_tv_equivalent_cache(sym, g)
        if cached:
            groups[g] = {
                "coverage_pct": round(
                    100.0
                    * max(0, len(fields_for_group(g)) - len(cached.get("missing_fields") or []))
                    / max(1, len(fields_for_group(g))),
                    2,
                ),
                "canonical_values": cached.get("canonical_values") or {},
                "field_resolutions": cached.get("field_resolutions") or {},
                "missing_fields": cached.get("missing_fields") or [],
                "conflicting_fields": cached.get("conflicting_fields") or [],
                "single_source_fields": cached.get("single_source_fields") or [],
                "source_agreement": cached.get("source_agreement"),
                "blocking_warnings": cached.get("blocking_warnings") or [],
                "fetched_at": cached.get("fetched_at"),
            }
        else:
            groups[g] = {
                "coverage_pct": 0,
                "missing_fields": [f.canonical_field_name for f in fields_for_group(g)],
                "next_action": f"python main.py refresh-tv-equivalent-data --tickers {sym} --safe",
            }
    return {
        "ticker": sym,
        "available": any(g.get("fetched_at") or g.get("canonical_values") for g in groups.values()),
        "groups": groups,
        "research_only": True,
    }
