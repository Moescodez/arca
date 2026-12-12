"""Freeze and register SIP-ORB5-SLIPCENSUS-v1, and close OR15_EQUITY_MOVERS_20261025 (owner-approved 2026-12-10).

    .venv/bin/python scripts/research/sip_orb5_slipcensus_register.py

Owner, 2026-12-10: "Approved: freeze `DRAFT_SPEC_v1_r2.md` (sha256 `ab63b073…db40`) and `SLIPPAGE_CENSUS_PLAN_v1_r2.md`
(sha256 `474c92fe…cd2a`); register SIP-ORB5-SLIPCENSUS-v1 as one counted measurement with those hashes, the 20 listed
sessions and the frozen kill lines, before any data is read; ..." and "Also approved: record a disposition closing
OR15_EQUITY_MOVERS_20261025 (120 configurations, 0 executed, blocked by data) and count them in the programme's
effective N."

Idempotent: a second run finds both rows and writes nothing. Reads no market data.
"""
from __future__ import annotations

import hashlib
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.backtest.gold.registry_events import record  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

D = ROOT / "docs/research/sip_orb5_long_v1"
SPEC, PLAN = D / "DRAFT_SPEC_v1_r2.md", D / "SLIPPAGE_CENSUS_PLAN_v1_r2.md"
SPEC_SHA = "ab63b073ca24e108cbf60027e6b9b1bc00add42d92d1cac894b5be9f6bb7db40"
PLAN_SHA = "474c92fed6e32e8bbd260a235801ab8f7e23e025fdbe5f1dff02e17f8783cd2a"
TRIAL = "SIP-ORB5-SLIPCENSUS-v1"
SESSIONS = ["2025-01-02", "2025-01-22", "2025-02-07", "2025-02-26", "2025-03-17", "2025-04-03", "2025-04-23",
            "2025-05-12", "2025-05-29", "2025-06-18", "2025-07-11", "2025-07-29", "2025-08-18", "2025-09-10",
            "2025-09-29", "2025-10-17", "2025-11-05", "2025-11-21", "2025-12-11", "2025-12-31"]
KILL = {
    "kill_1": "mean RT_i > 0.06R, or day-clustered one-sided 90% upper bound > 0.10R (t, clusters-1 df), at Q_A",
    "kill_2": "entry non-fill share > 10% (shares unfilled by end of the 2 s TIF / shares ordered, triggered name-days), at Q_A",
    "kill_3": "1-minute model agreement with real fill/miss (real fill = >=50% of Q within the TIF) below 80%",
    "inconclusive": "fewer than 60 triggered name-days, or fewer than 15 sessions with a trigger",
    "inconclusive_data": "feed validation (b) fails: median per-stock CV of EQUS.MINI/Massive daily volume share > 0.25",
}
OR15_SPEC = "1abd8f29ed5e579d670f5b59dce5f2d582c03a306dfd59570add01bae3d195f6"
OWNER = ("Approved: freeze `DRAFT_SPEC_v1_r2.md` (sha256 `ab63b073…db40`) and `SLIPPAGE_CENSUS_PLAN_v1_r2.md` (sha256 "
         "`474c92fe…cd2a`); register SIP-ORB5-SLIPCENSUS-v1 as one counted measurement with those hashes, the 20 listed "
         "sessions and the frozen kill lines, before any data is read; buy Databento EQUS.MINI data in the plan's order with "
         "free re-quotes first and a hard cumulative cap of $5 (about $2.64 expected); run the feed check, the candidate "
         "count and the census once each; record the result; no strategy registration, no full-session bars, no push.")
OWNER_OR15 = ("Also approved: record a disposition closing OR15_EQUITY_MOVERS_20261025 (120 configurations, 0 executed, "
              "blocked by data) and count them in the programme's effective N. Commit locally without pushing.")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    if sha(SPEC) != SPEC_SHA or sha(PLAN) != PLAN_SHA:
        raise SystemExit("refused: a frozen file does not match its approved hash")
    for p, h in ((SPEC, SPEC_SHA), (PLAN, PLAN_SHA)):
        side = p.with_suffix(p.suffix + ".sha256")
        side.write_text(f"{h}  {p.name}\n")

    rows = registry.read_registry()
    reg = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == TRIAL]
    if reg and reg[0].get("spec_sha256") != PLAN_SHA:
        raise SystemExit("refused: the census is registered with another plan; a changed plan is a new version")
    if not reg:
        ok = registry.register_experiment(
            hypothesis=(f"{TRIAL} (Sleeve A, intraday long-only US equities track): is the realised round-trip execution cost "
                        "of SIP-ORB5-LONG-v1's 2-second stop-limit entry, stop exit and 15:55 exit at most 0.06R (90% upper "
                        "bound at most 0.10R), with at most 10% non-fill, on 20 quarantined 2025 sessions?"),
            strategy_id=TRIAL, spec_sha256=PLAN_SHA,
            parameters={"sleeve": "A (intraday long-only US equities track, separate ledger and risk budget)",
                        "kind": "counted measurement (execution-cost census), not a strategy trial", "trial_count": 1,
                        "plan_sha256": PLAN_SHA, "strategy_spec_sha256": SPEC_SHA,
                        "plan": str(PLAN.relative_to(ROOT)), "strategy_spec": str(SPEC.relative_to(ROOT)),
                        "census_sessions": SESSIONS, "quarantine": "the 20 census sessions are excluded from every SIP-ORB5 evaluation",
                        "kill_lines": KILL, "sizes": {"Q_A": "floor($400 / R)", "Q_B": 100}, "tif_seconds": 2,
                        "latency_ms": {"primary": 250, "stress": 1000},
                        "data": {"vendor": "Databento", "dataset": "EQUS.MINI", "cap_usd_cumulative": 5.0},
                        "red_team": "reports/research/sip_orb5_long_v1/RED_TEAM_PRE_REG_v1.md (CLEARED-WITH-FIXES; fixes in r2)",
                        "owner_ruling": "SLEEVE-RULING-INTRADAY-EQUITIES-LONG-1 (row 2396)", "owner_approval": OWNER},
            instrument="US common stocks: SIP-ORB5-LONG-v1 top-10 names on 20 census sessions (EQUS.MINI)",
            timeframe="mbp-1 (event) and 1min", partition="20 quarantined 2025 sessions (listed); lookback 2024-12-09..2025-12-31 signal inputs only",
            status="registered", timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            source="scripts/research/sip_orb5_slipcensus_register.py")
        if not ok:
            raise SystemExit("census registration was not written")
    print(TRIAL, "registered" if not reg else "already registered")

    or15 = [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("spec_sha256") == OR15_SPEC]
    if len(or15) != 120:
        raise SystemExit(f"refused: expected 120 OR15 equity registrations, found {len(or15)}")
    ids = sorted(r["experiment_id"] for r in or15)
    outcomes = [r for r in rows if r.get("event_type") == "experiment_outcome" and r.get("experiment_id") in set(ids)]
    ev = record("research_decision", "OR15_EQUITY_MOVERS_20261025-DISPOSITION-1", {
        "instrument": "US common stocks (OR15 equity family)",
        "sleeve": "none recorded at registration (pre-dates the 2026-12-02 two-sleeve charter); closed",
        "family_id": "OR15_EQUITY_MOVERS_20261025", "spec_sha256": OR15_SPEC,
        "configurations": 120, "executed": 0, "outcomes_before_this_row": len(outcomes),
        "experiment_ids_sha256": hashlib.sha256("\n".join(ids).encode()).hexdigest(),
        "disposition": "CLOSED_BLOCKED_BY_DATA: no configuration was executed; no performance was calculated; not a zero result",
        "evidence": ["reports/equity_orb15/batch_status.json", "reports/equity_orb15/plain_english_report.md"],
        "programme_trial_count": "all 120 count as programme trials for G4/G5 effective-N purposes (no return series exists, "
                                 "so they enter as raw trials, not through the correlation estimator)",
        "owner_approval": OWNER_OR15, "owner_date": "2026-12-10",
        "found_by": "SIP-ORB5 pre-registration red team, 2026-12-10",
    }, source="main session, owner approval 2026-12-10")
    print("OR15 disposition", ev["event_id"][:12])
    n = sum(1 for _ in open(ROOT / "data/research/experiment_registry.jsonl"))
    print("registry rows:", n)


if __name__ == "__main__":
    main()
