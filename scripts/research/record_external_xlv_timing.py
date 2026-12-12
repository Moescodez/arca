"""Append one research_decision recording the verified disposition of ChatGPT's XLV RSI timing study (2026-11-15).

Not a trial registration: the study was external, exploratory and already run. Idempotent: the event id is derived from
the name, so a second run appends nothing. Fails closed if the ARCA snapshot or the study's evidence hashes changed.
Run: OMP_NUM_THREADS=1 .venv/bin/python scripts/research/record_external_xlv_timing.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research.experiment_registry import append_event  # noqa: E402

NAME = "EXTERNAL-CHATGPT-XLV-RSI-TIMING-2026-11-15"
SNAPSHOT = ROOT / "reports/research/external/chatgpt_arca_options_historical_20261114"
STUDY = SNAPSHOT / "exact_random_timing_20261115"
DISPOSITION = ROOT / "docs/research/xlv_rsi_timing/DISPOSITION_2026-11-15.md"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> int:
    manifest = json.loads((SNAPSHOT / "SNAPSHOT_MANIFEST.json").read_text())
    changed = [rel for rel, digest in manifest["sha256"].items() if sha(SNAPSHOT / rel) != digest]
    study_hashes = json.loads((STUDY / "final_artifact_hashes.json").read_text())
    pairs = study_hashes.items() if all(isinstance(v, str) for v in study_hashes.values()) else []
    study_changed = [name for name, digest in pairs if sha(STUDY / name) != digest]
    if changed or study_changed or manifest.get("copy_mismatches"):
        raise SystemExit(f"refused: evidence changed {changed[:3]} {study_changed[:3]}")
    event = {
        "event_id": hashlib.sha256(NAME.encode()).hexdigest(), "event_type": "research_decision", "name": NAME,
        "strategy_id": "external-chatgpt-xlv-rsi-only-timing-v3", "instrument": "AMEX:XLV (one share, long only)",
        "recorded_at": datetime.now(timezone.utc).isoformat(), "status": "NO SUPPORTED INCREMENTAL RSI TIMING EDGE",
        "scope": "exact RSI-only rule (rounded RSI14 <= 75, Friday confirmed signal, next-open entry/exit, caps 30/60/80); "
                 "XLV 2000-2014 and 2000-04 / 2005-09 / 2010-14; underlying one-share returns, not options",
        "result": {"cases": 6, "cost_cells": 12, "independent_comparisons": 6, "random_schedules": 3600,
                   "min_raw_upper_tail_p": 0.4659, "holm_adjusted_all": 1.0, "verdict_all_cells": "FAIL"},
        "verification": ["56/56 study artifact hashes match", "tail ranks, p-values, Holm and fee arithmetic recomputed "
                         "from all_random_returns.csv: all match", "sampler and native admission PASS as recorded, not re-executed",
                         "no look-ahead found: SPY lookahead_off, confirmed bars, next-open fills"],
        "limitations": ["base and stress cells share ranks (6 independent tests)", "RSI gate non-binding in cases 3-6 "
                        "(equals unfiltered Friday benchmark)", "89-95% exposure limits power", "retrospective calendar conditioning",
                        "rule selected after prior exploration of the same history", "no options-contract economics"],
        "consumed_history": "XLV and SPY daily 2000-2025 examined for single-ETF timing rules by the ChatGPT family (T, S, R filters)",
        "not_a_trial_registration": True, "rerun": False,
        "evidence": {"original": "~/Documents/ChatGPT/Investing/ARCA_Options_Historical_20261114/exact_random_timing_20261115",
                     "snapshot": str(SNAPSHOT.relative_to(ROOT)), "snapshot_manifest_sha256": sha(SNAPSHOT / "SNAPSHOT_MANIFEST.json"),
                     "final_artifact_hashes_sha256": sha(STUDY / "final_artifact_hashes.json"),
                     "all_random_returns_sha256": sha(STUDY / "all_random_returns.csv"), "case_status_sha256": sha(STUDY / "case_status.csv")},
        "source": str(DISPOSITION.relative_to(ROOT)), "source_sha256": sha(DISPOSITION), "broker_execution_enabled": False,
    }
    print("appended" if append_event(event) else "already present", NAME)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
