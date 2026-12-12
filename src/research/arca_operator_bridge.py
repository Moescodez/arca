"""Adapters that connect the vendored ARCA research operator v0.3 to ARCA's canonical system.

The kit (`vendor/arca_research_operator`, unchanged, MANIFEST.sha256 verified) owns no engine,
registry or holdout list. This module provides them from the repository:

* `CanonicalRegistry`: the operator's memory, stored as `research_operator_event` rows inside the
  canonical checksum-chained registry (`src/research/experiment_registry.py`). There is no second
  research history. Operator records are never trial registrations.
* `sealed_holdouts()`: generated from `src/data_acquisition/protected.py`, the repository's single
  source of protected windows. The union of all families is used, so the gate is stricter, never looser.
* `C1ReplayExecutor`: runs the frozen MNQ-C1 trade-first engine (IOC, as preregistered) through the
  existing harness `scripts/run_c1_cross_market.py::load_frozen`, unedited, on the hash-bound
  development snapshot. It only reproduces whole recorded contract segments. Anything else raises
  `DataCoverageError`, which records an incomplete result instead of inventing one.

Nothing here edits frozen rules, sealed data, `research_workbench.py` or `research_execution.py`.
"""

from __future__ import annotations

import csv
import fcntl
import hashlib
import json
import sys
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parents[2]
VENDOR = ROOT / "vendor" / "arca_research_operator"
FROZEN_ENGINE = ROOT / "reports/futures/trade_first/v1/engine.py"
MICRO = ROOT / "reports/futures/trade_first/micro_extension_v1"
DEFAULT_STATE = ROOT / "reports/research/arca_operator/state"
EVENT_TYPE = "research_operator_event"
SOURCE = "arca_operator v0.3 via src/research/arca_operator_bridge.py"
ENGINE_ID = "ARCA_ENGINE;trade_first_v1/C1"
SLIPPAGE = {"base": 1, "stress": 3}


def ensure_kit_path() -> None:
    if str(VENDOR) not in sys.path:
        sys.path.insert(0, str(VENDOR))


ensure_kit_path()

from arca_operator.spec import C1_EXPECTED_NET, C1_EXPLAINED, C1_SEGMENTS, FROZEN_SCRIPTS, ExperimentSpec, parse_day  # noqa: E402
from arca_operator.tv_mcp import DataCoverageError, OutputFormatError  # noqa: E402


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _hash(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


# ---- status mapping: operator verdict ladder -> repository vocabulary ------------------------
# AUDITED is never assigned here: in ARCA it means an owner-recorded external audit
# (`src/arca_intelligence/experiments.py::_status`), which the operator cannot grant.
VERDICT_STATUS = {
    "REJECTED": "NOT_QUALIFIED_NOT_PURSUED",
    "INSUFFICIENT_EVIDENCE": "INSUFFICIENT_EVIDENCE",
    "PROMISING_EXPLORATORY_CANDIDATE": "EXPLORATORY_DEVELOPMENT_RESULT",
    "SUPPORTED_DEVELOPMENT_CANDIDATE": "DEVELOPMENT_CANDIDATE_INDEPENDENT_VALIDATION_REQUIRED",
}


def canonical_status(record: dict[str, Any]) -> str:
    kind = record.get("type")
    if kind == "run_result":
        if record.get("purpose") == "REPRODUCTION":
            status = (record.get("parity") or {}).get("status")
            return "REPRODUCTION_VERIFIED" if status == "PARITY_PASS" else f"REPRODUCTION_DIAGNOSTIC_{status or 'NO_EXPECTATION'}"
        return VERDICT_STATUS.get(record.get("verdict", ""), "OPERATOR_RESULT_UNCLASSIFIED")
    return {"owner_approval": "OWNER_APPROVAL_RECORDED", "run_failure": "OPERATIONAL_FAILURE_NOT_EVIDENCE",
            "checkpoint": "OPERATOR_CHECKPOINT"}.get(kind, f"OPERATOR_{str(kind).upper()}")


class CanonicalRegistry:
    """`arca_operator.registry.Registry` over the canonical experiment registry."""

    def __init__(self) -> None:
        from src.research import experiment_registry
        self._reg = experiment_registry

    @property
    def path(self) -> Path:
        return Path(self._reg.PATH)

    @contextmanager
    def _locked(self) -> Iterator[None]:
        lock = self.path.with_name(self.path.name + ".operator.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        with open(lock, "w") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def _operator_rows(self) -> list[dict[str, Any]]:
        return [r for r in self._reg.read_registry() if r.get("event_type") == EVENT_TYPE]

    def records(self) -> Iterator[dict[str, Any]]:
        for row in self._operator_rows():
            yield row["record"]

    def verify_chain(self) -> tuple[bool, str]:
        try:
            rows = self._reg.read_registry()
        except RuntimeError as e:
            return False, f"canonical registry: {e}"
        ops = [r["record"] for r in rows if r.get("event_type") == EVENT_TYPE]
        for i, rec in enumerate(ops, 1):
            if rec.get("seq") != i:
                return False, f"operator sequence broken at record {i} (seq {rec.get('seq')})"
        return True, f"{len(ops)} operator records in {len(rows)} canonical rows, chain intact"

    def append(self, record: dict[str, Any]) -> dict[str, Any]:
        with self._locked():
            ok, msg = self.verify_chain()
            if not ok:
                from arca_operator.registry import RegistryCorrupt
                raise RegistryCorrupt(msg)
            seq = sum(1 for _ in self.records()) + 1
            body = dict(record)
            body.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            body["seq"] = seq
            event = {
                "event_id": _hash([EVENT_TYPE, seq, body]),
                "event_type": EVENT_TYPE,
                "recorded_at": body["ts"],
                "status": canonical_status(body),
                "not_a_trial_registration": body.get("purpose") != "FORMAL_TRIAL",
                "rerun": body.get("purpose") == "REPRODUCTION",
                "source": SOURCE,
                "record": body,
            }
            if not self._reg.append_event(event):
                raise RuntimeError(f"canonical registry refused duplicate operator event seq {seq}")
            return body


# ---- holdouts ---------------------------------------------------------------------------------
def sealed_holdouts() -> list[list[str]]:
    from src.data_acquisition import protected
    spans = {(lo.isoformat(), hi.isoformat()) for windows in protected.FAMILIES.values() for lo, hi, *_ in windows}
    return [list(s) for s in sorted(spans)]


def sealed_holdout_exposures() -> list[dict[str, Any]]:
    """Recorded exposures of the sealed spans (`protected.EXPOSURES`), written beside sealed_holdouts.json for anyone who
    inspects the operator state. The vendored operator never reads this file. It reads only the [from, to] pairs, which
    stay pairs because its parser refuses any other shape. The exposures unlock nothing."""
    from src.data_acquisition import protected
    out = []
    for fam in sorted(protected.FAMILIES):
        spans = [[a, b] for a, b, _ in protected.windows(fam)]
        out += [{"family": fam, **e, "sealed_spans": [s for s in spans if s[0] <= e["to"] and s[1] >= e["from"]]}
                for e in protected.exposures(fam)]
    return out


def write_sealed_holdouts(state_dir: Path) -> Path:
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / "sealed_holdouts.json"
    path.write_text(json.dumps(sealed_holdouts(), indent=1) + "\n")
    (state_dir / "sealed_holdout_exposures.json").write_text(json.dumps(sealed_holdout_exposures(), indent=1) + "\n")
    return path


# ---- engine-side reproduction specs -------------------------------------------------------------
def engine_version() -> str:
    return _sha256_file(FROZEN_ENGINE)[:16]


def c1_replay_spec(contract: str, variant: str) -> ExperimentSpec:
    first, last = C1_SEGMENTS[contract]
    expected: dict[str, Any] = {"last_session": last}
    if (contract, variant) in C1_EXPECTED_NET:
        expected["net_profit"] = C1_EXPECTED_NET[(contract, variant)]
    return ExperimentSpec(
        spec_id=f"c1-replay-{contract.lower()}-{variant}",
        family="MNQ-C1/engine-reproduction",
        hypothesis="Technical verification: the frozen MNQ-C1 engine reproduces its own recorded segment P&L "
                   "(owner-approved one-off reproduction, 2026-11-15; not a strategy experiment)",
        purpose="REPRODUCTION", division="futures", tool="run-pine-backtest", engine="arca_replay",
        arguments={"script_id": ENGINE_ID, "version": engine_version(), "symbol": f"CME_MINI:{contract}",
                   "timeframe": "1m", "date_from": first,
                   "date_to": (parse_day(last) + timedelta(days=1)).isoformat(),
                   "inputs": {"in_0": f"{contract} {variant}"}},
        cost_model=f"mnq_{variant}", expected=expected,
    )


def register_frozen_engine() -> None:
    """MNQ-C1 is frozen: on the replay engine it may only be reproduced, segment by segment, unchanged."""
    FROZEN_SCRIPTS[ENGINE_ID] = {
        "name": "ARCA frozen trade-first engine, MNQ-C1 (IOC, preregistered)",
        "versions": (engine_version(),),
        "allowed_inputs": {"in_0": [f"{c} {v}" for c in C1_SEGMENTS for v in SLIPPAGE]},
        "allowed_purposes": ("REPRODUCTION",),
        "allowed_factors": (None,),
    }


ENGINE_CONFIRMATION = {
    "by": "operator reproduction c1-replay-mnqu2025-base, 2026-11-15 (canonical registry research_operator_event seq 2)",
    "fingerprint": "e9387223796aaf47833d34f7075eecdcaed774731a9267c4c45a330c211b78c7",
    "evidence": "frozen engine, saved ledger identical (115 trades); MNQU2025 40 trades, net 1514.84; trade 38 +207.80 "
                "TARGET_2R (native port -127.20, difference 335.00); trade 40 -171.66 STOP; entry fingerprint fe=290675 "
                "through trade 40 equals the native port's receipt",
}


def apply_engine_confirmations() -> None:
    """HANDOFF Phase B: the explained native deviation is now confirmed against the engine ledger."""
    C1_EXPLAINED[("MNQU2025", "base")].update(confirmed_against_engine_ledger=True,
                                              engine_confirmation=ENGINE_CONFIRMATION)


REPLAY_CATALOG = {f"c1-replay-{c.lower()}-{v}": (lambda c=c, v=v: c1_replay_spec(c, v))
                  for c in C1_SEGMENTS for v in ("base", "stress") if (c, v) in C1_EXPECTED_NET}


# ---- report construction (TradingView-compatible shape, HANDOFF.md section 3) ----------------
_MOD = 1000003


def entry_fingerprints(trades: list[dict[str, Any]]) -> dict[str, int]:
    """The Pine port's running receipts (verify.check_c1_receipts), computed from engine trades."""
    fe = fx = 0
    for t in trades:
        side = 1 if t["entry"]["type"] == "le" else 2
        fe = (fe * 31 + (int(t["entry"]["t"]) // 60) * side) % _MOD
        fx = (fx * 31 + (int(t["exit"]["t"]) // 60) * int(abs(float(t["qty"])))) % _MOD
    return {"fe": fe, "fx": fx}


def _epoch(text: str) -> int:
    ts = datetime.fromisoformat(str(text))
    if ts.tzinfo is None:
        raise OutputFormatError(f"engine timestamp without timezone: {text!r}")
    return int(ts.timestamp())


def build_report(rows: list[dict[str, Any]], args: dict[str, Any], *, engine_meta: dict[str, Any],
                 title: str = ENGINE_ID, label: str = "C1") -> dict[str, Any]:
    trades, running = [], 0.0
    for r in rows:
        net = round(float(r["net_pnl"]), 2)
        running += net
        long = int(float(r["direction"])) > 0
        trades.append({
            "entry": {"t": _epoch(r["entry_time"]), "price": float(r["entry"]), "type": "le" if long else "se",
                      "comment": f"{label} {'L' if long else 'S'} session={r['session']}"},
            "exit": {"t": _epoch(r["exit_time"]), "price": float(r["exit"]), "type": "lx" if long else "sx",
                     "comment": str(r["exit_reason"])},
            "qty": int(float(r["quantity"])), "profit": net, "cum_profit": round(running, 2),
            "fees": round(float(r["fees"]), 2),
        })
    profits = [t["profit"] for t in trades]
    wins, losses = [p for p in profits if p > 0], [p for p in profits if p < 0]
    perf = {"net_profit": round(sum(profits), 2), "total_trades": len(trades), "total_open_trades": 0,
            "winning_trades": len(wins), "losing_trades": len(losses), "gross_profit": round(sum(wins), 2),
            "gross_loss": round(-sum(losses), 2),
            "profit_factor": (sum(wins) / -sum(losses)) if losses else None,
            "commission_paid": round(sum(t["fees"] for t in trades), 2)}
    return {
        "success": True, "symbol": args["symbol"], "timeframe": args.get("timeframe", "1m"), "mode": "deep_backtesting",
        "script_id": args["script_id"], "version": args["version"],
        "metainfo": {"title": title, "inputs": [{"id": k} for k in (args.get("inputs") or {})]},
        "report": {"range": {"backtest": {"from": args["date_from"], "to": args["date_to"]}},
                   "performance": {"all": perf}, "trades": trades,
                   "trades_returned": len(trades), "trades_total": len(trades)},
        "fingerprints": entry_fingerprints(trades), "engine": engine_meta, "benchmark": None,
    }


class C1ReplayExecutor:
    """Executes `c1_replay_spec` jobs on the frozen engine. One engine run per slippage case, cached."""

    def __init__(self, run_engine: Any = None) -> None:
        self._run_engine = run_engine or self._frozen_run
        self._cache: dict[int, dict[str, Any]] = {}

    @staticmethod
    def _frozen_run(slip: int) -> dict[str, Any]:
        import pandas as pd
        sys.path.insert(0, str(ROOT / "scripts"))
        from run_c1_cross_market import load_frozen  # existing harness: hash-checks PROTOCOL bindings
        from src.backtest import research_workbench as w
        engine, config = load_frozen()
        info = w.read(MICRO / "DATA_BINDINGS.json")["MNQ"]
        snapshot = ROOT / info["snapshot"]
        if not snapshot.exists():
            raise DataCoverageError(f"no data: bound MNQ snapshot missing ({info['snapshot']})")
        if w.sha(snapshot) != info["sha256"]:
            raise DataCoverageError("bound MNQ snapshot hash mismatch; refusing to run on unbound data")
        minute = pd.read_pickle(snapshot)
        frames = engine.features(minute)
        signal_rows = engine.signals("MNQ", config, minute, frames, info)
        trades, *_ = engine.run_config("MNQ", config, minute, signal_rows, info, slip)
        with (MICRO / f"results/MNQ/C1/slip{slip}/trades.csv").open(newline="") as handle:
            saved = list(csv.DictReader(handle))
        identical = len(saved) == len(trades) and all(
            s["session"] == t["session"] and s["entry_time"] == t["entry_time"]
            and abs(float(s["entry"]) - t["entry"]) < 1e-9 and abs(float(s["exit"]) - t["exit"]) < 1e-9
            and abs(float(s["net_pnl"]) - t["net_pnl"]) < 1e-6 for s, t in zip(saved, trades))
        return {"trades": trades, "saved_ledger_identical": identical, "saved_trades": len(saved),
                "snapshot_sha256": info["sha256"], "engine_sha256": _sha256_file(FROZEN_ENGINE),
                "execution_model": "frozen trade-first IOC (preregistered for C1; not replay_resting_limit_v2)"}

    def execute(self, job: dict[str, Any]) -> dict[str, Any]:
        args = job["arguments"]
        if args.get("script_id") != ENGINE_ID:
            raise DataCoverageError(f"no data: replay executor only serves {ENGINE_ID}, not {args.get('script_id')!r}")
        if args.get("code") or set(args.get("inputs") or {}) != {"in_0"}:
            raise DataCoverageError("no data: the frozen C1 engine accepts only the in_0 segment selector")
        if args.get("version") != engine_version():
            raise DataCoverageError("frozen engine file changed since the spec was written; refusing to run")
        try:
            contract, variant = str((args.get("inputs") or {})["in_0"]).split()
            first, last = C1_SEGMENTS[contract]
            slip = SLIPPAGE[variant]
        except (KeyError, ValueError) as e:
            raise DataCoverageError(f"no data: unsupported C1 segment selector ({e})") from e
        want_to = (parse_day(last) + timedelta(days=1)).isoformat()
        if args.get("date_from") != first or args.get("date_to") != want_to or args.get("symbol") != f"CME_MINI:{contract}":
            raise DataCoverageError("no data: only whole recorded C1 contract segments can be reproduced")
        from src.data_acquisition import protected
        protected.assert_permitted("MNQ", date.fromisoformat(first), date.fromisoformat(last))
        if slip not in self._cache:
            self._cache[slip] = self._run_engine(slip)
        run = self._cache[slip]
        rows = [t for t in run["trades"] if first <= str(t["session"]) <= last]
        if not rows:
            raise DataCoverageError(f"no data: engine produced no trades for {contract} {first}..{last}")
        meta = {k: run.get(k) for k in ("saved_ledger_identical", "saved_trades", "snapshot_sha256",
                                         "engine_sha256", "execution_model")}
        meta.update(segment=[first, last], slippage_ticks=slip, segment_trades=len(rows))
        return {"status": "DONE", "provenance": "replay", "response": build_report(rows, args, engine_meta=meta)}


class ReplayDispatcher:
    """The operator's single `replay` executor: routes each job to the canonical engine named by its script_id."""

    def __init__(self, c1: Any = None, gold: Any = None) -> None:
        from src.research.arca_operator_gold import GOLD_ENGINE_ID, GoldReplayExecutor
        self.routes = {ENGINE_ID: c1 or C1ReplayExecutor(), GOLD_ENGINE_ID: gold or GoldReplayExecutor()}

    def execute(self, job: dict[str, Any]) -> dict[str, Any]:
        target = self.routes.get(job["arguments"].get("script_id"))
        if target is None:
            raise DataCoverageError(f"no data: no canonical replay engine for {job['arguments'].get('script_id')!r}")
        return target.execute(job)


def register_engines() -> None:
    """Freeze-register every canonical engine the operator may reproduce."""
    from src.research.arca_operator_gold import register_gold_engine
    register_frozen_engine()
    register_gold_engine()


def replay_executor_factory() -> ReplayDispatcher:
    """Entry point for ARCA_REPLAY_EXECUTOR=src.research.arca_operator_bridge:replay_executor_factory."""
    return ReplayDispatcher()
