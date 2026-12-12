#!/usr/bin/env python3
"""Freeze and register TF-MNQ-C1-INDEPENDENT-02 before any of its data is fetched (owner approval 2026-11-10).

    .venv/bin/python scripts/research/c1_hist_b_register.py freeze     # writes the calendar and SPEC_v1.json (no network)
    .venv/bin/python scripts/research/c1_hist_b_register.py register   # six registrations bound to the spec's sha256

The spec fixes the design: data, window, calendar, roll and admission rules, the strategy and execution (forward
protocol v2's 14 pinned sources, runtime and frozen decision rules), the two sizing layers, the six trials, the
control seed, the evaluation rules and the one-run rule. The implementation that executes it is bound later, in the
admission receipt, before any outcome exists.
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.paper_execution import forward_stats  # noqa: E402
from src.paper_execution.c1_random_control import SPEC as CONTROL_SPEC  # noqa: E402
from src.research import c1_hist_calendar as cal  # noqa: E402
from src.research.experiment_registry import read_registry, register_experiment  # noqa: E402

ID = "TF-MNQ-C1-INDEPENDENT-02"
SPEC = ROOT / "docs/research/c1_hist_b/SPEC_v1.json"
CALENDAR = ROOT / "configs/calendars/nyse_rth_2019-05-06_2022-10-21_c1_hist_b_v1.json"
FORWARD = ROOT / "reports/paper/forward/TF-PAPER-MNQ-C1-v2/FORWARD_CONFIG.json"
CONTROL_SEED = 20261111
APPROVAL = ("Owner 2026-11-10 in Claude Code: 'Approve package', answering 'Approve the C1 historical evidence package "
            "(about $7-14 of Databento data)?' for the approval line in docs/research/C1_HISTORICAL_EVIDENCE_PROPOSAL.md: free "
            "Databento cost queries; purchases up to $15 in total; freezing and registering TF-MNQ-C1-INDEPENDENT-02 as "
            "designed; and running A1 as frozen with Databento as its L1 source, accepting that use ends if the account is "
            "terminated (§9.3)")
TRIALS = {   # name -> run, reward, role
    f"{ID}-Q-R2-S1": ("q_s1", "2", "PRIMARY"),
    f"{ID}-Q-R2-S3": ("q_s3", "2", "COST_STRESS_REQUIRED"),
    f"{ID}-CONTROL-Q-R2-S1": ("control_q_s1", "2", "CONTROL"),
    f"{ID}-Q-R3_2-S1": ("q_s1", "3/2", "SECONDARY_DESCRIPTIVE"),
    f"{ID}-Q-R5_2-S1": ("q_s1", "5/2", "SECONDARY_DESCRIPTIVE"),
    f"{ID}-ACCT-R2-S1": ("acct_s1", "2", "ACCOUNT_LAYER_DESCRIPTIVE"),
}


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def spec() -> dict:
    fwd = json.loads(FORWARD.read_text())
    frozen_rules = fwd["rules"]
    return {
        "id": ID, "version": 1, "status": "FROZEN_BEFORE_DATA", "approval": APPROVAL,
        "proposal": "docs/research/C1_HISTORICAL_EVIDENCE_PROPOSAL.md",
        "hypothesis": ("Unchanged MNQ-C1 (forward protocol v2's strategy, frozen decision rules and replay_resting_limit_v2 "
                       "execution) has positive mean net R per trade, beats a matched random control and stays positive "
                       "at 3 ticks, on unseen NQ 1-minute history 2019-05-06..2022-10-21 with MNQ economics"),
        "data": {"source": "Databento GLBX.MDP3 ohlcv-1m + definition, raw_symbol NQ quarterly outrights",
                 "fetch": "scripts/research/c1_hist_databento.py fetch b (calendar-year chunks, every contract the roll rule can name)",
                 "window_sessions": [cal.START.isoformat(), cal.END.isoformat()],
                 "feed": "NQ bars with MNQ economics (as forward v2's feed), symbol MNQ, tick 0.25, $0.50 a tick, $1.22 a round turn",
                 "licence": "Databento terms on file: internal use (§1.1), use ends at termination (§9.3); private, never uploaded",
                 "independence": ("No recorded NQ/MNQ intraday use of 2019-2022 in the registry (checked 2026-11-10; only weekly "
                                  "CFTC positioning without prices). Ends one week before TF-MNQ-HTF-RECLAIM-INDEPENDENT-01's "
                                  "reserved 2022-11-01 window. Broad market history of these years is general knowledge.")},
        "calendar": {"file": str(CALENDAR.relative_to(ROOT)), "sha256": sha(CALENDAR), "rule": cal.SOURCE},
        "roll": ("prospective collector rule, unchanged: candidates are the two nearest-expiry active contracts "
                 "(src.research.prospective_futures_collector._select_contract); the selected contract is the candidate with "
                 "the higher regular-hours volume on the previous ADMITTED session when both were usable there, otherwise the "
                 "nearest expiry; C1's policy excludes the first session on a new contract (derived causally)"),
        "admission": ("prospective collector _normalize with require_complete_rth: exactly the 390 minutes 09:30-15:59 ET of the "
                      "selected contract, no duplicates, provider validation (geometry, positive prices, exact contract); prices "
                      "on the 0.25 grid. A refused session is listed with its reason before any outcome and never substituted; "
                      "the next session then has no prior-session levels. Early closes are never admitted"),
        "warmup_sessions": 20, "evaluation_sessions": "every admitted session after the first 20 admitted",
        "strategy": {"forward_protocol": fwd["group"], "forward_config_sha256": sha(FORWARD), "sources": fwd["sources"],
                     "runtime": fwd["runtime"], "execution": fwd["execution"], "entry_kind": "LIMIT", "entry_eligible_bars": 5,
                     "flat_et_minute": 955, "frozen_rules": frozen_rules},
        "sizing_layers": {
            "Q": {"meaning": "strategy quality: every signal sized at the frozen $250 cap, independent of account state",
                  "rules": {**frozen_rules, "account_usd": 1e9, "trailing_usd": 1e12},
                  "effect": ("cap = min(250, 500 + day P&L, ...): the equity-fraction and trailing-floor terms cannot bind; "
                             "2 trades a session, the $500 daily lock, the 1% volume cap and 10 contracts stay"),
                  "account": {"kind": "RESEARCH", "starting_balance_cents": 5_000_000, "mll_cents": 10 ** 13,
                              "lock_cents": 5_000_000, "dll_cents": None, "max_micros": 10}},
            "FROZEN": {"meaning": "the forward's account layer, descriptive only", "rules": frozen_rules,
                       "account": "profiles.research_account('50K'): $1,000 daily and $2,000 trailing on $50,000, 10 contracts"}},
        "runs": {"q_s1": {"strategy": "C1", "layer": "Q", "slip": 1, "rewards": ["3/2", "2", "5/2"]},
                 "q_s3": {"strategy": "C1", "layer": "Q", "slip": 3, "rewards": ["2"]},
                 "control_q_s1": {"strategy": "CONTROL", "layer": "Q", "slip": 1, "rewards": ["2"]},
                 "acct_s1": {"strategy": "C1", "layer": "FROZEN", "slip": 1, "rewards": ["2"]}},
        "trials": {k: {"run": r, "reward": rw, "role": role} for k, (r, rw, role) in TRIALS.items()},
        "control": {"spec": CONTROL_SPEC, "seed": CONTROL_SEED},
        "evaluation": {"function": "src.paper_execution.forward_stats.evaluate, unchanged",
                       "primary": f"{ID}-Q-R2-S1", "control": f"{ID}-CONTROL-Q-R2-S1", "stress": f"{ID}-Q-R2-S3",
                       "secondaries": {"R3_2": f"{ID}-Q-R3_2-S1", "R5_2": f"{ID}-Q-R5_2-S1"},
                       "sessions": "all evaluation sessions; today = the last evaluation session",
                       "rules": {"seed": forward_stats.SEED, "bootstrap": forward_stats.BOOTSTRAP, "alpha_one_sided": forward_stats.ALPHA,
                                 "support_trades": forward_stats.SUPPORT_TRADES, "min_judgement_trades": forward_stats.MIN_JUDGEMENT_TRADES,
                                 "max_months": forward_stats.MAX_MONTHS},
                       "verdicts": forward_stats.VERDICTS,
                       "support_rule": "H1 lower 95% > 0 AND H2 lower 95% > 0 AND H3 stress net > 0, at 250+ primary trades, no primary halt"},
        "descriptive_predeclared": ["per calendar year", "long and short", "exits", "fees and cost share in R",
                                    "account layer: trades, refusals by reason, halts, minimum floor buffer, net"],
        "power_planning": {"expected_trades": "about 500 if the development rate (0.615 a session) holds",
                           "one_sided_95_power": {"development 0.228R": 0.97, "half 0.114R": 0.54}},
        "one_run_only": True,
        "prohibitions": ["no rerun, interim look, extension or window change", "no tuning of C1, rules, arms or costs",
                         "no use of 2022-11 onward or of A1's window", "B's verdict never changes forward protocol v2"],
        "verification": ["from-scratch rebuild in a separate directory, journals, reports and evaluation byte-identical",
                         "second implementation: every Q primary and stress trade re-derived from raw minute bars with tests/reference/fill_reference.py",
                         "registry chain re-read"],
        "note": "SUPPORTED is evidence for positive expectancy under this protocol, not proof: C1 was the best of 40 development configurations.",
    }


def freeze() -> int:
    cal.write(CALENDAR)
    SPEC.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(spec(), indent=1, sort_keys=True) + "\n"
    if SPEC.exists() and SPEC.read_text() != text:
        raise SystemExit(f"refused: {SPEC} exists with different content; a frozen spec is never rewritten")
    SPEC.write_text(text)
    print(json.dumps({"spec": str(SPEC.relative_to(ROOT)), "sha256": sha(SPEC), "calendar_sha256": sha(CALENDAR),
                      "scheduled_sessions": len(cal.build()["scheduled_sessions"])}))
    return 0


def register() -> int:
    if not SPEC.exists():
        raise SystemExit("freeze first")
    s, h = json.loads(SPEC.read_text()), sha(SPEC)
    if s["calendar"]["sha256"] != sha(CALENDAR):
        raise SystemExit("refused: calendar changed since the spec was frozen")
    have = {r.get("strategy_id") for r in read_registry() if r.get("event_type") == "experiment_registration"}
    now = datetime.now(timezone.utc).isoformat()
    for name, t in s["trials"].items():
        if name in have:
            print(f"  already registered: {name}")
            continue
        ok = register_experiment(
            hypothesis=s["hypothesis"], strategy_id=name, spec_sha256=h,
            parameters={"group": ID, "run": t["run"], "reward": t["reward"], "role": t["role"],
                        "slip_ticks": s["runs"][t["run"]]["slip"], "layer": s["runs"][t["run"]]["layer"],
                        "spec": str(SPEC.relative_to(ROOT)), "approval": APPROVAL},
            instrument="MNQ (NQ bars)", timeframe="5m",
            partition="independent_historical_2019-05-06_2022-10-21_unseen", status="PREREGISTERED_INDEPENDENT_HISTORICAL",
            timestamp=now, source="scripts/research/c1_hist_b_register.py")
        if not ok:
            raise SystemExit(f"refused by the registry: {name}")
        print(f"  registered: {name}")
    print(json.dumps({"spec_sha256": h, "registry_rows": len(read_registry())}))
    return 0


if __name__ == "__main__":
    step = sys.argv[1] if len(sys.argv) > 1 else ""
    raise SystemExit({"freeze": freeze, "register": register}.get(step, lambda: (_ for _ in ()).throw(SystemExit("usage: freeze|register")))())
