"""Searchable historical-data catalog: one read-only view over everything Arca holds or may acquire.

Sources, never copied or re-derived here:
- futures development bindings, via the MCP's own `arca_list_admitted_datasets`;
- gold admissions and partition plans, from the research registry;
- datasets admitted by this package (`data/historical/<provider>/<instrument>/ADMISSION.json`);
- static entries for older stores (equity sets, vendor samples), whose provenance lives in their own folders;
- protected windows (`protected.FAMILIES`), which the catalog shows and never serves.
Every entry carries a research role. New historical data is EXPLORATORY unless a preregistered protocol says otherwise.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from src.data_acquisition import core, protected

ROOT = core.ROOT
OUT = core.DATA_ROOT / "CATALOG.json"
STATIC = [
    {"id": "EQUITY-ORB15-massive", "instrument": "US equities (ORB15 study set)", "provider": "Massive", "granularity": "1m",
     "path": "data/equity_orb15", "role": "BOUND_TO_STUDY", "licence": "Massive personal non-business use; see docs/DATA_RIGHTS_AND_COVERAGE.md",
     "execution_quality": "trade bars; no quotes"},
    {"id": "EQUITY-PILOT-v1", "instrument": "SPY, SMH, NVDA, JPM", "provider": "Massive", "granularity": "1m",
     "path": "data/equity_pilot_v1", "role": "BOUND_TO_STUDY", "licence": "Massive personal non-business use",
     "execution_quality": "trade bars; no quotes"},
    {"id": "FUTURES-EMA50-RECLAIM-DEV-20241101-20250314", "instrument": "ES, NQ, RTY", "provider": "Massive", "granularity": "1m",
     "path": "data/futures/ema50_reclaim_development_20241101_20250314", "start": "2024-11-01", "end": "2025-03-14",
     "role": "BOUND_TO_STUDY", "note": "check that study's use before reuse (PROJECT_MAP)", "execution_quality": "trade bars; no quotes"},
    {"id": "PROSPECTIVE-ES-NQ-M2K", "instrument": "ES, NQ, M2K", "provider": "Massive (collector)", "granularity": "1m",
     "path": "data/futures/prospective", "start": "2026-10-26", "end": None, "role": "FORWARD_EVALUATION_ONLY",
     "note": "registered forward evidence (ES/NQ study, MNQ-C1 v2); never historical research material"},
    {"id": "VENDOR-SAMPLE-firstrate-20261102", "instrument": "MNQ, MES", "provider": "FirstRate Data (free sample)",
     "granularity": "1m..1d", "path": "data/vendor_samples/firstrate_20261102", "start": "2026-10-15", "end": "2026-10-30",
     "role": "DO_NOT_USE", "licence": "private use of the subscriber; no redistribution (PROVENANCE.json)",
     "note": "inside protected 2026-H2: inspection only, never research"},
]


REUSE_DECISION = "GOLD-DATABENTO-HIST-2018-2024-REDESIGNATION-1"


def _gold_from_registry(rows: list[dict]) -> list[dict]:
    plans = {r["name"]: r["payload"] for r in rows if r.get("event_type") == "research_decision"
             and r["name"] in ("GOLD-MGC-PARTITION-PLAN-v1", "GOLD-MGC-HIST-PARTITION-PLAN-v1", "GOLD-GC-HIST-PARTITION-PLAN-v1")}
    reuse = next((r["payload"] for r in rows if r.get("event_type") == "research_decision" and r.get("name") == REUSE_DECISION), None)
    out = []
    for r in rows:
        if r.get("event_type") != "dataset_admission" or not r["name"].startswith("GOLD-"):
            continue                                   # DATA-* admissions are listed from their ADMISSION.json files
        name, p = r["name"], r.get("payload", {})
        hist = "HIST" in name
        provider = "Databento (GLBX.MDP3)" if hist else "Massive"
        plan = plans.get("GOLD-GC-HIST-PARTITION-PLAN-v1" if name.startswith("GOLD-GC") else
                         "GOLD-MGC-HIST-PARTITION-PLAN-v1" if hist else "GOLD-MGC-PARTITION-PLAN-v1", {})
        parts = plan.get("partitions") or {}
        span = (parts.get("reconciliation") if "reconciliation" in name else
                [parts.get("warm_up", [None])[0], parts.get("validation", [None, None])[1]] if hist else
                parts.get("validation") if "VALIDATION" in name else
                [parts.get("warmup", [None])[0], parts.get("development", [None, None])[1]]) or [None, None]
        out.append({"id": name, "instrument": p.get("instrument"), "provider": provider, "granularity": "1m OHLCV + definitions",
                    "start": span[0], "end": span[1],
                    "sessions": p.get("sessions"), "partitions": parts, "sealed": plan.get("sealed"),
                    "role": "CONSUMED_VALIDATION" if "history" in name else "DEVELOPMENT_OR_VALIDATION",
                    "recorded_at": r["recorded_at"], "execution_quality": "exchange trade bars; no quotes"})
        if reuse is not None and name in reuse.get("admissions", {}):
            out[-1].update(role="DEVELOPMENT_REUSED_WITH_DISCLOSURE", redesignation=REUSE_DECISION,
                           reuse_partitions=reuse["partitions_for_reuse"], excluded_hypotheses=reuse["excluded_hypotheses"],
                           disclosure="Used before as G3-QUIET v2 validation; never unseen or validation evidence")
    return out


def _new_admissions() -> list[dict]:
    out = []
    for provider in sorted(p for p in core.DATA_ROOT.iterdir() if p.is_dir() and p.name != core.QUARANTINE) \
            if core.DATA_ROOT.exists() else []:
        for a in sorted(provider.glob("*/ADMISSION.json")):
            current = json.loads(a.read_text())
            out.append(current)
            for old in sorted(a.parent.glob("ADMISSION_v*.json")):       # kept earlier versions: provenance only
                prior = json.loads(old.read_text())
                out.append({**prior, "role": f"SUPERSEDED by {current['id']}", "superseded_by": current["id"]})
    return out


def build(rows: list[dict] | None = None, futures: dict | None = None) -> dict:
    if rows is None:
        from src.research.experiment_registry import read_registry
        rows = read_registry()
    if futures is None:
        from src.arca_mcp.tools import arca_list_admitted_datasets
        futures = arca_list_admitted_datasets()
    entries = [{"id": d["id"], "instrument": d["market"], "provider": "Massive", "granularity": "1m",
                "start": d["first_session"], "end": d["last_session"], "sessions": d["evaluation_sessions"],
                "role": d["status"], "sha256": d["sha256"], "reuse": d.get("reuse"),
                "execution_quality": "exchange trade bars; no quotes"} for d in futures["datasets"]]
    entries += _gold_from_registry(rows) + STATIC + _new_admissions()
    # windows() gives the same dates as FAMILIES, and its reasons also name any recorded exposure (protected.EXPOSURES)
    windows = [{"family": f, "from": a, "to": None if b.startswith("9999") else b, "reason": why}
               for f in protected.FAMILIES for a, b, why in protected.windows(f)]
    return {"schema": "arca_historical_catalog_v1", "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "entries": entries, "protected_windows": windows,
            "rule": "Catalog entries are not authorizations: every research use still needs its own registered study."}


def search(catalog: dict, text: str) -> list[dict]:
    t = text.lower()
    return [e for e in catalog["entries"] if t in json.dumps(e).lower()]


def write(catalog: dict, out: Path | None = None) -> Path:
    out = out or OUT
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(catalog, indent=1, default=str) + "\n")
    tmp.replace(out)
    return out
