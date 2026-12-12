"""Gold (MGC, full COMEX session) replay adapter for the ARCA research operator v0.3.

Connects the operator to the canonical gold engine, `src/backtest/gold/replay_gold.GoldReplayEngine`
(execution model `gold_batch_compat_v1`), on the admitted MGC 2025 development snapshot
(`GOLD-MGC-ADMISSION-FULL-SESSION-v3`, bound through `scripts/gold/run_gold_sessions.load()`, which
hash-checks the snapshot against its registry admission). Sessions run 18:00 ET (prior day) to 17:00 ET,
with roll rule v2, roll and early-close sessions excluded, and gaps logged rather than filled.

Scope: REPRODUCTION of the six registered, frozen G1-G6 session hypotheses (`TF-GOLD-SESSION-Gx-v1`).
Every trade field is compared with the saved run in `reports/futures/claude_research/gold_sessions_v1`;
any difference makes the response fail verification (`success: False`), never a silent pass. The
coverage oracle is the flagged, non-causal mode that reproduces the saved batch semantics
(`GOLD-SESSIONS-V1-COVERAGE-LOOKAHEAD-NOTE-1`); it exists to verify the adapter, not as evidence.

Execution limitations carried into every result: market entries at 1 adverse tick and $1.92 round turn
(provisional, unconfirmed for the account); the execution reference suite does not cover market entries.
XAUUSD is never priced as MGC here.
"""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
GOLD_ENGINE_ID = "ARCA_ENGINE;gold_sessions_v1/MGC"
GOLD_FAMILY = "GOLD-SESSIONS/engine-reproduction"
GOLD_SYMBOL = "COMEX:MGC1!"
HYPOTHESES = ("G1", "G2", "G3", "G4", "G5", "G6")
SAVED = ROOT / "reports/futures/claude_research/gold_sessions_v1/runs"
ENGINE_SOURCES = ("src/backtest/gold/replay_gold.py", "src/backtest/gold/session_engine.py",
                  "src/backtest/gold/session_hypotheses.py", "src/backtest/gold/session_specs.py")
FIELDS = ["session", "hypothesis", "contract", "direction", "signal_time", "entry_time", "exit_time", "entry",
          "initial_stop", "target", "exit", "exit_reason", "quantity", "gross_pnl", "fees", "net_pnl",
          "initial_risk_usd", "net_r", "planned_risk_usd", "cumulative_net"]
# MGC: $10/point, 0.1 tick, 1 adverse tick, $1.92 round turn = $0.96 per contract side (GOLD-MGC-COSTS-v1 base)
MGC_COSTS = {"mgc_base": dict(point_value=10.0, tick_size=0.1, slippage_ticks=1, commission_per_contract_side=0.96)}


def gold_engine_version() -> str:
    h = hashlib.sha256()
    for rel in ENGINE_SOURCES:
        h.update((ROOT / rel).read_bytes())
    return h.hexdigest()[:16]


def _saved(hid: str) -> dict[str, Any]:
    return json.loads((SAVED / f"TF-GOLD-SESSION-{hid}-v1/result.json").read_text())


def _window() -> tuple[str, str]:
    """First and last evaluation session recorded by the saved runs (identical for every hypothesis)."""
    sessions = [str(s) if not isinstance(s, dict) else str(s.get("session")) for s in _saved("G1")["sessions"]]
    return min(sessions), max(sessions)


def gold_replay_spec(hid: str):
    from arca_operator.spec import ExperimentSpec, parse_day
    if hid not in HYPOTHESES:
        raise ValueError(f"unknown gold hypothesis {hid!r}")
    register_gold_engine()
    first, last = _window()
    net = round(sum(float(t["net_pnl"]) for t in _saved(hid)["trades"]), 2)
    return ExperimentSpec(
        spec_id=f"gold-replay-mgc-{hid.lower()}",
        family=GOLD_FAMILY,
        hypothesis=(f"Technical verification: the canonical gold replay engine (gold_batch_compat_v1) reproduces the "
                    f"registered TF-GOLD-SESSION-{hid}-v1 MGC 2025 development run field-for-field "
                    "(campaign ARCA-R002 adapter verification; not a strategy experiment)"),
        purpose="REPRODUCTION", division="futures", tool="run-pine-backtest", engine="arca_replay",
        arguments={"script_id": GOLD_ENGINE_ID, "version": gold_engine_version(), "symbol": GOLD_SYMBOL,
                   "timeframe": "1m", "date_from": first,
                   "date_to": (parse_day(last) + timedelta(days=1)).isoformat(), "inputs": {"in_0": hid}},
        cost_model="mgc_base", expected={"net_profit": net, "last_session": last},
    )


def register_gold_engine() -> None:
    from arca_operator import analysis
    from arca_operator.spec import FROZEN_SCRIPTS
    FROZEN_SCRIPTS[GOLD_ENGINE_ID] = {
        "name": "ARCA canonical gold replay engine, G1-G6 MGC session hypotheses (frozen, registered 2026-11-04)",
        "versions": (gold_engine_version(),),
        "allowed_inputs": {"in_0": list(HYPOTHESES)},
        "allowed_purposes": ("REPRODUCTION",),
        "allowed_factors": (None,),
    }
    from arca_operator import spec as kit_spec
    for name, kw in MGC_COSTS.items():
        analysis.COST_MODELS.setdefault(name, analysis.CostModel(**kw))
        if name not in kit_spec.COST_MODEL_NAMES:
            kit_spec.COST_MODEL_NAMES = (*kit_spec.COST_MODEL_NAMES, name)


GOLD_CATALOG = {f"gold-replay-mgc-{h.lower()}": (lambda h=h: gold_replay_spec(h)) for h in HYPOTHESES}


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, float) or isinstance(b, float):
        return a is not None and b is not None and abs(float(a) - float(b)) <= 1e-9
    return a == b


def run_gold_engine(hid: str) -> dict[str, Any]:
    """Run one frozen hypothesis on the admitted snapshot and compare every field with the saved run."""
    import pandas as pd
    sys.path.insert(0, str(ROOT / "scripts/gold"))
    import run_gold_sessions as batch  # hash-checks the snapshot against its registered admission
    from src.backtest.gold import replay_gold as rg, session_engine as se
    adm, table, evaluation, _excluded = batch.load()
    frame = pd.read_csv(ROOT / adm["snapshot"])
    data = rg.GoldMinuteData(frame)
    eng = rg.GoldReplayEngine(data, hid, evaluation, "oracle", rg.oracle_from(se.Market(frame, table))).run()
    saved = _saved(hid)
    diffs: list[dict[str, Any]] = []
    if len(eng.trades) != len(saved["trades"]):
        diffs.append({"problem": "TRADE_COUNT", "replay": len(eng.trades), "saved": len(saved["trades"])})
    for i, (a, b) in enumerate(zip(eng.trades, saved["trades"])):
        diffs += [{"trade": i, "field": k, "replay": a.get(k), "saved": b.get(k)} for k in FIELDS if not _same(a.get(k), b.get(k))]
    if (eng.account.status, eng.account.breach) != (saved["account_status"], saved["account_breach"]):
        diffs.append({"problem": "ACCOUNT", "replay": [eng.account.status, eng.account.breach],
                      "saved": [saved["account_status"], saved["account_breach"]]})
    return {"trades": [dict(t) for t in eng.trades], "saved_ledger_identical": not diffs, "differences": diffs[:20],
            "difference_count": len(diffs), "saved_trades": len(saved["trades"]),
            "account": [eng.account.status, eng.account.breach], "snapshot_sha256": adm["snapshot_sha256"],
            "evaluation_sessions": len(evaluation), "engine_version": gold_engine_version(),
            "execution_model": f"{rg.COMPAT_MODEL}: market entry at first minute at/after signal, 1 adverse tick, "
                               "$1.92 round turn (provisional); full COMEX session 18:00-17:00 ET; roll rule v2",
            "coverage": "oracle (flagged non-causal; reproduces saved batch semantics only)"}


class GoldReplayExecutor:
    def __init__(self, run_engine: Any = None) -> None:
        self._run_engine = run_engine or run_gold_engine

    def execute(self, job: dict[str, Any]) -> dict[str, Any]:
        from src.research.arca_operator_bridge import DataCoverageError, build_report
        from src.data_acquisition import protected
        args = job["arguments"]
        if args.get("script_id") != GOLD_ENGINE_ID:
            raise DataCoverageError(f"no data: gold executor only serves {GOLD_ENGINE_ID}")
        if args.get("code") or set(args.get("inputs") or {}) != {"in_0"}:
            raise DataCoverageError("no data: the frozen gold engine accepts only the in_0 hypothesis selector")
        if args.get("version") != gold_engine_version():
            raise DataCoverageError("gold engine sources changed since the spec was written; refusing to run")
        hid = str((args.get("inputs") or {}).get("in_0"))
        if hid not in HYPOTHESES:
            raise DataCoverageError(f"no data: unsupported gold hypothesis {hid!r}")
        first, last = _window()
        if args.get("symbol") != GOLD_SYMBOL or args.get("date_from") != first or \
                args.get("date_to") != (date.fromisoformat(last) + timedelta(days=1)).isoformat():
            raise DataCoverageError("no data: only the whole registered MGC 2025 development run can be reproduced")
        protected.assert_permitted("MGC", date.fromisoformat(first), date.fromisoformat(last))
        run = self._run_engine(hid)
        if not run["trades"]:
            raise DataCoverageError(f"no data: gold engine produced no trades for {hid}")
        meta = {k: run.get(k) for k in ("saved_ledger_identical", "difference_count", "differences", "saved_trades",
                                         "account", "snapshot_sha256", "evaluation_sessions", "engine_version",
                                         "execution_model", "coverage")}
        resp = build_report(run["trades"], args, engine_meta=meta, title=GOLD_ENGINE_ID, label=hid)
        resp["success"] = bool(run["saved_ledger_identical"])  # any field difference fails verification
        return {"status": "DONE", "provenance": "replay", "response": resp}
