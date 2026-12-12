"""Append-only metadata correction: TF-MNQ-FOMCC-v1's research_decision rows say instrument "MGC".

The runner records its decisions through `src/backtest/gold/registry_events.record`, which writes
`payload.get("instrument", "MGC")` when the payload has none. The study is MNQ economics on NQ bars, as its four
`experiment_registration` rows already say ("MNQ (NQ bars)"). The original rows are left unchanged. This event
points at each one by event_id and checksum. Idempotent: a second run appends nothing.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/record_fomcc_instrument_correction.py
"""
from __future__ import annotations

import hashlib
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research.experiment_registry import append_event, read_registry  # noqa: E402

NAME = "TF-MNQ-FOMCC-v1-INSTRUMENT-CORRECTION-1"
STUDY = "TF-MNQ-FOMCC-v1"
EXPECTED = {f"{STUDY}-{s}-1" for s in ("APPROVAL", "BINDING", "RUN", "INDEPENDENT-CHECK", "DISPOSITION")}


def main() -> int:
    rows = read_registry()                                            # verifies the checksum chain
    wrong = [r for r in rows if r.get("event_type") == "research_decision" and str(r.get("name", "")).startswith(STUDY + "-")
             and r.get("instrument") == "MGC"]
    names = {r["name"] for r in wrong}
    if names != EXPECTED:
        raise SystemExit(f"refused: expected {sorted(EXPECTED)}, found {sorted(names)}")
    registered = sorted({r.get("instrument") for r in rows if r.get("event_type") == "experiment_registration"
                         and STUDY in str(r.get("strategy_id", "")) + str(r.get("strategy_version", "")) + str(r.get("hypothesis_id", ""))
                         } - {None})
    event = {"event_id": hashlib.sha256(NAME.encode()).hexdigest(), "event_type": "experiment_correction", "name": NAME,
             "strategy_id": STUDY, "recorded_at": datetime.now(timezone.utc).isoformat(),
             "field": "instrument", "recorded_value": "MGC", "corrected_value": "MNQ (NQ bars)",
             "price_data_instrument": "NQ", "contract_economics": "MNQ: $2 a point, tick 0.25 ($0.50), $1.22 round-trip fees",
             "registrations_say": registered,
             "corrects": [{"name": r["name"], "event_id": r["event_id"], "event_checksum": r["event_checksum"]} for r in wrong],
             "correction": ("Metadata only. These research_decision rows were written by the gold recorder, which defaults the "
                            "instrument to MGC. No gold data was used and no figure, verdict or disposition changes. "
                            "The original rows stay in the registry unchanged."),
             "cause": "src/backtest/gold/registry_events.record: payload.get('instrument', 'MGC')",
             "broker_execution_enabled": False}
    if append_event(event):
        print("appended", NAME, "covering", len(wrong), "rows; registrations say", registered)
    else:
        print("already present", NAME)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
