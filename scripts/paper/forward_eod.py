#!/usr/bin/env python3
"""Forward paper run, end of day: an existing registered preset on sessions collected after its registration.

Offline and broker-independent: FakeVenue fills (replay_resting_limit_v2 semantics), research risk profile, one paper
account per R:R arm, every decision journalled, report built from the journal alone. No broker, no orders.

    --plan                 read-only: which forward sessions the registration admits (no prices are opened)
                           Sessions collected before the registration are warm-up: they feed indicators, never trades.
    --run --approved TEXT  run it; refused unless --registration names an experiment_registration in the registry,
                           whose recorded time is the forward cutoff. A run is a new trial per arm: register first.

    .venv/bin/python scripts/paper/forward_eod.py --product NQ --symbol MNQ --family OR_RETEST --tf 5 \
        --registration TF-PAPER-... --plan
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

from src.backtest.replay_engine import RegisteredRules  # noqa: E402
from src.paper_execution import topstep_rules as tr  # noqa: E402
from src.paper_execution.report import build  # noqa: E402
from src.paper_execution.runner import DEFAULT_REWARDS, ForwardFeed, PaperRun  # noqa: E402
from src.research.experiment_registry import read_registry  # noqa: E402
from src.research.prospective_futures_collector import EXPECTED_RTH_MINUTES, LEDGER, _hash, _normalize  # noqa: E402

RAW = ROOT / "data/futures/prospective/raw"
OUT = ROOT / "reports/paper"
WARMUP_SESSIONS = 20      # the collector's policy: the first 20 admitted prospective sessions are warm-up only


def forward_sessions(product: str) -> list[dict]:
    rows = [json.loads(line) for line in LEDGER.read_text(encoding="utf-8").splitlines()]
    return [{k: r[k] for k in ("product", "session", "contract", "recorded_at", "status")}
            for r in rows if r.get("event_type") == "session" and r.get("product") == product and r.get("contract")]


def receipted_payload(raw_path: Path, response_sha256: str) -> dict:
    """The provider response a session was admitted on, verified by the collector's own canonical hash. The plain
    `<contract>.json` beside it is the session's *first* response, which may be an earlier, rejected, incomplete one."""
    payload = json.loads(Path(raw_path).read_text())
    if _hash(payload) != response_sha256:
        raise ValueError(f"provenance: {raw_path} does not match its receipt")
    return payload


def load_raw(contract: str, session: str) -> pd.DataFrame:
    """Bars for an admitted (session, contract), read through the evidence ledger's receipt only."""
    rows = [json.loads(line) for line in LEDGER.read_text(encoding="utf-8").splitlines()]
    row = next((r for r in rows if r.get("event_type") == "session" and r.get("session") == session
                and r.get("contract") == contract), None)
    if row is None:
        raise ValueError(f"provenance: no admitted session row for {contract} {session}")
    receipt = next((x for x in row.get("source_receipts", []) if x.get("ticker") == contract), None)
    if receipt is None:
        raise ValueError(f"provenance: no receipt for {contract} {session}")
    return pd.DataFrame(receipted_payload(ROOT / receipt["raw_path"], receipt["response_sha256"])["results"])


def registration_time(strategy_id: str) -> datetime:
    rows = [r for r in read_registry() if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == strategy_id]
    if not rows:
        raise SystemExit(f"refused: {strategy_id} is not registered. Register the forward paper trial first.")
    return datetime.fromisoformat(rows[0]["recorded_at"])


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--product", required=True)            # feed: ES or NQ bars
    p.add_argument("--symbol", required=True)             # execution: MES or MNQ economics
    p.add_argument("--family", required=True, choices=["OR_RETEST", "TREND_PULLBACK", "STRUCTURE_RECLAIM"])
    p.add_argument("--tf", type=int, required=True, choices=[5, 15])
    p.add_argument("--registration", required=True)
    p.add_argument("--plan", action="store_true")
    p.add_argument("--run", action="store_true")
    p.add_argument("--approved")
    a = p.parse_args()
    registered_at = registration_time(a.registration)
    sessions = forward_sessions(a.product)
    feed = ForwardFeed(a.product, registered_at, sessions, load_raw, _normalize)
    plan = {"registration": a.registration, "registered_at": registered_at.isoformat(),
            "forward_sessions": feed.evaluation_sessions, "warmup_sessions": [s["session"] for s in feed.warmup],
            "refused": feed.refused,
            "warmup_required": WARMUP_SESSIONS, "rewards": [str(r) for r in DEFAULT_REWARDS]}
    if a.plan or not a.run:
        print(json.dumps(plan, indent=2))
        return 0
    if not a.approved:
        raise SystemExit("refused: a forward paper run needs --approved with the owner's approval text")
    data = feed.data(include_warmup=True)
    days = sorted(set(data.session))
    forward = set(feed.evaluation_sessions)
    # The first WARMUP_SESSIONS admitted sessions are warm-up whenever they were collected; only sessions after them
    # AND collected after the registration are evaluated. Pre-registration sessions are never evaluated.
    evaluation = [d for d in days[WARMUP_SESSIONS:] if d in forward]
    if not evaluation:
        raise SystemExit(f"refused: {len(days)} admitted sessions ({len(forward & set(days))} after registration), "
                         f"{WARMUP_SESSIONS} are warm-up; nothing to evaluate yet")
    run_id = f"{a.registration}:{days[0]}..{days[-1]}"
    out = OUT / a.registration
    out.mkdir(parents=True, exist_ok=True)
    config = {"id": f"{a.family}-{a.tf}", "family": a.family, "tf": a.tf}
    run = PaperRun(run_id=run_id, mode="FORWARD_EOD", strategy=RegisteredRules(config, evaluation), strategy_config=config,
                   symbol=a.symbol, journal_path=out / "journal.jsonl", calendar=tr.Calendar("NYSE/CME regular days"),
                   evaluation_sessions=evaluation,
                   kill_path=ROOT / "data/paper/KILL", registration=a.registration, entry_eligible_bars=a.tf,
                   flat_et_minute=945, feed={"kind": "prospective_collector", "product": a.product, "sessions": days,
                                             "approved": a.approved, "rth_minutes": EXPECTED_RTH_MINUTES})
    run.run(data)
    report = build(run.journal.path)
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
    print(json.dumps({k: report[k] for k in ("mode", "label", "journal", "report_sha256")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
