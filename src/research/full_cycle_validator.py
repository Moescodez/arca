"""
FULL-CYCLE1 — Validate data handoffs and required field contracts across the pipeline.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

ROOT = Path(__file__).resolve().parents[2]
REPORTS = ROOT / "reports"
CONTRACT_PATH = ROOT / "configs" / "full_cycle_required_fields.yaml"


def _load_contract() -> Dict[str, Any]:
    if not CONTRACT_PATH.exists():
        return {}
    return yaml.safe_load(CONTRACT_PATH.read_text(encoding="utf-8")) or {}


def _get_path(obj: Any, path: str) -> Any:
    cur = obj
    for part in path.split("."):
        if not isinstance(cur, dict):
            return None
        cur = cur.get(part)
    return cur


def _field_present(obj: Dict[str, Any], spec: Dict[str, Any]) -> Tuple[bool, str]:
    path = spec.get("path") or ""
    val = _get_path(obj, path)
    if val is not None and val != "":
        if isinstance(val, (list, dict)):
            return True, path
        return True, path
    for alias in spec.get("aliases") or []:
        if "." in alias:
            v = _get_path(obj, alias)
        else:
            v = obj.get(alias)
        if v is not None and v != "" and v != []:
            return True, alias
    label = spec.get("label")
    if label and obj.get(label) is not None:
        return True, label
    return False, path


def validate_stage_fields(
    stage: str,
    obj: Dict[str, Any],
    *,
    ticker: str = "",
) -> List[Dict[str, Any]]:
    contract = _load_contract()
    stage_spec = contract.get(stage) or {}
    missing: List[Dict[str, Any]] = []
    for spec in stage_spec.get("fields") or []:
        if spec.get("optional"):
            continue
        ok, path = _field_present(obj, spec)
        if not ok:
            fix = (stage_spec.get("fix_command") or "").format(ticker=ticker or "TICKER")
            missing.append(
                {
                    "field": spec.get("label") or path,
                    "path": path,
                    "module": stage_spec.get("module"),
                    "fix_command": fix,
                }
            )
    return missing


def _file_fresh(path: Path, max_age_hours: float = 72.0) -> Tuple[bool, str]:
    if not path.exists():
        return False, "missing"
    age_h = (datetime.now().timestamp() - path.stat().st_mtime) / 3600.0
    if age_h > max_age_hours:
        return True, f"stale ({age_h:.1f}h)"
    return True, "fresh"


def validate_handoffs(
    tickers: List[str],
    *,
    max_age_hours: float = 72.0,
) -> List[Dict[str, Any]]:
    from src.app.research_dashboard import load_latest_research_records
    from src.research.research_packet import ai_evaluation_path, load_llm_research_packet, packet_path

    records, board_source, _ = load_latest_research_records()
    by_ticker = {str(r.get("ticker", "")).upper(): r for r in records}
    handoffs: List[Dict[str, Any]] = []

    def _add(hid: str, status: str, **extra):
        handoffs.append({"handoff": hid, "status": status, **extra})

    # 1 datafill → scan
    for sym in tickers[:5]:
        cache = ROOT / "data" / "cache" / "multi_source" / f"{sym}_price.json"
        rec = by_ticker.get(sym)
        exists, freshness = _file_fresh(cache, max_age_hours)
        dest_price = rec.get("current_price") if rec else None
        if not exists:
            _add("datafill_to_scan", "fail", ticker=sym, reason="price cache missing", source=str(cache))
        elif dest_price is None:
            _add("datafill_to_scan", "warn", ticker=sym, reason="scan record missing current_price", source=str(cache))
        else:
            _add("datafill_to_scan", "ok", ticker=sym, freshness=freshness, destination_price=dest_price)

    # 2 tv → fundamentals
    tv_cache = ROOT / "data" / "cache" / "tv_equivalent"
    for sym in tickers[:3]:
        hub = tv_cache / f"{sym}_hub.json"
        rec = by_ticker.get(sym) or {}
        exists, freshness = _file_fresh(hub, max_age_hours)
        snap = rec.get("fundamentals_snapshot") or {}
        if not exists:
            _add("tv_to_fundamentals", "warn", ticker=sym, reason="tv hub cache missing")
        elif not snap:
            _add("tv_to_fundamentals", "warn", ticker=sym, reason="fundamentals_snapshot empty on record")
        else:
            _add("tv_to_fundamentals", "ok", ticker=sym, freshness=freshness, fields=len(snap))

    # 3–6 per-ticker research chain
    for sym in tickers:
        rec = by_ticker.get(sym)
        rp_file = ROOT / "data" / "research" / "companies" / sym / "risk_plan.json"
        pkt_file = packet_path(sym)
        ai_file = ai_evaluation_path(sym)

        if rec:
            scan_missing = validate_stage_fields("scan_record", rec, ticker=sym)
            _add(
                "ohlcv_to_technical",
                "ok" if rec.get("analyst_reports", {}).get("technical") else "warn",
                ticker=sym,
                detail="technical desk present" if rec.get("analyst_reports", {}).get("technical") else "missing",
            )
        else:
            scan_missing = [{"field": "record", "path": "ticker"}]
            _add("ohlcv_to_technical", "fail", ticker=sym, reason="no scan record")

        if rp_file.exists():
            _add("risk_plan_to_packet", "ok", ticker=sym, source=str(rp_file))
        elif rec and rec.get("risk_plan"):
            _add("risk_plan_to_packet", "warn", ticker=sym, reason="risk_plan on record but file missing")
        else:
            _add("risk_plan_to_packet", "fail", ticker=sym, fix_command=f"python main.py build-risk-plans --tickers {sym}")

        pkt = load_llm_research_packet(sym)
        if pkt:
            pkt_missing = validate_stage_fields("company_research_packet", pkt, ticker=sym)
            _add(
                "packet_to_ai",
                "ok" if pkt_file.exists() else "warn",
                ticker=sym,
                packet_missing=len(pkt_missing),
            )
        else:
            _add("packet_to_ai", "fail", ticker=sym, fix_command=f"python main.py company-research-packet --ticker {sym}")

        if ai_file.exists():
            try:
                ev = json.loads(ai_file.read_text(encoding="utf-8"))
                ev_missing = validate_stage_fields("ai_evaluation", ev, ticker=sym)
                _add("ai_to_dashboard", "ok" if not ev_missing else "warn", ticker=sym, ai_missing=len(ev_missing))
            except Exception:
                _add("ai_to_dashboard", "warn", ticker=sym, reason="ai_evaluation parse error")
        else:
            _add("ai_to_dashboard", "warn", ticker=sym, fix_command=f"python main.py ai-research-evaluate --ticker {sym} --rules-only")

    # evidence → top5
    top5_latest = REPORTS / "top5_research_candidates_latest.json"
    board_latest = REPORTS / "research_board_full_latest.json"
    if board_latest.exists() and top5_latest.exists():
        _add("evidence_to_top5", "ok", source=str(board_latest), destination=str(top5_latest))
    elif board_latest.exists():
        _add("evidence_to_top5", "warn", reason="top5 latest missing", fix_command="python main.py top5-dashboard --latest")
    else:
        _add("evidence_to_top5", "fail", reason="research board missing")

    # blocked → dashboard
    if board_latest.exists():
        _add("blocked_to_dashboard", "ok", source=str(board_latest))
    else:
        _add("blocked_to_dashboard", "fail", fix_command="python main.py full-cycle-run --safe --fast")

    # source health → panel
    sh = REPORTS / "source_health_latest.json"
    if sh.exists():
        _add("source_health_to_panel", "ok", source=str(sh))
    else:
        _add("source_health_to_panel", "warn", fix_command="python main.py source-health-check")

    # market context
    ms = sorted(REPORTS.glob("market_summary_*.json"), reverse=True)
    _add(
        "market_context_to_summary",
        "ok" if ms else "warn",
        source=str(ms[0]) if ms else None,
        fix_command="python main.py market-summary",
    )

    return handoffs


def run_full_cycle_validation(
    tickers: Optional[List[str]] = None,
    *,
    max_age_hours: float = 72.0,
) -> Dict[str, Any]:
    from src.app.full_cycle import DEFAULT_TICKERS

    syms = [t.upper() for t in (tickers or DEFAULT_TICKERS)]
    handoffs = validate_handoffs(syms, max_age_hours=max_age_hours)
    fails = [h for h in handoffs if h.get("status") == "fail"]
    warns = [h for h in handoffs if h.get("status") == "warn"]
    status = "FAIL" if fails else ("WARNING" if warns else "PASS")

    payload = {
        "title": "FULL-CYCLE1 Handoff Validation",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "tickers": syms,
        "pipeline_status": status,
        "handoffs": handoffs,
        "fail_count": len(fails),
        "warn_count": len(warns),
        "ok_count": len([h for h in handoffs if h.get("status") == "ok"]),
    }
    paths = write_validation_report(payload)
    payload["report_paths"] = paths
    return payload


def write_validation_report(payload: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"full_cycle_validation_{ts}.json"
    md_path = REPORTS / f"full_cycle_validation_{ts}.md"
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")

    lines = [
        f"# Full Cycle Validation — {payload.get('generated_at')}",
        "",
        f"**Status:** {payload.get('pipeline_status')}",
        f"**Handoffs:** ok={payload.get('ok_count')} warn={payload.get('warn_count')} fail={payload.get('fail_count')}",
        "",
        "## Handoffs",
        "",
    ]
    for h in payload.get("handoffs") or []:
        fix = h.get("fix_command") or h.get("reason") or ""
        lines.append(f"- **{h.get('handoff')}** [{h.get('status')}] {h.get('ticker') or ''} {fix}".rstrip())
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}
