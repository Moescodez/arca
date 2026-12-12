"""
JOURNAL1 — Research outcome journal (create, list, show, persist).
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.research.outcome_models import (
    NO_TRADE_NOTE,
    RESEARCH_ONLY_DISCLAIMER,
    JournalEntry,
    entry_from_dict,
)

ROOT = Path(__file__).resolve().parents[2]
JOURNAL_ROOT = ROOT / "data" / "journal"
JOURNAL_JSONL = JOURNAL_ROOT / "research_journal.jsonl"
REPORTS = ROOT / "reports"


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _ensure_dirs(ticker: str) -> Dict[str, Path]:
    sym = ticker.upper().strip()
    JOURNAL_ROOT.mkdir(parents=True, exist_ok=True)
    outcomes = JOURNAL_ROOT / "outcomes" / sym
    snapshots = JOURNAL_ROOT / "snapshots" / sym
    outcomes.mkdir(parents=True, exist_ok=True)
    snapshots.mkdir(parents=True, exist_ok=True)
    return {"outcomes": outcomes, "snapshots": snapshots}


def _append_jsonl(entry: Dict[str, Any]) -> None:
    JOURNAL_ROOT.mkdir(parents=True, exist_ok=True)
    with JOURNAL_JSONL.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry, default=str) + "\n")


def _load_all_entries() -> List[Dict[str, Any]]:
    if not JOURNAL_JSONL.exists():
        return []
    entries: List[Dict[str, Any]] = []
    for line in JOURNAL_JSONL.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return entries


def _latest_by_id() -> Dict[str, Dict[str, Any]]:
    latest: Dict[str, Dict[str, Any]] = {}
    for e in _load_all_entries():
        jid = e.get("journal_id")
        if jid:
            latest[jid] = e
    return latest


def save_entry_snapshot(entry: Dict[str, Any]) -> str:
    sym = str(entry.get("ticker") or "").upper()
    dirs = _ensure_dirs(sym)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = dirs["snapshots"] / f"snapshot_{ts}.json"
    path.write_text(json.dumps(entry, indent=2, default=str), encoding="utf-8")
    return str(path)


def save_outcome_file(entry: Dict[str, Any]) -> str:
    sym = str(entry.get("ticker") or "").upper()
    jid = entry.get("journal_id")
    dirs = _ensure_dirs(sym)
    path = dirs["outcomes"] / f"{jid}.json"
    path.write_text(json.dumps(entry, indent=2, default=str), encoding="utf-8")
    return str(path)


def persist_entry(entry: Dict[str, Any]) -> Dict[str, str]:
    snap = save_entry_snapshot(entry)
    entry["source_snapshot_path"] = snap
    out = save_outcome_file(entry)
    _append_jsonl(entry)
    return {"snapshot": snap, "outcome_file": out}


def _review_schedule(created_at: str) -> Dict[str, Optional[str]]:
    try:
        base = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    except ValueError:
        base = datetime.now(timezone.utc)
    return {
        "plus_1d": (base + timedelta(days=1)).replace(microsecond=0).isoformat(),
        "plus_5d": (base + timedelta(days=5)).replace(microsecond=0).isoformat(),
        "plus_10d": (base + timedelta(days=10)).replace(microsecond=0).isoformat(),
        "plus_30d": (base + timedelta(days=30)).replace(microsecond=0).isoformat(),
        "post_earnings": None,
    }


def _rp_fields(record: Dict[str, Any]) -> Dict[str, Any]:
    rp = record.get("risk_plan") or {}
    return {
        "entry_price_reference": rp.get("current_price") or record.get("current_price"),
        "target_price": rp.get("target_price"),
        "invalidation_price": rp.get("invalidation_price") or rp.get("invalidation_level"),
        "estimated_rr": rp.get("estimated_rr") or rp.get("rr_ratio") or rp.get("risk_reward_ratio"),
    }


def _build_from_record(
    record: Dict[str, Any],
    *,
    research_type: str,
    source_report: str,
    ai_label: Optional[str] = None,
    manual_notes: str = "",
) -> Dict[str, Any]:
    sym = str(record.get("ticker") or "").upper()
    thesis = record.get("thesis_summary") or (record.get("research_board_summary") or {}).get("final_research_summary")
    hard = {
        "blocked": not record.get("trade_allowed", False),
        "block_reasons": record.get("top5_block_reasons") or record.get("block_reasons") or [],
        "risk_status": record.get("risk_status"),
        "data_status": record.get("data_status"),
    }
    created = _utc_now()
    entry = JournalEntry(
        journal_id=f"jrn_{sym}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}",
        created_at=created,
        ticker=sym,
        research_type=research_type,
        source_report=source_report,
        final_research_label=record.get("research_classification") or record.get("opportunity_tier"),
        ai_label=ai_label,
        strategy_label=record.get("setup_label"),
        hard_gate_status=hard,
        blocked_reasons=list(hard.get("block_reasons") or []),
        evidence_summary=(record.get("analyst_reports") or {}).get("research_board", {}).get("evidence_summary"),
        source_agreement_status=record.get("source_agreement_status"),
        data_coverage_status=record.get("data_status"),
        thesis_summary=thesis,
        manual_notes=manual_notes or None,
        status="open",
        review_dates=_review_schedule(created),
        no_trade_note=NO_TRADE_NOTE,
        research_only_disclaimer=RESEARCH_ONLY_DISCLAIMER,
        outcome={"outcome_label": "Data Missing", "notes": []},
        earnings_tied=bool(record.get("next_earnings_date")),
        next_earnings_date=record.get("next_earnings_date"),
        **_rp_fields(record),
    )
    return entry.to_dict()


def create_from_latest(ticker: str) -> Dict[str, Any]:
    from src.app.research_dashboard import load_latest_research_records

    sym = ticker.upper().strip()
    records, source, _ = load_latest_research_records()
    record = next((r for r in records if str(r.get("ticker", "")).upper() == sym), None)
    if not record:
        raise FileNotFoundError(f"No scan record for {sym}. Run scan-universe first.")
    rtype = "Top 5 Candidate" if record.get("trade_allowed") else "Blocked Candidate"
    if str(record.get("opportunity_tier") or "").lower().find("watch") >= 0:
        rtype = "Watchlist Only"
    entry = _build_from_record(record, research_type=rtype, source_report=source or "research_board")
    paths = persist_entry(entry)
    report = write_journal_entry_report(entry)
    return {"entry": entry, "paths": paths, "report": report}


def create_from_company_research(ticker: str) -> Dict[str, Any]:
    from src.research.research_packet import load_llm_research_packet

    sym = ticker.upper().strip()
    packet = load_llm_research_packet(sym)
    if not packet:
        raise FileNotFoundError(f"No company research packet for {sym}. Run company-research-packet.")
    rp = (packet.get("automatic_evidence") or {}).get("risk_plan") or {}
    created = _utc_now()
    entry = JournalEntry(
        journal_id=f"jrn_{sym}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}",
        created_at=created,
        ticker=sym,
        research_type="Company Research",
        source_report=str((packet.get("research_source") or {}).get("path") or ""),
        entry_price_reference=(packet.get("company_profile") or {}).get("current_price"),
        target_price=rp.get("target_price"),
        invalidation_price=rp.get("invalidation_price") or rp.get("invalidation_level"),
        estimated_rr=rp.get("estimated_rr") or rp.get("rr_ratio") or rp.get("risk_reward_ratio"),
        final_research_label=(packet.get("thesis_draft") or {}).get("thesis_grade"),
        hard_gate_status=packet.get("hard_gate_status"),
        blocked_reasons=list(packet.get("blocked_reasons") or []),
        evidence_summary=(packet.get("thesis_draft") or {}).get("thesis_summary"),
        source_agreement_status=(packet.get("source_agreement") or {}).get("status"),
        data_coverage_status=(packet.get("data_coverage") or {}).get("data_status"),
        thesis_summary=(packet.get("thesis_draft") or {}).get("thesis_summary"),
        manual_notes=packet.get("manual_notes") or None,
        status="open",
        review_dates=_review_schedule(created),
        outcome={"outcome_label": "Data Missing", "notes": []},
        earnings_tied=bool(packet.get("earnings_runup_summary")),
    ).to_dict()
    paths = persist_entry(entry)
    report = write_journal_entry_report(entry)
    return {"entry": entry, "paths": paths, "report": report}


def create_from_confluence(ticker: str) -> Dict[str, Any]:
    """TERMINAL-4 — journal entry from confluence evaluation."""
    from src.app.ticker_terminal import load_ticker_record
    from src.research.confluence_engine import evaluate_confluence

    sym = ticker.upper().strip()
    rec = load_ticker_record(sym)
    if not rec:
        raise FileNotFoundError(f"No scan record for {sym}. Run ticker-refresh first.")
    conf = evaluate_confluence(sym, record=rec, persist=True)
    if conf.get("confluence_label") == "INSUFFICIENT_DATA" and not conf.get("confluence_score"):
        raise FileNotFoundError(f"Confluence data insufficient for {sym}. Run confluence-report first.")

    sq = conf.get("setup_quality") or {}
    created = _utc_now()
    entry = _build_from_record(
        rec,
        research_type="Confluence Research",
        source_report=f"data/research/companies/{sym}/confluence.json",
        manual_notes=conf.get("explanation"),
    )
    entry["confluence_context"] = {
        "confluence_score": conf.get("confluence_score"),
        "confluence_label": conf.get("confluence_label"),
        "setup_quality_label": sq.get("setup_quality_label"),
        "strategy_match_score": conf.get("strategy_match_score"),
        "options_research_label": conf.get("options_research_label"),
        "earnings_options_status": (conf.get("earnings_options") or {}).get("earnings_options_status"),
        "pattern_status": conf.get("pattern_summary"),
        "source_quality": conf.get("score_breakdown", {}).get("source_quality"),
        "manual_review_required": conf.get("manual_review_required", True),
    }
    entry["final_research_label"] = conf.get("confluence_label")
    paths = persist_entry(entry)
    report = write_journal_entry_report(entry)
    return {"entry": entry, "paths": paths, "report": report}


def write_journal_confluence_report() -> Dict[str, str]:
    """Summary of journal entries with confluence context."""
    entries = [e for e in list_entries() if e.get("confluence_context")]
    REPORTS.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"journal_confluence_{ts}.json"
    md_path = REPORTS / f"journal_confluence_{ts}.md"
    payload = {"generated_at": _utc_now(), "count": len(entries), "entries": entries[:50], "research_only": True}
    json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [f"# Journal Confluence Report ({len(entries)} entries)", ""]
    for e in entries[:30]:
        ctx = e.get("confluence_context") or {}
        lines.append(f"- **{e.get('ticker')}**: {ctx.get('confluence_score')} · {ctx.get('setup_quality_label')}")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def create_from_ai_evaluation(ticker: str) -> Dict[str, Any]:
    from src.research.ai_research_evaluator import load_ai_evaluation
    from src.research.research_packet import load_llm_research_packet

    sym = ticker.upper().strip()
    ev = load_ai_evaluation(sym)
    if not ev:
        raise FileNotFoundError(f"No AI evaluation for {sym}. Run ai-research-evaluate.")
    packet = load_llm_research_packet(sym) or {}
    rp = (packet.get("automatic_evidence") or {}).get("risk_plan") or {}
    created = _utc_now()
    entry = JournalEntry(
        journal_id=f"jrn_{sym}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}",
        created_at=created,
        ticker=sym,
        research_type="AI Evaluation",
        source_report=f"data/research/companies/{sym}/ai_evaluation.json",
        entry_price_reference=(packet.get("company_profile") or {}).get("current_price"),
        target_price=rp.get("target_price"),
        invalidation_price=rp.get("invalidation_price") or rp.get("invalidation_level"),
        estimated_rr=rp.get("estimated_rr") or rp.get("rr_ratio"),
        final_research_label=ev.get("final_research_label"),
        ai_label=ev.get("final_research_label"),
        hard_gate_status=packet.get("hard_gate_status"),
        blocked_reasons=list(packet.get("blocked_reasons") or []),
        evidence_summary=ev.get("summary"),
        thesis_summary=(packet.get("thesis_draft") or {}).get("thesis_summary"),
        manual_notes="; ".join(ev.get("manual_review_questions") or [])[:500] or None,
        status="open",
        review_dates=_review_schedule(created),
        outcome={"outcome_label": "Data Missing", "notes": ev.get("guardrail_warnings") or []},
    ).to_dict()
    paths = persist_entry(entry)
    report = write_journal_entry_report(entry)
    return {"entry": entry, "paths": paths, "report": report}


def create_manual(
    ticker: str,
    *,
    research_type: str = "Manual Thesis",
    note: str = "",
) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    created = _utc_now()
    entry = JournalEntry(
        journal_id=f"jrn_{sym}_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:8]}",
        created_at=created,
        ticker=sym,
        research_type=research_type.replace("-", " ").title(),
        source_report="manual",
        thesis_summary=note or None,
        manual_notes=note or None,
        status="open",
        review_dates=_review_schedule(created),
        outcome={"outcome_label": "Data Missing", "notes": []},
    ).to_dict()
    paths = persist_entry(entry)
    report = write_journal_entry_report(entry)
    return {"entry": entry, "paths": paths, "report": report}


def list_entries(*, open_only: bool = False, ticker: Optional[str] = None) -> List[Dict[str, Any]]:
    entries = list(_latest_by_id().values())
    if ticker:
        sym = ticker.upper()
        entries = [e for e in entries if str(e.get("ticker", "")).upper() == sym]
    if open_only:
        entries = [e for e in entries if e.get("status") == "open"]
    entries.sort(key=lambda e: e.get("created_at") or "", reverse=True)
    return entries


def show_ticker_journal(ticker: str) -> Dict[str, Any]:
    sym = ticker.upper().strip()
    entries = list_entries(ticker=sym)
    return {
        "ticker": sym,
        "count": len(entries),
        "entries": entries,
        "open_count": sum(1 for e in entries if e.get("status") == "open"),
    }


def write_journal_entry_report(entry: Dict[str, Any]) -> Dict[str, str]:
    REPORTS.mkdir(parents=True, exist_ok=True)
    sym = str(entry.get("ticker") or "UNK")
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = REPORTS / f"journal_entry_{sym}_{ts}.json"
    md_path = REPORTS / f"journal_entry_{sym}_{ts}.md"
    json_path.write_text(json.dumps(entry, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# Research Journal Entry — {sym}",
        "",
        f"**Journal ID:** {entry.get('journal_id')}",
        f"**Created:** {entry.get('created_at')}",
        f"**Type:** {entry.get('research_type')}",
        f"**Status:** {entry.get('status')}",
        "",
        entry.get("research_only_disclaimer", ""),
        "",
        f"**Thesis:** {entry.get('thesis_summary') or '—'}",
        f"**Entry reference price:** {entry.get('entry_price_reference')}",
        f"**Target:** {entry.get('target_price')}",
        f"**Invalidation:** {entry.get('invalidation_price')}",
        f"**AI label:** {entry.get('ai_label') or '—'}",
        "",
        "*Research only — not financial advice.*",
    ]
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def build_journal_dashboard_payload(
    *,
    status_filter: Optional[str] = None,
    research_type: Optional[str] = None,
    ticker: Optional[str] = None,
) -> Dict[str, Any]:
    entries = list_entries()
    if status_filter == "open":
        entries = [e for e in entries if e.get("status") == "open"]
    elif status_filter == "target_hit":
        entries = [e for e in entries if e.get("status") == "target_hit"]
    elif status_filter == "invalidation_hit":
        entries = [e for e in entries if e.get("status") == "invalidation_hit"]
    if research_type:
        entries = [e for e in entries if e.get("research_type") == research_type]
    if ticker:
        entries = [e for e in entries if str(e.get("ticker", "")).upper() == ticker.upper()]
    return {
        "generated_at": _utc_now(),
        "count": len(entries),
        "open_count": sum(1 for e in entries if e.get("status") == "open"),
        "target_hits": sum(1 for e in entries if e.get("status") == "target_hit"),
        "invalidation_hits": sum(1 for e in entries if e.get("status") == "invalidation_hit"),
        "review_needed": sum(1 for e in entries if e.get("status") == "review_needed"),
        "entries": entries[:100],
        "suggested_command": "python main.py journal-add --ticker TICKER --from-latest",
        "research_only": True,
    }
