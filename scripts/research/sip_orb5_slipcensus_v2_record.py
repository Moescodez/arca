"""Record the SIP-ORB5-SLIPCENSUS-v2 outcome (once) and, on a KILL, close SIP-ORB5-LONG-v1 (owner approval 2026-12-10).

Reads only the frozen run's own outputs. Writes two registry rows at most: the trial outcome and the closure decision.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts/research"))

import sip_orb5_slipcensus_v2_run as V2  # noqa: E402
from src.backtest.gold.registry_events import record  # noqa: E402
from src.research.experiment_registry import read_registry, record_experiment_outcome  # noqa: E402

OWNER = ("2026-12-10: 'register SIP-ORB5-SLIPCENSUS-v2 as one counted measurement ... run the feed check, candidate count "
         "and census once each; record the result; a v2 KILL closes SIP-ORB5-LONG-v1; no strategy registration, "
         "no full-session bars, no push.'")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    V2.guard()
    rows = read_registry()
    if any(r.get("event_type") == "experiment_outcome" and r.get("strategy_id") == V2.TRIAL for r in rows):
        raise SystemExit("refused: the v2 outcome is already recorded")
    res = json.loads((V2.REP / "CENSUS_RESULT.json").read_text())
    fc = json.loads((V2.REP / "FEEDCHECK.json").read_text())
    pr = json.loads((V2.REP / "PREPARE.json").read_text())
    led = json.loads(V2.SPEND.read_text())
    a, b = res["results"]["A"], res["results"]["B"]
    verdict = res["verdict"]
    status = verdict.split(":")[0]
    outcome = {
        "verdict": verdict, "evaluated_at": res["evaluated_at"],
        "feed_check": {"median_cv_merged_share": fc["median_cv_merged_share"], "stocks": fc["stocks"], "pass": fc["pass"]},
        "candidates_per_session_median": pr["candidates_per_session"]["median"], "w2_eval_sessions": pr["w2_eval_sessions"],
        "census_name_days": pr["census_name_days"],
        "primary_A": {k: a[k] for k in ("triggered", "sessions_with_trigger", "real_fills", "nonfill_share", "q_over_display_share",
                                         "model_agreement", "crossed_time_share", "rt_R_mean", "rt_R_upper90_clustered", "clusters")},
        "report_only": {v: {k: res["results"][v][k] for k in ("real_fills", "nonfill_share", "model_agreement", "rt_R_mean")}
                        for v in ("B", "A_lat1s", "A_resolve")},
        "kill_lines": {"rt_mean_gt": 0.06, "rt_upper90_gt": 0.10, "nonfill_gt": 0.10, "model_agreement_lt": 0.80},
        "spend_usd": round(sum(x["quoted_usd"] for x in led), 4), "spend_ledger_entries": len(led),
        "files_sha256": {"CENSUS_RESULT.json": sha(V2.REP / "CENSUS_RESULT.json"), "FEEDCHECK.json": sha(V2.REP / "FEEDCHECK.json"),
                         "PREPARE.json": sha(V2.REP / "PREPARE.json"), "names": res["names_file_sha256"],
                         "run_script": res["script_sha256"]},
        "limitations": ["20 sessions, 26 real fills at Q_A: small sample",
                        "mbp-1 shows the top level of each venue only; deeper size is invisible, so Q_A non-fill is an upper bound",
                        "two venues (XNAS + XNYS) of the consolidated tape, about 46% of volume",
                        f"B (100 shares) also fails non-fill ({b['nonfill_share']}) and agreement ({b['model_agreement']})"],
        "consequence": "KILL closes SIP-ORB5-LONG-v1 (owner, 2026-12-10)" if status == "KILL" else "per plan v2",
    }
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    record_experiment_outcome(strategy_id=V2.TRIAL, plan_sha256=V2.PLAN_SHA, outcome=outcome, status=status,
                              source="scripts/research/sip_orb5_slipcensus_v2_record.py (main session, owner approval 2026-12-10)",
                              recorded_at=now)
    print("outcome recorded:", status)
    if status == "KILL":
        ev = record("research_decision", "SIP-ORB5-LONG-v1-CLOSED-1", {
            "strategy": "SIP-ORB5-LONG-v1", "sleeve": "A (intraday long-only US equities track, ruling row 2396)",
            "decision": "CLOSED_NOT_REGISTERED: the frozen slippage census v2 killed the entry model; no strategy trial was registered "
                        "and no strategy outcome was computed",
            "cause": verdict, "census_trial": V2.TRIAL, "plan_sha256": V2.PLAN_SHA,
            "reopen_condition": "none under this spec; any new entry model (for example a different order type) is a new versioned "
                                "proposal through the pod, counted as a new trial",
            "owner_approval": OWNER, "owner_date": "2026-12-10",
        }, source="main session, owner approval 2026-12-10")
        print("closure recorded", ev["event_id"][:12])
    print("registry rows:", sum(1 for _ in open(ROOT / "data/research/experiment_registry.jsonl")))


if __name__ == "__main__":
    main()
