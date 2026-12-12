"""Bind the replay engine to admitted data and registered presets, and serve its state.

Opens only the snapshot named in the study binding, after its hash checks, and only the
presets registered in the MNQ v2 study. A replay reproduces an existing registered trial,
so it adds no row to the experiment registry and counts as no new trial.
"""
from __future__ import annotations

import csv
import io
import json
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone

import pandas as pd

from src.backtest import replay_engine as engine
from src.backtest import research_execution, research_signals
from src.backtest import research_workbench as w
from src.research import experiment_registry as registry

ROOT = w.ROOT
STUDY = ROOT / "reports/futures/claude_research/mnq_htf_v2"
MODEL_DOC = ROOT / "docs/REPLAY_EXECUTION_MODEL.md"
MAX_SESSIONS = 3
CONTEXT_SESSIONS = 2
SAVED = {1: "base.json", 3: "stress_3_tick.json"}
NOTABLE = {"SIGNAL", "ORDER_FILLED", "ORDER_REJECTED", "POSITION_EXIT", "EXECUTION_UNCERTAIN", "DATA_GAP"}
CLASSIFICATION = ["DEVELOPMENT RESULT ONLY", "EXECUTION MODEL UNVERIFIED"]
ASSUMPTIONS = [
    "One-minute OHLCV bars only. Tick order, queue position and fill probability are not modelled.",
    "Entry is an immediate-or-cancel order at the next minute's open plus the adverse ticks. It cancels if that price is beyond the signal limit.",
    "A stop fills at its price less the adverse ticks. A target fills at its price only if a minute trades one tick beyond it.",
    "When stop and target lie in one minute the stop is assumed first, and the trade is marked uncertain.",
    "Forced flat at the 15:45 ET minute's open less the adverse ticks.",
    "Costs: $1.22 round turn per contract, plus 1 or 3 adverse ticks per side.",
    "Account limits are frozen research thresholds, not current Topstep rules.",
    "Regular session only. Overnight bars are not in the admitted snapshot.",
    "Differs from TradingView's resting-order emulator. Parity with TradingView is not established.",
]

_cache = {}
_cache_lock = threading.Lock()
_sessions: "OrderedDict[str, ReplaySession]" = OrderedDict()
_sessions_lock = threading.Lock()
_verified = {}


class ReplayRefused(ValueError):
    """The request falls outside the admitted data or the registered presets."""


def study():
    """Registered presets, after the study's own seal checks."""
    registration = STUDY / "registration.json"
    if w.sha(registration) != (STUDY / "registration.sha256").read_text().strip():
        raise ReplayRefused("Study registration failed its hash check")
    plan = w.read(registration)
    current = {name: w.sha(ROOT / name) for name in plan["sources"]}
    changed = [name for name, digest in plan["sources"].items() if current[name] != digest]
    return plan, changed


def registered_ids():
    rows = registry.read_registry()
    return {r.get("strategy_id"): r for r in rows if r["event_type"] == "experiment_registration"}


def dataset():
    """Admitted MNQ development minutes. Hashes are rechecked on every call, bars parsed once."""
    info = w.binding()
    with _cache_lock:
        if _cache.get("sha") != info["sha256"]:
            frame = pd.read_pickle(ROOT / info["snapshot"])
            if set(frame.session_end_date.astype(str)) != set(info["admitted_sessions"]):
                raise ReplayRefused("Snapshot session allowlist mismatch")
            _cache.update(sha=info["sha256"], data=engine.MinuteData(frame))
        return _cache["data"], info


def _config(preset_id):
    plan, changed = study()
    for preset in plan["presets"]:
        if preset["config"]["id"] == preset_id:
            if changed:
                raise ReplayRefused("Registered source changed since registration: " + ", ".join(changed))
            if preset_id not in registered_ids():
                raise ReplayRefused("Preset is not in the experiment registry")
            return preset, plan
    raise ReplayRefused("Replay runs registered presets only")


def catalog():
    plan, changed = study()
    info = w.binding()
    presets = []
    for preset in plan["presets"]:
        config = preset["config"]
        trades = STUDY / "runs" / config["id"] / "trades.csv"
        with trades.open(newline="") as handle:
            sessions = sorted({row["session"] for row in csv.DictReader(handle)})
        presets.append({"id": config["id"], "family": config["family"], "timeframe": config["tf"], "exit": config["exit"],
                        "plan_sha256": preset["plan_sha256"], "saved_trade_sessions": sessions})
    return {"instrument": "MNQ", "other_instruments": "Not available until replay is proven on MNQ",
            "dataset": {"id": w.DATASET, "status": info["status"], "sha256": info["sha256"], "snapshot": info["snapshot"],
                        "warmup_sessions": len(info["warmup_sessions"]), "evaluation_sessions": info["evaluation_sessions"],
                        "roll_sessions": info["roll_sessions"], "excluded_sessions": [e["session_end_date"] for e in info["excluded_sessions"]],
                        "session_contracts": {q["session_end_date"]: q["contracts"][0] for q in info["session_quality"] if q["admitted"]},
                        "reuse": info["reuse"], "no_imputation": info["no_imputation"]},
            "presets": presets, "cost_scenarios": {"1": "1 adverse tick per side", "3": "3 adverse ticks per side"},
            "display_timeframes": [1, 5, 15, 60], "execution_model": engine.EXECUTION_MODEL, "data_resolution": engine.DATA_RESOLUTION,
            "assumptions": ASSUMPTIONS, "classification": CLASSIFICATION, "source_changed_since_registration": changed,
            "simulation_only": True, "broker_execution_enabled": engine.BROKER_EXECUTION_ENABLED, "tradingview_used": False}


def provenance(preset, info, slip):
    return {"preset": preset["config"], "plan_sha256": preset["plan_sha256"], "slip_ticks": slip,
            "dataset": {"id": w.DATASET, "snapshot": info["snapshot"], "sha256": info["sha256"], "admission_sha256": info["admission_sha256"]},
            "study_registration_sha256": w.sha(STUDY / "registration.json"), "spec_sha256": w.sha(w.STUDY / "STRATEGY_SPECIFICATIONS.md"),
            "engine_version": engine.ENGINE_VERSION, "signal_version": engine.SIGNAL_VERSION, "execution_model": engine.EXECUTION_MODEL,
            "execution_model_doc_sha256": w.sha(MODEL_DOC) if MODEL_DOC.exists() else None,
            "code_sha256": {"replay_engine": w.sha(engine.__file__), "replay_service": w.sha(__file__), "research_execution": w.sha(research_execution.__file__),
                            "research_signals": w.sha(research_signals.__file__), "research_workbench": w.sha(w.__file__)},
            "broker_execution_enabled": False, "tradingview_used": False, "provider_calls": 0}


def _public_trade(trade):
    return {k: v for k, v in trade.items() if k not in ("config", "product", "volatility_regime")}


class ReplaySession:
    """One viewer's replay of one session. Holds the engine server-side and sends only what has elapsed."""

    def __init__(self, preset_id, day, slip):
        self.preset, _ = _config(preset_id)
        if slip not in SAVED:
            raise ReplayRefused("Unregistered cost scenario")
        data, info = dataset()
        if day not in info["evaluation_sessions"]:
            raise ReplayRefused("Choose an admitted evaluation session. Warm-up, excluded and unlisted dates cannot be replayed.")
        self.id = uuid.uuid4().hex
        self.day, self.slip, self.info = day, slip, info
        self.lock = threading.Lock()
        self.created_at = time.time()
        order = info["admitted_sessions"]
        position = order.index(day)
        run = engine.ReplayEngine(data, self.preset["config"], info, slip=slip)
        started = time.perf_counter()
        run.advance_to_session(order[max(0, position - CONTEXT_SESSIONS)])
        context_start = run.cursor
        run.retain_events = True
        run.advance_to_session(day)
        self.prepare_seconds = round(time.perf_counter() - started, 3)
        self.context_minutes = run.visible_minutes(context_start, run.cursor)
        self.context_bars = [e for e in run.events if e["type"] == "BAR_CLOSED" and e["tf"] == self.preset["config"]["tf"]]
        run.events = []
        self.first = run.cursor
        self.last = data.session_start[order[position + 1]] if position + 1 < len(order) else data.n
        self.start_state = run
        self.engine = run.checkpoint()
        self.calls = 0
        self.ticks_per_call = []

    @property
    def done(self):
        return self.engine.cursor >= self.last

    def _tick_until(self, ticks, until):
        run = self.engine
        moved = 0
        limit = min(ticks, self.last - run.cursor)
        if until is None:
            return run.step(limit)
        tf = self.preset["config"]["tf"]
        while moved < limit:
            seen = len(run.events)
            moved += run.step(1)
            fresh = run.events[seen:]
            if until == "event" and any(e["type"] in NOTABLE for e in fresh):
                break
            if until == "bar" and any(e["type"] == "BAR_CLOSED" and e["tf"] == tf for e in fresh):
                break
        return moved

    def step(self, ticks=1, until=None):
        with self.lock:
            minute, seq, equity = self.engine.cursor, len(self.engine.events), len(self.engine.session_equity)
            moved = self._tick_until(ticks, until)
            self.calls += 1
            self.ticks_per_call.append(moved)
            return self.view(minutes=self.engine.visible_minutes(minute, self.engine.cursor), events=self.engine.events[seq:],
                             equity=self.engine.session_equity[equity:], moved=moved)

    def reset(self):
        with self.lock:
            self.engine = self.start_state.checkpoint()
            self.calls = 0
            self.ticks_per_call = []
            return self.initial()

    def view(self, minutes, events, equity, moved=0):
        run = self.engine
        state = run.snapshot()
        return {"id": self.id, "moved": moved, "minutes": minutes, "events": events, "equity": equity, "state": state,
                "progress": {"minute": run.cursor - self.first, "total": self.last - self.first}, "done": self.done,
                "trades": [_public_trade(t) for t in run.trades],
                "decisions": [d for d in run.decisions if d["session"] == self.day]}

    def initial(self):
        return {**self.view(minutes=[], events=[], equity=[]), "context": {"minutes": self.context_minutes, "bars": self.context_bars},
                "setup": {"preset": self.preset["config"], "session": self.day, "slip": self.slip, "roll_session": self.day in self.info["roll_sessions"],
                          "contract": self.info_contract(), "total_minutes": self.last - self.first, "prepare_seconds": self.prepare_seconds,
                          "account_note": "The account state comes from replaying every earlier evaluation session under this preset."}}

    def full_state(self):
        with self.lock:
            run = self.engine
            result = self.initial()
            result.update(minutes=run.visible_minutes(self.first, run.cursor), events=run.events, equity=run.session_equity)
            return result

    def info_contract(self):
        for row in self.info["session_quality"]:
            if row["session_end_date"] == self.day:
                return row["contracts"][0]
        return None

    def verify(self):
        """Replay headless to this cursor in one call. Playback must have changed nothing."""
        with self.lock:
            run = self.engine
            data, info = dataset()
            headless = engine.ReplayEngine(data, self.preset["config"], info, slip=self.slip)
            headless.step(run.cursor)
            same_trades = [engine.strip_replay_fields(t) for t in headless.trades] == [engine.strip_replay_fields(t) for t in run.trades]
            return {"identical": headless.chain == run.chain and same_trades and headless.decisions == run.decisions,
                    "playback_chain": run.chain, "headless_chain": headless.chain, "trades_identical": same_trades, "decisions_identical": headless.decisions == run.decisions,
                    "cursor": run.cursor, "api_calls": self.calls, "distinct_step_sizes": sorted(set(self.ticks_per_call))}

    def report(self):
        """Everything elapsed so far, with its inputs. Holds nothing past the clock."""
        with self.lock:
            run = self.engine
            elapsed = [t for t in run.trades if t["session"] == self.day]
            flags = [u for t in run.trades for u in t["uncertainty"]]
            return {"report": "arca_replay_session", "created_at": datetime.now(timezone.utc).isoformat(), "status": "COMPLETE" if self.done else "PARTIAL",
                    "classification": CLASSIFICATION, "session": self.day, "state": run.snapshot(), "trades_this_session": elapsed, "all_trades_to_clock": run.trades,
                    "decisions_this_session": [d for d in run.decisions if d["session"] == self.day], "events": run.events,
                    "execution_uncertainty": flags, "assumptions": ASSUMPTIONS, "data_resolution": engine.DATA_RESOLUTION,
                    "provenance": provenance(self.preset, self.info, self.slip),
                    "limitations": ["Reproduces a registered development run and adds no new evidence about the strategy.", "Not independent validation. Not TradingView parity."]}

    def trades_csv(self):
        with self.lock:
            buffer = io.StringIO()
            columns = ["session", "contract", "direction", "signal_time", "entry_time", "exit_time", "entry", "initial_stop", "target", "exit", "exit_reason",
                       "quantity", "gross_pnl", "fees", "net_pnl", "net_r", "cumulative_net", "ambiguous_stop_target", "uncertainty"]
            writer = csv.DictWriter(buffer, columns, extrasaction="ignore")
            writer.writeheader()
            for trade in self.engine.trades:
                writer.writerow({**trade, "uncertainty": ";".join(u["code"] for u in trade["uncertainty"])})
            return buffer.getvalue()


def create(preset_id, day, slip):
    session = ReplaySession(preset_id, day, slip)
    with _sessions_lock:
        _sessions[session.id] = session
        while len(_sessions) > MAX_SESSIONS:
            _sessions.popitem(last=False)
    return session


def get(identity):
    with _sessions_lock:
        session = _sessions.get(identity)
        if session is None:
            raise KeyError(identity)
        _sessions.move_to_end(identity)
        return session


def verify_preset(preset_id, slip):
    """Run headless to the end and compare with the saved, checksummed batch run."""
    preset, _ = _config(preset_id)
    if slip not in SAVED:
        raise ReplayRefused("Unregistered cost scenario")
    data, info = dataset()
    key = (preset_id, slip, info["sha256"], w.sha(engine.__file__))
    if key in _verified:
        return _verified[key]
    config = preset["config"]
    saved_path = STUDY / "runs" / config["id"] / SAVED[slip]
    seals = w.read(STUDY / "CHECKSUMS.json")
    relative = str(saved_path.relative_to(STUDY))
    if seals.get(relative) != w.sha(saved_path):
        raise ReplayRefused("Saved run failed its checksum: " + relative)
    first = engine.ReplayEngine(data, config, info, slip=slip).run()
    second = engine.ReplayEngine(data, config, info, slip=slip)
    while not second.done:
        second.step(7)
    result = first.result()
    differences = engine.compare_with_batch(result, w.read(saved_path))
    report = {"preset": config["id"], "slip_ticks": slip, "identical_to_saved_run": not differences, "differences": differences[:20], "difference_count": len(differences),
              "repeat_chain_identical": first.chain == second.chain, "evidence_chain": first.chain, "trades": len(first.trades), "decisions": len(first.decisions),
              "sessions": len(first.sessions), "net_usd": result["metrics"]["net_profit"], "ambiguous_stop_target_bars": result["metrics"]["ambiguous_stop_target_bars"],
              "uncertainty_flags": sum(len(t["uncertainty"]) for t in first.trades), "saved_run": str(saved_path.relative_to(ROOT)), "saved_run_sha256": seals[relative],
              "classification": CLASSIFICATION, "note": "A reproduction of a registered development run. Not a new trial, not validation, not TradingView parity."}
    _verified[key] = report
    return report


def report_as_json(report):
    return json.dumps(report, indent=2, allow_nan=False, default=str) + "\n"
