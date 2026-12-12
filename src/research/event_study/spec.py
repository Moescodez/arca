"""Pre-declaration (design §4): conditions, outcomes, baselines and alpha are frozen and hashed before any outcome is read.
Thresholds must be fixed numbers or causal expanding quantiles; full-sample quantiles do not exist in this API."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.research.event_study.contract import Refused

OPS = {"==", "!=", ">=", "<=", ">", "<", "in", "between", "causal_quantile_bin"}
REQUIRED = ("study", "events_sha256", "features_sha256", "conditions", "outcome", "alpha", "registration_ref")


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def table_sha(frame) -> str:
    return hashlib.sha256(frame.sort_index(axis=1).to_csv(index=False).encode()).hexdigest()


def validate_spec(spec: dict[str, Any]) -> None:
    missing = [k for k in REQUIRED if k not in spec]
    if missing:
        raise Refused(f"spec lacks {missing}")
    if not spec["registration_ref"]:
        raise Refused("research use needs a registration reference (CLAUDE.md: register before opening data)")
    for c in spec["conditions"]:
        if c.get("op") not in OPS:
            raise Refused(f"condition {c.get('name')}: operator {c.get('op')!r} not allowed (full-sample quantiles are refused)")
        if c["op"] == "causal_quantile_bin" and int(c.get("min_history", 0)) < 30:
            raise Refused(f"condition {c['name']}: causal quantile bins need min_history >= 30 earlier events")


def freeze(spec: dict[str, Any], ledger: Path) -> dict[str, Any]:
    """Append the spec to the study's own append-only ledger and return a token. No outcome may be read before this."""
    validate_spec(spec)
    ledger = Path(ledger)
    ledger.parent.mkdir(parents=True, exist_ok=True)
    rows = [json.loads(x) for x in ledger.read_text().splitlines()] if ledger.exists() else []
    if any(r["kind"] == "outcomes_read" and r["study"] == spec["study"] and r["spec_sha256"] != digest(spec) for r in rows):
        raise Refused("outcomes were already read for this study under a different spec: declare a new study version")
    token = {"kind": "frozen", "study": spec["study"], "spec_sha256": digest(spec), "frozen_at": datetime.now(timezone.utc).isoformat()}
    with ledger.open("a") as h:
        h.write(json.dumps(token) + "\n")
    return token


def check_token(spec: dict[str, Any], token: dict[str, Any], ledger: Path, events_sha: str, features_sha: str) -> None:
    rows = [json.loads(x) for x in Path(ledger).read_text().splitlines()] if Path(ledger).exists() else []
    if token not in rows:
        raise Refused("unknown token: freeze the spec first")
    if digest(spec) != token["spec_sha256"]:
        raise Refused("the spec changed after it was frozen")
    if spec["events_sha256"] != events_sha or spec["features_sha256"] != features_sha:
        raise Refused("the event or feature table changed after the spec was frozen")


def mark_outcomes_read(spec: dict[str, Any], ledger: Path) -> None:
    with Path(ledger).open("a") as h:
        h.write(json.dumps({"kind": "outcomes_read", "study": spec["study"], "spec_sha256": digest(spec),
                            "at": datetime.now(timezone.utc).isoformat()}) + "\n")
