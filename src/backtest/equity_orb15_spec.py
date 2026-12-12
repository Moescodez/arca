"""Frozen adapter for the proposed ORB15 U.S.-equity research specification.

The downloaded JSON is source material, not an engine configuration.  This
module validates its declared search budget and resolves only the local facts
that must be fixed before returns are inspected.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd

from src.backtest.futures_acquisition import ROOT


DEFAULT_SPEC = Path.home().joinpath("Downloads/ORB15_Research_Spec.json")
DEFAULT_RULEBOOK = Path.home().joinpath("Downloads/ORB15_Research_Rulebook.txt")
DEFAULT_PROMPT = Path.home().joinpath("Downloads/Codex_Implementation_Prompt.txt")
OUT = ROOT / "reports" / "equity_orb15"
DATA = ROOT / "data" / "equity_orb15" / "massive"
FROZEN_AT = "2026-10-25T00:00:00-04:00"
EXPLICIT_TICKER_EXCLUSIONS = ["NVDA"]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def canonical_hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()


def load_source_spec(path: Path = DEFAULT_SPEC) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("document_id") != "THESISFORGE_OR15_EQUITY_MOVERS_RESEARCH_20261025":
        raise ValueError("unexpected ORB15 source specification")
    configs = payload.get("stage_1_configuration_manifest") or []
    if len(configs) != 120 or len({row["id"] for row in configs}) != 120:
        raise ValueError("source manifest must contain 120 unique configurations")
    core = [row for row in configs if row["strategy"] in {
        "CLOSE_BREAKOUT", "BREAK_RETEST", "ORB_FVG_RETURN"
    }]
    benchmarks = [row for row in configs if row["strategy"] == "TRIGGER_BREAKOUT"]
    auxiliaries = [row for row in configs if row["strategy"] in {
        "FALSE_OR_BREAK_RECLAIM", "PRIOR_LEVEL_SWEEP_RECLAIM",
        "PRIOR_LEVEL_POLARITY_RETEST",
    }]
    if (len(core), len(benchmarks), len(auxiliaries)) != (108, 9, 3):
        raise ValueError("source manifest search-budget composition is invalid")
    return payload


def development_sessions() -> list[str]:
    """Use only the already exposed development-session artifact.

    The file contains one row per configuration/scenario/session.  Reading it
    avoids opening validation or holdout market data merely to recover dates.
    """
    path = ROOT / "reports/futures/indicator_filter_experiment/sessions.csv"
    frame = pd.read_csv(path, usecols=["session"])
    sessions = sorted(frame["session"].dropna().astype(str).unique().tolist())
    if len(sessions) != 199 or sessions[0] != "2025-03-17" or sessions[-1] != "2026-01-02":
        raise ValueError("development session boundary no longer matches frozen evidence")
    return sessions


def strategy_catalog(source: dict[str, Any]) -> list[dict[str, Any]]:
    catalog: list[dict[str, Any]] = []
    for strategy in source["strategies"]:
        catalog.append({
            **strategy,
            "versioned_id": f"orb15-equity-{strategy['id'].lower().replace('_', '-')}-v1",
            "provenance": "NEW_RESEARCH_VARIANT",
            "frozen_original_preserved": True,
        })
    catalog.extend([
        {
            "id": "LOCAL_ORB_FVG_SIGNAL_PROTOTYPE",
            "versioned_id": "orb-fvg",
            "provenance": "EXISTING_IMPLEMENTATION",
            "source": "src/strategies/orb_fvg_strategy.py",
            "status": "PRESERVED_NOT_REUSED_AS_NEW_DEFINITION",
            "unconfirmed_fields": [
                "historical decision timestamp (uses wall clock)",
                "documented pullback entry versus returned breakout entry",
                "portfolio sizing and costed historical fills",
            ],
        },
        {
            "id": "FROZEN_FUTURES_ORB_FVG",
            "versioned_id": "orb-fvg-futures-v1",
            "provenance": "USER_SPECIFIED",
            "source": "src/backtest/orb_fvg_spec.py",
            "status": "PRESERVED_SEPARATELY_NOT_MODIFIED",
        },
    ])
    return catalog


def resolved_manifest(spec_path: Path = DEFAULT_SPEC) -> dict[str, Any]:
    source = load_source_spec(spec_path)
    sessions = development_sessions()
    resolved = {
        "schema_version": "equity_orb15_resolved_manifest_v1",
        "family_id": source["experiment"]["family_id"],
        "frozen_at": FROZEN_AT,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "source_document_id": source["document_id"],
        "source_sha256": sha256_file(spec_path),
        "rulebook_sha256": sha256_file(DEFAULT_RULEBOOK),
        "implementation_prompt_sha256": sha256_file(DEFAULT_PROMPT),
        "governing_request_precedence": "The user's pasted request governs; downloaded files are proposed source definitions.",
        "partition": {
            "name": "development_only",
            "start": sessions[0],
            "end": sessions[-1],
            "eligible_full_sessions": len(sessions),
            "sessions_sha256": canonical_hash(sessions),
            "validation": "SEALED_NOT_READ",
            "holdout": "SEALED_NOT_READ",
        },
        "risk_policy_resolution": {
            "resolution": "JSON_HYPOTHETICAL_FALLBACK",
            "reason": "The current local equity portfolio policy is daily, percentage-sized, and lacks complete intraday pending-order, capacity, locate, and fee rules.",
            **source["risk_and_execution"]["fallback_paper_account"],
        },
        "execution_policy": {
            **source["risk_and_execution"]["fallback_ohlcv_model"],
            "tick_usd": 0.01,
            "sec_taf_and_borrow_costs": "UNAVAILABLE_NOT_FABRICATED",
            "short_scope": "BLOCKED_WITHOUT_POINT_IN_TIME_LOCATE_AND_BORROW_COSTS",
        },
        "explicit_ticker_exclusions": EXPLICIT_TICKER_EXCLUSIONS,
        "provider": "Massive REST API using existing local credentials",
        "provider_incremental_cost_usd": 0,
        "broker_execution_enabled": False,
        "stage_1_configuration_count": 120,
        "maximum_stage_2_configuration_count": 15,
        "cost_scenarios": source["risk_and_execution"]["scenarios"],
        "configuration_manifest": source["stage_1_configuration_manifest"],
    }
    resolved["resolved_manifest_sha256"] = canonical_hash({
        key: value for key, value in resolved.items()
        if key not in {"generated_at", "resolved_manifest_sha256"}
    })
    return resolved


def write_frozen_inputs(spec_path: Path = DEFAULT_SPEC) -> dict[str, Any]:
    OUT.mkdir(parents=True, exist_ok=True)
    source = load_source_spec(spec_path)
    manifest = resolved_manifest(spec_path)
    (OUT / "strategy_catalog.json").write_text(
        json.dumps({"strategies": strategy_catalog(source)}, indent=2) + "\n", encoding="utf-8"
    )
    (OUT / "frozen_experiment_manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest

