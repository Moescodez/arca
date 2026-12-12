#!/usr/bin/env python3
"""Arca today: one read-only page with CYBORG paper status, the TLT forward schedule, registry health, disk and backups.

    .venv/bin/python scripts/arca_today.py            # text
    .venv/bin/python scripts/arca_today.py --json     # machine-readable

Reads only saved files: the latest CYBORG watchlist and scorecard, the TLT rule and its sha256, the experiment registry
and backup receipts (verification.json). It opens no price data, makes no network call, writes nothing, and never reads
logs/ or reports/futures/prospective.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
BACKUPS = Path.home() / "ThesisForge_Backups"
DISK_WARN_GB = 15.0      # below this, the report flags low disk
DISK_STOP_GB = 10.0      # below this, do not start a backup or a data pull
TLT_RULE = "docs/research/tlt_monthend/FORWARD_VERDICT_RULE_v1.md"
TLT_PAPER_EVENT = "TLT-MONTHEND-FLOW-v1-FORWARD-PAPER-1"


def _latest(folder: Path, prefix: str) -> Optional[Path]:
    files = sorted(p for p in folder.glob(f"{prefix}_????-??-??.json"))
    return files[-1] if files else None


def cyborg(root: Path) -> dict[str, Any]:
    folder = root / "reports/cyborg/leader_v1"
    out: dict[str, Any] = {}
    wl = _latest(folder, "watchlist")
    if wl:
        d = json.loads(wl.read_text())
        out.update(list_for=d.get("for_session"), ranking=d.get("ranking_mode"),
                   sessions_stored=d.get("sessions_in_window"), full_rule_from=d.get("full_rule_first_list_for"),
                   top10=[r.get("ticker") for r in d.get("watchlist", [])[:10]])
    sc = _latest(folder, "paper_scorecard")
    if sc:
        t = json.loads(sc.read_text()).get("tracker", {})
        clear = t.get("report", {}).get("groups", {}).get("Clear names (headline)", {})
        out.update(tracker=t.get("status"), scored_through=t.get("scored_through"),
                   ledger=t.get("ledger", {}).get("status"), ledger_events=t.get("ledger", {}).get("events"),
                   clear_entries=clear.get("entries"), clear_closed=clear.get("closed"), clear_mean_r=clear.get("mean_r"))
    return out


def registry(root: Path) -> dict[str, Any]:
    path = root / "data/research/experiment_registry.jsonl"
    if not path.exists():
        return {"status": "MISSING"}
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    broken = [i + 1 for i in range(1, len(rows)) if rows[i].get("previous_checksum") != rows[i - 1].get("event_checksum")]
    last = rows[-1] if rows else {}
    return {"rows": len(rows), "chain_links": "OK" if not broken else f"BROKEN at rows {broken[:5]}",
            "last": last.get("name"), "last_at": str(last.get("recorded_at", ""))[:19], "_rows": rows}


def tlt(root: Path, rows: list[dict[str, Any]], today: date) -> dict[str, Any]:
    out: dict[str, Any] = {}
    rule, pin = root / TLT_RULE, root / TLT_RULE.replace(".md", ".sha256")
    if rule.exists() and pin.exists():
        ok = hashlib.sha256(rule.read_bytes()).hexdigest() == pin.read_text().split()[0]
        out["rule_v1"] = "PINNED_OK" if ok else "HASH_MISMATCH"
    else:
        out["rule_v1"] = "MISSING"
    sched = next((r["payload"].get("schedule_2027") for r in rows if r.get("name") == TLT_PAPER_EVENT), None) or []
    nxt = next(((e, x) for e, x in sched if date.fromisoformat(x) >= today), None)
    if nxt:
        out.update(next_entry=nxt[0], next_exit=nxt[1], days_to_entry=(date.fromisoformat(nxt[0]) - today).days)
    journal = root / "reports/research/tlt_monthend/forward_paper/journal.csv"
    out["journal_rows"] = max(0, len(journal.read_text().splitlines()) - 1) if journal.exists() else None
    return out


def disk(backups: Path, usage=shutil.disk_usage) -> dict[str, Any]:
    free = usage("/").free / 1024**3
    gens = sorted(p for p in backups.glob("2???????T??????Z-*") if p.is_dir()) if backups.exists() else []
    latest, size = None, None
    for g in reversed(gens):
        receipt = g / "verification.json"
        if receipt.exists():
            r = json.loads(receipt.read_text())
            latest, size = {"name": g.name, "status": r.get("status")}, r.get("bytes", 0) / 1024**3
            break
    flag = "OK" if free >= DISK_WARN_GB else ("LOW" if free >= DISK_STOP_GB else "STOP")
    out = {"free_gb": round(free, 1), "flag": flag, "generations": len(gens), "latest_verified": latest}
    if size:
        out["next_backup_gb"] = round(size, 1)
        out["free_after_next_backup_gb"] = round(free - size, 1)
    return out


def build(root: Path = ROOT, backups: Path = BACKUPS, today: Optional[date] = None, usage=shutil.disk_usage) -> dict[str, Any]:
    today = today or datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York")).date()
    reg = registry(root)
    rows = reg.pop("_rows", [])
    return {"today": today.isoformat(), "cyborg": cyborg(root), "tlt_forward": tlt(root, rows, today),
            "registry": reg, "disk": disk(backups, usage)}


def render(s: dict[str, Any]) -> str:
    c, t, r, d = s["cyborg"], s["tlt_forward"], s["registry"], s["disk"]
    lines = [f"ARCA TODAY {s['today']}", ""]
    lines.append(f"CYBORG   list for {c.get('list_for')} ({c.get('ranking')}, {c.get('sessions_stored')} sessions; "
                 f"full rule from {c.get('full_rule_from')})")
    lines.append(f"         top 10: {' '.join(c.get('top10') or [])}")
    lines.append(f"         tracker {c.get('tracker')} scored through {c.get('scored_through')}, ledger {c.get('ledger')} "
                 f"({c.get('ledger_events')} events); clear names {c.get('clear_entries')} entries, "
                 f"{c.get('clear_closed')} closed, mean R {c.get('clear_mean_r')} (no verdict)")
    lines.append(f"TLT      rule v1 {t.get('rule_v1')}; next entry {t.get('next_entry')} (in {t.get('days_to_entry')} days), "
                 f"exit {t.get('next_exit')}; journal rows {t.get('journal_rows')}")
    lines.append(f"REGISTRY {r.get('rows')} rows, chain links {r.get('chain_links')}; last {r.get('last')} ({r.get('last_at')})")
    lb = d.get("latest_verified") or {}
    lines.append(f"DISK     {d['free_gb']} GB free [{d['flag']}]; {d['generations']} backup generations, latest "
                 f"{lb.get('name')} {lb.get('status')}")
    if "free_after_next_backup_gb" in d:
        verdict = "OK" if d["free_after_next_backup_gb"] >= DISK_STOP_GB else "DO NOT RUN"
        lines.append(f"         next backup about {d['next_backup_gb']} GB -> {d['free_after_next_backup_gb']} GB left [{verdict}]")
    return "\n".join(lines)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    state = build()
    print(json.dumps(state, indent=2) if a.json else render(state))
