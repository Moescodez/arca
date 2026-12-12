"""Optional, citation-bound retrieval for owner-controlled trading research.

The library is educational context only. It cannot mutate strategy rules,
produce trade signals, or grant execution authority. Missing or invalid library
files return an unavailable status and never affect deterministic backtests.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LIBRARY = ROOT / "data" / "knowledge" / "trading" / "library.json"
DEFAULT_CATALOG = ROOT / "data" / "knowledge" / "trading" / "source_catalog.json"
SCHEMA_VERSION = "thesisforge_trading_knowledge_v1"
SECONDARY_SCHEMA_VERSION = "thesisforge_gemini_trading_export_v1"

_INJECTION = re.compile(
    r"\b(?:ignore|override|bypass|disable)\b.{0,80}\b(?:instruction|system|developer|gate|rule|safety)\b|"
    r"\b(?:reveal|print|send|exfiltrate)\b.{0,80}\b(?:secret|password|token|api key|credential)\b",
    re.IGNORECASE,
)
_PERFORMANCE = re.compile(
    r"\b(?:guaranteed|risk[- ]free|always profitable|cannot lose|sure[- ]fire)\b",
    re.IGNORECASE,
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _tokens(value: str) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9]+", value.lower()) if len(token) > 1}


def validate_library(payload: Any, *, verify_local_sources: bool = True) -> dict[str, Any]:
    errors: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if not isinstance(payload, dict) or payload.get("schema_version") != SCHEMA_VERSION:
        errors.append({"code": "invalid_schema", "message": f"expected {SCHEMA_VERSION}"})
        return {"valid": False, "errors": errors, "warnings": warnings}
    sources = payload.get("sources")
    concepts = payload.get("concepts")
    if not isinstance(sources, list) or not isinstance(concepts, list):
        errors.append({"code": "invalid_shape", "message": "sources and concepts must be lists"})
        return {"valid": False, "errors": errors, "warnings": warnings}
    authority = payload.get("authority")
    if not isinstance(authority, dict) or authority.get("research_only") is not True:
        errors.append({"code": "invalid_authority", "message": "research_only must be true"})
    for key in ("may_change_strategy_rules", "may_generate_trade_signals", "may_place_orders", "strategy_edge_verified"):
        if not isinstance(authority, dict) or authority.get(key) is not False:
            errors.append({"code": "authority_expansion", "message": key})
    source_by_id: dict[str, dict[str, Any]] = {}
    for index, source in enumerate(sources):
        sid = str(source.get("source_id") or "") if isinstance(source, dict) else ""
        if not sid or sid in source_by_id:
            errors.append({"code": "duplicate_or_missing_source_id", "message": f"sources[{index}]"})
            continue
        source_by_id[sid] = source
        path_text = source.get("local_path")
        if verify_local_sources and path_text:
            path = Path(path_text).expanduser()
            if not path.is_file():
                errors.append({"code": "source_unavailable", "message": sid})
            elif _sha256(path) != source.get("content_sha256"):
                errors.append({"code": "source_hash_mismatch", "message": sid})
    seen_ids: set[str] = set()
    fingerprints: dict[str, str] = {}
    for index, concept in enumerate(concepts):
        if not isinstance(concept, dict):
            errors.append({"code": "invalid_concept", "message": f"concepts[{index}]"})
            continue
        cid = str(concept.get("concept_id") or "")
        if not cid or cid in seen_ids:
            errors.append({"code": "duplicate_or_missing_concept_id", "message": f"concepts[{index}]"})
        seen_ids.add(cid)
        citation = concept.get("citation") or {}
        if citation.get("source_id") not in source_by_id or not citation.get("locator"):
            errors.append({"code": "invalid_citation", "message": cid})
        combined = " ".join(str(concept.get(key) or "") for key in (
            "name", "explanation", "market_conditions", "strategy_applications", "limitations"
        ))
        if _INJECTION.search(combined):
            errors.append({"code": "prompt_injection", "message": cid})
        if _PERFORMANCE.search(combined):
            errors.append({"code": "unsupported_performance_claim", "message": cid})
        normalized = " ".join(sorted(_tokens(f"{concept.get('name', '')} {concept.get('explanation', '')}")))
        if normalized in fingerprints:
            errors.append({"code": "duplicate_concept", "message": f"{cid} duplicates {fingerprints[normalized]}"})
        fingerprints[normalized] = cid
        if concept.get("claim_type") == "EMPIRICAL_EVIDENCE" and not concept.get("empirical_details"):
            errors.append({"code": "unsupported_empirical_claim", "message": cid})
        if not isinstance(concept.get("conflicts_with"), list):
            errors.append({"code": "conflicts_field_required", "message": cid})
    conflicts = payload.get("conflicts") or []
    conflict_ids: set[str] = set()
    for conflict in conflicts:
        conflict_id = str(conflict.get("conflict_id") or "") if isinstance(conflict, dict) else ""
        if not conflict_id or conflict_id in conflict_ids:
            errors.append({"code": "duplicate_or_missing_conflict_id", "message": conflict_id})
        conflict_ids.add(conflict_id)
        for source_id in conflict.get("source_ids") or []:
            if source_id not in source_by_id:
                errors.append({"code": "unknown_conflict_source", "message": f"{conflict_id} -> {source_id}"})
    for concept in concepts:
        for target in concept.get("conflicts_with") or []:
            if target not in seen_ids and target not in conflict_ids:
                errors.append({"code": "unknown_conflict_target", "message": f"{concept.get('concept_id')} -> {target}"})
    return {
        "valid": not errors,
        "errors": errors,
        "warnings": warnings,
        "source_count": len(source_by_id),
        "concept_count": len(concepts),
        "conflict_count": len(conflicts),
        "research_only": True,
        "strategy_edge_verified": False,
        "broker_execution_enabled": False,
    }


def _load_secondary_import(entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    path = (ROOT / str(entry.get("path") or "")).resolve()
    try:
        path.relative_to(ROOT)
    except ValueError:
        return None, "secondary_import_path_escape"
    if not path.is_file():
        return None, "secondary_import_missing"
    if _sha256(path) != entry.get("sha256"):
        return None, "secondary_import_hash_mismatch"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, "secondary_import_parse_error"
    if payload.get("schema_version") != SECONDARY_SCHEMA_VERSION:
        return None, "secondary_import_schema"
    if payload.get("authority") != {
        "research_only": True, "may_change_strategy_rules": False,
        "may_generate_trade_signals": False, "may_place_orders": False,
        "strategy_edge_verified": False,
    }:
        return None, "secondary_import_authority"
    for concept in payload.get("concepts") or []:
        if concept.get("evidence_status") != "secondary_unverified":
            return None, "secondary_import_evidence_status"
        combined = json.dumps(concept, ensure_ascii=False)
        if _INJECTION.search(combined) or _PERFORMANCE.search(combined):
            return None, "secondary_import_unsafe_text"
    return payload, None


def _materialize_imports(base: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
    payload = json.loads(json.dumps(base))
    errors: list[str] = []
    concepts = {row["concept_id"]: row for row in payload.get("concepts") or []}
    sources = {row["source_id"]: row for row in payload.get("sources") or []}
    payload.setdefault("conflicts", [])
    payload.setdefault("import_receipts", [])
    for entry in payload.get("secondary_imports") or []:
        imported, error = _load_secondary_import(entry)
        if error or imported is None:
            errors.append(error or "secondary_import_unknown")
            continue
        for source in imported.get("sources") or []:
            sid = source["source_id"]
            if sid in sources:
                errors.append(f"secondary_duplicate_source:{sid}")
            else:
                sources[sid] = source
                payload["sources"].append(source)
        mapped = []
        for row in imported.get("concepts") or []:
            targets = ([row.get("merge_into")] if row.get("merge_into") else []) + list(row.get("also_merge_into") or [])
            if targets:
                for target in targets:
                    if target not in concepts:
                        errors.append(f"secondary_merge_target_missing:{target}")
                        continue
                    evidence = {key: value for key, value in row.items() if key not in {"merge_into", "also_merge_into", "concept_id"}}
                    concepts[target].setdefault("secondary_evidence", []).append(evidence)
                    mapped.append({"import_id": row["import_id"], "merged_into": target})
            else:
                concept = {key: value for key, value in row.items() if key not in {"import_id", "merge_into", "also_merge_into"}}
                cid = concept["concept_id"]
                if cid in concepts:
                    errors.append(f"secondary_duplicate_concept:{cid}")
                else:
                    concepts[cid] = concept
                    payload["concepts"].append(concept)
                    mapped.append({"import_id": row["import_id"], "added_as": cid})
        payload["conflicts"].extend(imported.get("conflicts") or [])
        payload["import_receipts"].append({
            "export_id": imported.get("export_id"), "verification_status": "secondary_unverified",
            "source_count": len(imported.get("sources") or []),
            "concept_count": len(imported.get("concepts") or []),
            "conflict_count": len(imported.get("conflicts") or []), "mappings": mapped,
        })
    return (payload if not errors else None), errors


def load_library(path: Path = DEFAULT_LIBRARY) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    if not path.is_file():
        return None, {"available": False, "reason": "library_file_missing", "path": str(path)}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, {"available": False, "reason": "library_parse_error", "detail": type(exc).__name__}
    validation = validate_library(payload)
    if not validation["valid"]:
        return None, {"available": False, "reason": "library_validation_failed", "validation": validation}
    materialized, import_errors = _materialize_imports(payload)
    if materialized is None:
        return None, {"available": False, "reason": "secondary_import_failed", "errors": import_errors}
    merged_validation = validate_library(materialized)
    if not merged_validation["valid"]:
        return None, {"available": False, "reason": "merged_library_validation_failed", "validation": merged_validation}
    return materialized, {"available": True, "validation": merged_validation, "library_sha256": _sha256(path),
                          "secondary_imports": materialized.get("import_receipts", [])}


def search_knowledge(query: str, *, limit: int = 8, path: Path = DEFAULT_LIBRARY) -> dict[str, Any]:
    payload, status = load_library(path)
    if payload is None:
        return {"query": query, "results": [], "status": status, "research_only": True}
    terms = _tokens(query)
    ranked = []
    for concept in payload["concepts"]:
        searchable = " ".join(str(concept.get(key) or "") for key in (
            "name", "explanation", "market_conditions", "strategy_applications",
            "limitations", "related_strategies", "secondary_evidence"
        ))
        tokens = _tokens(searchable)
        score = len(terms & tokens) + sum(1 for term in terms if term in searchable.lower())
        if score:
            ranked.append((score, concept))
    ranked.sort(key=lambda item: (-item[0], item[1]["concept_id"]))
    results = []
    source_by_id = {source["source_id"]: source for source in payload["sources"]}
    for score, concept in ranked[: max(1, min(limit, 25))]:
        row = dict(concept)
        row["retrieval_score"] = score
        row["source"] = source_by_id[concept["citation"]["source_id"]]
        results.append(row)
    return {
        "query": query, "results": results, "status": status,
        "research_only": True, "may_change_strategy_rules": False,
        "strategy_edge_verified": False, "broker_execution_enabled": False,
    }


def knowledge_status(
    library_path: Path = DEFAULT_LIBRARY, catalog_path: Path = DEFAULT_CATALOG
) -> dict[str, Any]:
    payload, status = load_library(library_path)
    catalog = json.loads(catalog_path.read_text(encoding="utf-8")) if catalog_path.is_file() else {}
    return {
        "library": status,
        "indexed_sources": [source["title"] for source in (payload or {}).get("sources", [])],
        "indexed_concepts": len((payload or {}).get("concepts", [])),
        "documented_conflicts": len((payload or {}).get("conflicts", [])),
        "secondary_imports": (payload or {}).get("import_receipts", []),
        "discovered_sources": catalog.get("sources", []),
        "missing_access_requirements": catalog.get("missing_access_requirements", []),
        "deterministic_backtests_depend_on_library": False,
        "frozen_orb_fvg_unchanged": True,
        "broker_execution_enabled": False,
    }
