"""Freeze and register SIP-ORB5-SLIPCENSUS-v2 (owner-approved 2026-12-10). Reads no market data. Idempotent.

    .venv/bin/python scripts/research/sip_orb5_slipcensus_v2_register.py
"""
from __future__ import annotations

import hashlib
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import experiment_registry as registry  # noqa: E402

D = ROOT / "docs/research/sip_orb5_long_v1"
PLAN = D / "SLIPPAGE_CENSUS_PLAN_v2.md"
PLAN_SHA = "18fe172063032ac0302fecd3e687fbddde594d18d5c236f47b38e7014eada8a5"
PINNED = {"SLIPPAGE_CENSUS_PLAN_v1_r2.md": "474c92fed6e32e8bbd260a235801ab8f7e23e025fdbe5f1dff02e17f8783cd2a",
          "DRAFT_SPEC_v1_r2.md": "ab63b073ca24e108cbf60027e6b9b1bc00add42d92d1cac894b5be9f6bb7db40"}
TRIAL = "SIP-ORB5-SLIPCENSUS-v2"
SESSIONS = ["2025-01-02", "2025-01-22", "2025-02-07", "2025-02-26", "2025-03-17", "2025-04-03", "2025-04-23",
            "2025-05-12", "2025-05-29", "2025-06-18", "2025-07-11", "2025-07-29", "2025-08-18", "2025-09-10",
            "2025-09-29", "2025-10-17", "2025-11-05", "2025-11-21", "2025-12-11", "2025-12-31"]
KILL = {
    "kill_1": "mean RT_i > 0.06R, or day-clustered one-sided 90% upper bound > 0.10R (t, clusters-1 df), at Q_A",
    "kill_2": "entry non-fill share > 10% (shares unfilled by end of the 2 s TIF / shares ordered, triggered name-days), at Q_A",
    "kill_3": "1-minute model agreement with real fill/miss (real fill = >=50% of Q within the TIF) below 80%",
    "inconclusive": "fewer than 60 triggered name-days, or fewer than 15 sessions with a trigger",
    "inconclusive_data_feed": "gate (b'): median per-stock population CV of merged (ITCH+PILLAR)/Massive daily volume share "
                              "over the 13 December 2024 gate sessions (>=9 present) > 0.25",
    "inconclusive_data_crossed": "crossed merged states cover more than 2% of total fill-window time",
    "aborted_budget": "census data (C) re-quoted on the real names does not fit in the remaining $12 cap; no subset bought",
    "consequence_of_kill": "a v2 KILL (kill lines 1-3) closes SIP-ORB5-LONG-v1; no further feed",
}
OWNER = ("Approved: freeze `SLIPPAGE_CENSUS_PLAN_v2.md` (sha256 `18fe1720…a8a5`); register SIP-ORB5-SLIPCENSUS-v2 as one "
         "counted measurement with that hash, the pinned v1 r2 hashes, the same 20 quarantined sessions, the frozen kill lines "
         "and INCONCLUSIVE_DATA/ABORTED_BUDGET rules, before any data is read; buy Databento XNAS.ITCH and XNYS.PILLAR data in "
         "the plan's staged order (daily bars and December first-5-minute bars, then the feed check, then the rest) with free "
         "re-quotes first and a hard cumulative v2 cap of $12 in its own ledger (about $10.31 expected); run the feed check, "
         "candidate count and census once each; record the result; a v2 KILL closes SIP-ORB5-LONG-v1; no strategy "
         "registration, no full-session bars, no push.")


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main() -> None:
    if sha(PLAN) != PLAN_SHA or any(sha(D / n) != h for n, h in PINNED.items()):
        raise SystemExit("refused: a frozen or pinned file does not match its hash")
    PLAN.with_suffix(".md.sha256").write_text(f"{PLAN_SHA}  {PLAN.name}\n")
    reg = [r for r in registry.read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == TRIAL]
    if reg:
        if reg[0].get("spec_sha256") != PLAN_SHA:
            raise SystemExit("refused: v2 is registered with another plan")
        print(TRIAL, "already registered")
        return
    ok = registry.register_experiment(
        hypothesis=(f"{TRIAL} (Sleeve A, intraday long-only US equities track): on a merged XNAS.ITCH + XNYS.PILLAR book, is the "
                    "realised round-trip execution cost of SIP-ORB5-LONG-v1 at most 0.06R (90% upper bound at most 0.10R), with at "
                    "most 10% non-fill and at least 80% 1-minute model agreement, on the 20 quarantined 2025 sessions?"),
        strategy_id=TRIAL, spec_sha256=PLAN_SHA,
        parameters={"sleeve": "A (intraday long-only US equities track, separate ledger and risk budget)",
                    "kind": "counted measurement (execution-cost census), not a strategy trial; programme trial +1; outside family N",
                    "trial_count": 1, "plan_sha256": PLAN_SHA, "pinned": PINNED, "plan": str(PLAN.relative_to(ROOT)),
                    "census_sessions": SESSIONS, "quarantine": "same 20 sessions as v1; no new session quarantined",
                    "kill_lines": KILL, "data": {"vendor": "Databento", "datasets": ["XNAS.ITCH", "XNYS.PILLAR"],
                                                 "cap_usd_cumulative_v2": 12.0, "ledger": "data/research/sip_orb5_long_v1/v2/spend_ledger.json"},
                    "predecessor": "SIP-ORB5-SLIPCENSUS-v1 (rows 2397, 2399: INCONCLUSIVE_DATA)",
                    "red_team": "reports/research/sip_orb5_long_v1/RED_TEAM_PRE_REG_v1.md (v2 section: CLEARED-WITH-FIXES)",
                    "owner_approval": OWNER},
        instrument="US common stocks listed on XNYS/XNAS: SIP-ORB5-LONG-v1 top-10 names on 20 census sessions",
        timeframe="mbp-1 (event) and 1min", partition="20 quarantined 2025 sessions (listed); lookback 2024-12-09..2025-12-31 signal inputs only",
        status="registered", timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        source="scripts/research/sip_orb5_slipcensus_v2_register.py")
    if not ok:
        raise SystemExit("registration not written")
    print(TRIAL, "registered; registry rows:", sum(1 for _ in open(ROOT / "data/research/experiment_registry.jsonl")))


if __name__ == "__main__":
    main()
