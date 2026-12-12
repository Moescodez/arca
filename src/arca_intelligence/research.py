"""Strategy record, registry and document reads. Read only; every figure comes from a saved file."""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]


def _shown(path: Path) -> str:
    """A record path as shown and cited: repository-relative; as is when it lies elsewhere (the test suite's
    copy-on-write clone of reports/), instead of raising."""
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)
RESEARCH = ROOT / "reports/futures/claude_research"
RECORD = RESEARCH / "strategy_market_record_v1/record.json"
RUN_STUDIES = ("mnq_htf_v2", "mes_htf_v2")
DOC_ROOTS = (ROOT / "docs", RESEARCH, ROOT / "reports/futures/trade_first")
# Never served: these folders have held credentials or are not research records.
DOC_DENY = ("prospective", "logs", "inputs", "raw", ".venv", "node_modules")
MAX_DOC_CHARS = 200_000

FAMILY_CODES = {
    "A": "Opening-range breakout (A family)",
    "B": "Breakout and retest (B family)",
    "C": "Trend continuation (C family)",
}


def _read(path: Path) -> Any:
    return json.loads(path.read_text())


def record() -> dict[str, Any]:
    if not RECORD.exists():
        raise FileNotFoundError("Record not built. Run scripts/build_strategy_market_record.py.")
    body = _read(RECORD)
    return body


def stage(row: dict[str, Any]) -> str:
    """Evidence stage, from the row's own fields. Never upgrades a row beyond what it states.

    Independent validation requires the row's `validation` field itself to say so. The
    `independent_validation` field can hold a plan that was never executed (MNQ-C1's frozen
    preregistration), which is not validation.
    """
    validation = (row.get("validation") or "").upper()
    if "INDEPENDENT" in validation and "DEVELOPMENT" not in validation:
        return "independent_validation"
    source = (row.get("source") or "").lower()
    if "survey" in source or "behaviour" in source:
        return "discovery"
    if "pilot" in source:
        return "pilot"
    return "development"


def strategy_rows(market: str | None = None, family: str | None = None, model: str | None = None) -> dict[str, Any]:
    body = record()
    rows = []
    for row in body["rows"]:
        if market and row["market"] != market:
            continue
        if family and row["family"] != family:
            continue
        if model and row["execution_model"] != model:
            continue
        flags = []
        if (row.get("trades") or 0) < 30:
            flags.append("SMALL_SAMPLE")
        if row.get("stress_net_usd") is None:
            flags.append("STRESS_NOT_RUN")
        if row.get("execution_model") == "tradingview_native":
            flags.append("NATIVE_LOOKAHEAD_WARNING")
        if (row.get("reproducibility") or "").startswith("No receipt"):
            flags.append("NO_REPRODUCTION_RECEIPT")
        rows.append({**row, "stage": stage(row), "flags": flags})
    return {"created_at": body["created_at"], "classification": body["classification"], "registrations_total": body["registrations_total"],
            "counts_by_model": body["counts_by_model"], "counts_by_tier": body["counts_by_tier"], "coverage": body["coverage"],
            "not_admitted": body["not_admitted"], "protected": body["protected"], "answers": body.get("answers"),
            "facets": {"markets": sorted({r["market"] for r in body["rows"]}), "families": sorted({r["family"] for r in body["rows"]}),
                       "models": sorted({r["execution_model"] for r in body["rows"]})},
            "rows": rows, "source": _shown(RECORD)}


def saved_runs() -> list[dict[str, Any]]:
    """Saved, sealed runs whose trades can be drawn on a chart."""
    out = []
    for study in RUN_STUDIES:
        folder = RESEARCH / study / "runs"
        if not folder.exists():
            continue
        verification = RESEARCH / study / "verification.json"
        verified = verification.exists() and _read(verification).get("verification") == "PASSED"
        for run in sorted(p for p in folder.iterdir() if (p / "card.json").exists()):
            match = re.match(r"TF-CLAUDE-HTF-([A-Z0-9]+)-([A-Z_]+)-(\d+)-(\dR)-(v\d+)$", run.name)
            out.append({"run_ref": f"{study}/{run.name}", "study": study, "id": run.name, "verified": verified,
                        "market": match.group(1) if match else None, "family": match.group(2) if match else None,
                        "timeframe": match.group(3) if match else None, "exit": match.group(4) if match else None})
    return out


def markers(run_ref: str) -> dict[str, Any]:
    from src.arca_mcp import tools
    if run_ref not in {r["run_ref"] for r in saved_runs()}:
        raise KeyError("Unknown run")
    trades, offset = [], 0
    while True:
        page = tools.arca_get_trade_ledger(run_ref, offset, tools.MAX_PAGE)
        trades.extend(page["trades"])
        offset += tools.MAX_PAGE
        if offset >= page["total"]:
            break
    keep = ("session", "contract", "direction", "signal_time", "entry_time", "exit_time", "entry", "initial_stop", "target", "exit",
            "exit_reason", "quantity", "fees", "net_pnl", "net_r", "ambiguous_stop_target", "cumulative_net")
    return {"run_ref": run_ref, "simulated": True, "verified_by": "src/arca_mcp/tools.py _load_run (CHECKSUMS.json + verification.json)",
            "trades": [{k: t.get(k) for k in keep} for t in trades]}


# ---------------------------------------------------------------- registry and documents

_doc_index: dict[str, Any] = {"at": 0.0, "docs": []}
_doc_lock = threading.Lock()


def _allowed(path: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    if resolved.suffix.lower() != ".md" or not resolved.is_file():
        return False
    if not resolved.is_relative_to(ROOT):                # outside the repository: refused, never an existence oracle
        return False
    if any(part in DOC_DENY for part in resolved.relative_to(ROOT).parts):
        return False
    return any(resolved.is_relative_to(root.resolve()) for root in DOC_ROOTS)


def documents() -> list[dict[str, Any]]:
    with _doc_lock:
        if time.time() - _doc_index["at"] < 120:
            return _doc_index["docs"]
        docs = []
        for root in DOC_ROOTS:
            if not root.exists():
                continue
            for path in root.rglob("*.md"):
                if not _allowed(path):
                    continue
                text = path.read_text(errors="replace")[:MAX_DOC_CHARS]
                title = next((line.lstrip("# ").strip() for line in text.splitlines() if line.startswith("#")), path.stem)
                rel = str(path.relative_to(ROOT))
                docs.append({"path": rel, "title": title, "chars": len(text), "modified": path.stat().st_mtime,
                             "area": "research report" if rel.startswith("reports/") else "documentation", "_text": text})
        _doc_index.update(at=time.time(), docs=docs)
        return docs


def read_document(rel: str) -> dict[str, Any]:
    path = ROOT / rel
    if not _allowed(path):
        raise PermissionError("Only Markdown research documents under docs/ and reports/futures/ are readable")
    text = path.read_text(errors="replace")
    return {"path": rel, "text": text[:MAX_DOC_CHARS], "truncated": len(text) > MAX_DOC_CHARS}


def _terms(query: str) -> list[str]:
    return [t for t in re.findall(r"[a-z0-9][a-z0-9_.\-]+", query.lower()) if len(t) > 1]


def _snippet(text: str, terms: list[str], width: int = 220) -> str:
    low = text.lower()
    hits = [low.find(t) for t in terms if low.find(t) >= 0]
    start = max(0, min(hits) - 60) if hits else 0
    plain = re.sub(r"[#*`>|]+", " ", text[start:start + width + 40])
    return re.sub(r"\s+", " ", plain).strip()[:width]


def search(query: str, kinds: tuple[str, ...] = ("record", "registry", "document"), limit: int = 40) -> dict[str, Any]:
    from src.research import experiment_registry as registry
    terms = _terms(query)
    results: list[dict[str, Any]] = []
    if not terms:
        return {"query": query, "results": []}

    def score(text: str) -> int:
        low = text.lower()
        return sum(low.count(t) for t in terms) + (5 if all(t in low for t in terms) else 0)

    if "record" in kinds and RECORD.exists():
        for row in record()["rows"]:
            text = " ".join(str(row.get(k, "")) for k in ("market", "family", "strategy", "experiment_id", "execution_model", "disposition", "window"))
            s = score(text)
            if s:
                results.append({"kind": "record", "id": row["experiment_id"], "title": f"{row['strategy']} · {row['market']}",
                                "snippet": f"{row['execution_model']}, {row['trades']} trades, net ${row['net_usd']:,.0f}, {row['disposition']}",
                                "citation": _shown(RECORD), "score": s * 3, "date": row.get("window")})
    if "registry" in kinds:
        for row in registry.read_registry():
            text = " ".join(str(row.get(k, "")) for k in ("strategy_id", "instrument", "hypothesis", "event_type", "status", "dataset_partition"))
            s = score(text)
            if s:
                results.append({"kind": "registry", "id": row.get("experiment_id"), "title": f"{row.get('strategy_id')} · {row['event_type']}",
                                "snippet": (row.get("hypothesis") or row.get("status") or row.get("historical_status") or "")[:220],
                                "citation": f"registry:{row.get('event_id', '')[:16]}", "score": s * 2, "date": row.get("recorded_at"),
                                "source": row.get("source")})
    if "document" in kinds:
        for doc in documents():
            s = score(doc["title"]) * 4 + min(score(doc["_text"]), 40)
            if s:
                results.append({"kind": "document", "id": doc["path"], "title": doc["title"], "snippet": _snippet(doc["_text"], terms),
                                "citation": doc["path"], "score": s, "date": time.strftime("%Y-%m-%d", time.localtime(doc["modified"]))})
    results.sort(key=lambda r: (-r["score"], r["title"]))
    return {"query": query, "terms": terms, "total": len(results), "results": results[:limit]}


def registry_events(strategy: str | None = None, event_type: str | None = None, offset: int = 0, limit: int = 100) -> dict[str, Any]:
    from src.research import experiment_registry as registry
    rows = list(reversed(registry.read_registry()))
    if strategy:
        rows = [r for r in rows if strategy.lower() in (r.get("strategy_id") or "").lower()]
    if event_type:
        rows = [r for r in rows if r["event_type"] == event_type]
    keep = ("event_type", "strategy_id", "experiment_id", "event_id", "event_checksum", "previous_checksum", "recorded_at", "experiment_timestamp",
            "historical_status", "status", "instrument", "timeframe", "dataset_partition", "hypothesis", "source", "spec_sha256")
    page = [{k: r.get(k) for k in keep if r.get(k) is not None} for r in rows[offset:offset + min(limit, 200)]]
    return {"total": len(rows), "offset": offset, "newest_first": True, "events": page}
