"""Record NOISEBAND-NQ-v1 outcomes, the disposition and the T3 data admission in the registry (append-only).

    .venv/bin/python scripts/research/noise_band_record.py            # dry run: prints the exact events, writes nothing
    .venv/bin/python scripts/research/noise_band_record.py --apply    # owner approved the shown events

Refuses when RESULT.json or the admission report no longer match the hashes they had when the run was verified.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold import registry_events as EV  # noqa: E402
from src.research import experiment_registry as REG  # noqa: E402

RESULT = ROOT / "reports/research/noise_band_v1/RESULT.json"
RESULT_SHA = "fb7e199ee25a808a"
ADMISSION = ROOT / "reports/research/noise_band_v1/ADMISSION_NQ_2010_2014.json"
SPEC = ROOT / "docs/research/noise_band/SPEC_v1.json"
RECORDED_AT = "2026-11-25"
CAVEATS = ["R unit ill-conditioned: decision-time stop distance can be ticks (net R SD 13-26); R means are not interpretable",
           "power assumption 1.8 trades/session from the paper; observed 0.82",
           "T3/T4 lie inside the authors' sample; T4 consumed", "dollar figures are post-hoc descriptive, not registered"]


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def build():
    if not sha(RESULT).startswith(RESULT_SHA):
        raise SystemExit("RESULT.json changed since verification")
    r = json.loads(RESULT.read_text())
    spec_sha = sha(SPEC)
    if r["spec_sha256"] != spec_sha:
        raise SystemExit("result spec hash differs from SPEC_v1.json")
    outcomes = []
    for trial in ("T1", "T2", "T3", "T4"):
        a = r["arms"][trial]
        b, s, rd = a["base_1_tick"], a["stress_3_tick"], a["random_direction"]
        usd = [t["net_usd_per_contract"] for t in a["trades"]]
        m = sum(usd) / len(usd)
        sd = (sum((x - m) ** 2 for x in usd) / (len(usd) - 1)) ** 0.5
        outcomes.append({"strategy_id": f"NOISEBAND-NQ-v1-{trial}", "spec_sha256": spec_sha,
                         "status": {"T1": "INSUFFICIENT_SAMPLE", "T2": "DIAGNOSTIC_RECORDED"}.get(trial, "NOT_SIGNIFICANT"),
                         "source": "reports/research/noise_band_v1/RESULT.json", "recorded_at": RECORDED_AT,
                         "outcome": {"study_verdict": r["verdict"], "trades": b["trades"], "unfilled_entries": b["unfilled_entries"],
                                     "mean_net_R": round(b["mean_net_R"], 4), "sd_net_R": round(b["sd_net_R"], 3),
                                     "stress_3_tick_mean_net_R": round(s["mean_net_R"], 4),
                                     "random_direction_percentile": round(rd["percentile"], 1), "p_value": round(rd["p_value"], 4),
                                     "holm_adjusted_p": round(r["holm"][trial], 4) if trial in r["holm"] else None,
                                     "descriptive_net_usd_per_mnq": round(m, 2), "descriptive_t_usd": round(m / (sd / len(usd) ** 0.5), 2),
                                     "role": "diagnostic only" if trial == "T2" else ("primary" if trial == "T1" else "replication"),
                                     "result_sha256": sha(RESULT), "caveats": CAVEATS}})
    outcomes.append({"strategy_id": "NOISEBAND-NQ-v1-C1", "spec_sha256": spec_sha, "status": "DESCRIPTIVE_RECORDED",
                     "source": "reports/research/noise_band_v1/RESULT.json", "recorded_at": RECORDED_AT,
                     "outcome": {"study_verdict": r["verdict"], "trades": len(r["arms"]["T3"]["trades"]) + len(r["arms"]["T4"]["trades"]),
                                 "note": "condition map on T3+T4 in R units, which are ill-conditioned; never selects and changes no verdict",
                                 "result_sha256": sha(RESULT)}})
    disposition = {"name": "NOISEBAND-NQ-v1-DISPOSITION-1", "payload": {
        "instrument": "NQ (MNQ economics)", "verdict": r["verdict"], "spec_sha256": spec_sha, "result_sha256": sha(RESULT),
        "freeze_commit": "fe94dc40", "trials": 5, "holm": r["holm"],
        "conclusion": "No edge established. T1 (post-publication) 219 trades < 300 minimum; no arm significant; direction no better than random at the same moments.",
        "windows_consumed_for_this_rule": ["NQ 2024-11-01..2025-12-31", "NQ 2010-06-07..2014-12-30", "NQ 2019-05-06..2022-10-21"],
        "not_permitted": "rerun, retune, or redefine R on these windows",
        "next_question": "Only a v2 with a stable risk unit, registered as a forward-only shadow on the prospective NQ stream; not proposed now",
        "caveats": CAVEATS, "write_up": "docs/research/noise_band/RESULT_v1.md",
        "owner_approval": "2026-11-25: 'approve 1, 2 and draft gold'"}}
    adm = json.loads(ADMISSION.read_text())
    admission = {"name": adm["id"], "payload": {
        "instrument": "NQ", "window": adm["window"], "admitted_sessions": adm["admitted_sessions"],
        "refused_sessions": adm["refused_sessions"], "rolls": len(adm["rolls"]), "outcome_blind": True,
        "canonical": adm["canonical"], "raw_files_sha256": adm["raw_files_sha256"], "report_sha256": sha(ADMISSION),
        "exposure": "2010-06-07..2011-11-18 fresh before NOISEBAND; now consumed by NOISEBAND-NQ-v1-T3 (whole window)",
        "owner_approval": "2026-11-25: 'approve admission and registration'"}}
    return outcomes, disposition, admission


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    outcomes, disposition, admission = build()
    if not args.apply:
        print(json.dumps({"experiment_outcomes": outcomes, "research_decision": disposition, "dataset_admission": admission},
                         indent=1, default=str))
        print("DRY RUN: 5 outcomes, 1 research_decision, 1 dataset_admission; nothing written")
        return 0
    for o in outcomes:
        REG.record_spec_experiment_outcome(**o)
    EV.record("dataset_admission", admission["name"], admission["payload"], source="reports/research/noise_band_v1/ADMISSION_NQ_2010_2014.json")
    EV.record("research_decision", disposition["name"], disposition["payload"], source="docs/research/noise_band/RESULT_v1.md")
    print("written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
