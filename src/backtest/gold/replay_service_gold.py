"""Gold (MGC) historical replay sessions for Arca Intelligence, on the event-clock GoldReplayEngine.

Same contract as src/backtest/replay_service.py: one viewer's session held server-side; each step returns only
what has elapsed. Reproduces the registered G1-G6 development runs, so it adds no registry row and no trial.

Partitions: only development evaluation sessions (2025) can be replayed. Validation 2026-H1 is consumed (F1) and
refused here; the sealed holdout is not on disk and refused. Forecasts shown come only from the frozen F1 model and
appear only once the clock passes 08:20 ET; no language model produces any number in a replay.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

import numpy as np
import pandas as pd

from src.backtest.gold import f1_eval, registry_events as events, replay_gold as rg, session_engine as se, session_specs as ss, specs
from src.backtest.gold import round_rules as rr, round_spec as rs

ROOT = Path(__file__).resolve().parents[3]
CR = ROOT / "reports/futures/claude_research"
NOTABLE = {"SIGNAL", "DECISION", "ORDER_SUBMITTED", "ORDER_FILLED", "ORDER_REJECTED", "POSITION_EXIT", "EXECUTION_UNCERTAIN"}  # DATA_GAP is logged but does not stop "next event": thin overnight minutes gap often
MAX_SESSIONS = 3
CLASSIFICATION = ["MGC DEVELOPMENT REPLAY", "REPRODUCES REGISTERED RUNS", "NOT VALIDATION", "NOT XAUUSD"]
ASSUMPTIONS = [f"Execution {rg.COMPAT_MODEL}: market entry at the first minute at or after the signal, 1 adverse tick; stop first if a minute touches both; "
               "a gapped stop fills at the open; targets need 1 tick through; time exits at the last close before the exit time, 1 adverse tick; flat by 16:55 ET",
               f"Costs: ${specs.COSTS['round_turn_usd']['base']:.2f} round turn per contract (provisional, unconfirmed for the account)",
               "Frozen research account: $250 per-trade cap, $500 daily lock, $2,000 trailing floor. Not current Topstep rules",
               "Coverage oracle (flagged, non-causal): a session counts only if its hypothesis window has >= 98% of minutes, judged on the whole window, as the saved runs did. "
               "The causal audit (GOLD-SESSIONS-V1-CAUSAL-COVERAGE-DIAG-1) found it removed one G5 trade (2025-01-23, -$202.92); G1-G4 and G6 are unchanged",
               "One-minute bars: the order of prices inside a minute is unknown",
               "R1 (GOLD-ROUND-NUMBER-SPEC-v1, exploratory): causal coverage and the fixed-risk ledger ($250 per signal); it reproduces the "
               "registered R1 run, not the G1-G6 oracle mode"]
R1_DIR = CR / "gold_round_r1_v1"

_lock = threading.Lock()
_cache: dict = {}
_sessions: "OrderedDict[str, GoldReplaySession]" = OrderedDict()


class GoldReplayRefused(ValueError):
    pass


def _load():
    with _lock:
        if not _cache:
            adm = json.loads((CR / "gold_mgc_v1/admission_v3.json").read_text())
            events.require("dataset_admission", "GOLD-MGC-ADMISSION-FULL-SESSION-v3")
            frame = pd.read_csv(ROOT / adm["snapshot"])
            table = pd.read_csv(CR / "gold_mgc_v1/admission_sessions_v3.csv")
            reg = json.loads((CR / "gold_sessions_v1/registration.json").read_text())
            evaluation = [s for s in table[table.partition == "development"].session if s not in set(reg["excluded_sessions"])]
            full = se.Market(frame, table)
            coef = json.loads((CR / "gold_f1_v1/coefficients.json").read_text())
            dev = json.loads((CR / "gold_f1_v1/development_rows.json").read_text())["rows"]
            pred = f1_eval.predict(coef, dev)
            forecasts = {r["session"]: {"p_up": float(pred["p_model"][i]), "expected_range": float(np.exp(pred["mag_model"][i]) * r["p0"]),
                                        "baseline_prev_range": float(np.exp(pred["mag_M2"][i]) * r["p0"])} for i, r in enumerate(dev)}
            _cache.update(adm=adm, frame=frame, data=rg.GoldMinuteData(frame), evaluation=evaluation, oracle=rg.oracle_from(full),
                          reg=reg, forecasts=forecasts, order=list(full.order))
        return _cache


def _r1_trials():
    """The registered R1 trials, once their single run has completed."""
    if not (R1_DIR / "results.json").exists():
        return []
    reg = json.loads((R1_DIR / "registration.json").read_text())
    return [{**t, "hypothesis": rs.HID, "kind": "r1", "evaluation": reg["evaluation_sessions"]} for t in reg["trials"]]


def catalog():
    c = _load()
    presets = []
    for t in c["reg"]["trials"]:
        h = ss.HYPOTHESES[t["hypothesis"]]
        saved = json.loads((CR / f"gold_sessions_v1/runs/{t['id']}/result.json").read_text())
        presets.append({"id": t["id"], "hypothesis": t["hypothesis"], "family": f"{t['hypothesis']} {h['name']}", "timeframe": 5,
                        "exit": h.get("target", "") + "; time exit " + h.get("time_exit", ""), "plan_sha256": t["plan_sha256"],
                        "saved_trade_sessions": sorted({x["session"] for x in saved["trades"]})})
    for t in _r1_trials():
        saved = json.loads((R1_DIR / f"runs/{t['id']}/trades.json").read_text())
        presets.append({"id": t["id"], "hypothesis": rs.HID, "family": f"R1 Round-number rejection ({t['role']})", "timeframe": 5,
                        "exit": f"{t['target']} target; time exit {rs.HOLD_MINUTES} min after the signal", "plan_sha256": t["plan_sha256"],
                        "saved_trade_sessions": sorted({x["session"] for x in saved})})
    return {"instrument": "MGC", "dataset": {"id": "GOLD-MGC-ADMISSION-FULL-SESSION-v3", "status": "ADMITTED_DEVELOPMENT", "sha256": c["adm"]["snapshot_sha256"],
                                             "evaluation_sessions": c["evaluation"], "excluded_sessions": c["reg"]["excluded_sessions"]},
            "presets": presets, "classification": CLASSIFICATION, "assumptions": ASSUMPTIONS,
            "refused": {"validation": "2026-01-02 to 2026-06-30: consumed by F1; not replayable for research", "holdout": "2026-07-01 to 2026-10-30: sealed, not on disk"}}


def _trial(preset_id):
    c = _load()
    for t in c["reg"]["trials"]:
        if t["id"] == preset_id:
            return t
    for t in _r1_trials():
        if t["id"] == preset_id:
            return t
    raise GoldReplayRefused("Unknown gold preset")


class GoldReplaySession:
    def __init__(self, preset_id, day):
        c = _load()
        part = specs.partition_of(day)
        if part != "development" or day not in c["evaluation"]:
            raise GoldReplayRefused({"validation": "Validation sessions are consumed and cannot be replayed for research.",
                                     "sealed_holdout": "The holdout is sealed and not on disk."}.get(part, "Choose an admitted 2025 development evaluation session."))
        self.trial = _trial(preset_id)
        self.hid, self.day, self.id = self.trial["hypothesis"], day, uuid.uuid4().hex
        self.lock = threading.Lock()
        started = time.perf_counter()
        data = c["data"]
        run = self._engine(c)
        order = c["order"]
        i = order.index(day)
        prev = order[i - 1] if i else None
        run.advance_to_session(prev or day)
        ctx_start = run.cursor
        run.advance_to_session(day)
        self.context = run.visible_minutes(max(ctx_start, run.cursor - 600), run.cursor)
        run.retain_events = True
        self.first = run.cursor
        self.last = data.session_start[order[i + 1]] if i + 1 < len(order) else data.n
        self.prepare_seconds = round(time.perf_counter() - started, 3)
        self.start_state, self.engine = run, run.checkpoint()
        self.calls = 0
        self.forecast = c["forecasts"].get(day)
        self.decision_ns = se.at(day, "08:20", se.ET)

    def _engine(self, c):
        if self.trial.get("kind") == "r1":
            return rr.RoundEngine(c["data"], self.trial["evaluation"], rr.RoundRule(self.trial["target_r"]), self.trial["id"])
        return rg.GoldReplayEngine(c["data"], self.hid, c["evaluation"], "oracle", c["oracle"])

    def _saved_trades(self):
        if self.trial.get("kind") == "r1":
            return json.loads((R1_DIR / f"runs/{self.trial['id']}/trades.json").read_text())
        return json.loads((CR / f"gold_sessions_v1/runs/{self.trial['id']}/result.json").read_text())["trades"]

    @property
    def done(self):
        return self.engine.cursor >= self.last

    def step(self, ticks=1, until=None):
        with self.lock:
            run = self.engine
            cur, seq = run.cursor, len(run.events)
            limit, moved = min(ticks, self.last - run.cursor), 0
            while moved < limit:
                seen = len(run.events)
                moved += run.step(1)
                fresh = run.events[seen:]
                if until == "event" and any(e["type"] in NOTABLE for e in fresh):
                    break
                if until == "bar" and run.clock_utc is not None and run.clock_utc % 300 == 0:
                    break
            self.calls += 1
            return self.view(run.visible_minutes(cur, run.cursor), run.events[seq:], moved)

    def reset(self):
        with self.lock:
            self.engine = self.start_state.checkpoint()
            return self.initial()

    def _forecast_now(self):
        run = self.engine
        if self.forecast is None or run.clock_utc is None or run.clock_utc * 1_000_000_000 < self.decision_ns:
            return {"available": False, "note": "The frozen F1 forecast is made at 08:20 ET; the clock has not reached it."}
        return {"available": True, "model": "F1 frozen (GOLD-F1-FORECAST-SPEC-v1)", "label": "IN-SAMPLE: F1 was fitted on 2025, so this is not evidence",
                "p_up": self.forecast["p_up"], "direction_skill": "NOT DEMONSTRATED (validation 2026-H1)", "expected_range_0820_1330": self.forecast["expected_range"],
                "baseline_previous_range": self.forecast["baseline_prev_range"], "action": "WAIT (direction skill not demonstrated)"}

    def view(self, minutes, evs, moved=0):
        run = self.engine
        trades = [t for t in run.trades]
        return {"id": self.id, "moved": moved, "minutes": minutes, "events": evs, "equity": [], "state": {**run.snapshot(), "trades_today": run.day_trades},
                "progress": {"minute": run.cursor - self.first, "total": self.last - self.first}, "done": self.done, "trades": trades,
                "decisions": [d for d in run.decisions if d["session"] == self.day], "forecast": self._forecast_now()}

    def initial(self):
        if self.trial.get("kind") == "r1":
            family, exit_ = f"R1 Round-number rejection ({self.trial['role']})", f"{self.trial['target']} target"
        else:
            h = ss.HYPOTHESES[self.hid]
            family, exit_ = f"{self.hid} {h['name']}", h.get("target", "")
        return {**self.view([], []), "context": {"minutes": self.context},
                "setup": {"preset": {"id": self.trial["id"], "family": family, "tf": 5, "exit": exit_}, "session": self.day,
                          "slip": 1, "contract": self.engine.data.contract[self.first], "total_minutes": self.last - self.first,
                          "prepare_seconds": self.prepare_seconds, "account_note": "Account state comes from replaying every earlier 2025 evaluation session."}}

    def verify(self):
        """Headless replay to this clock, plus a comparison of this session's trades with the saved registered run."""
        c = _load()
        with self.lock:
            run = self.engine
            headless = self._engine(c)
            headless.step(run.cursor)
            saved = self._saved_trades()
            keys = ["entry_time", "exit_time", "entry", "exit", "exit_reason", "quantity", "net_pnl"]
            mine = [{k: t[k] for k in keys} for t in run.trades if t["session"] == self.day]
            theirs = [{k: t[k] for k in keys} for t in saved if t["session"] == self.day]
            closed = [t for t in theirs if t["exit_time"] < (run.clock_iso or "")]
            return {"identical": headless.chain == run.chain, "playback_chain": run.chain, "headless_chain": headless.chain,
                    "matches_saved_research": mine == closed, "saved_trades_this_session": len(theirs), "replayed_so_far": len(mine), "cursor": run.cursor}


def create(preset_id, day):
    s = GoldReplaySession(preset_id, day)
    with _lock:
        _sessions[s.id] = s
        while len(_sessions) > MAX_SESSIONS:
            _sessions.popitem(last=False)
    return s


def get(identity):
    with _lock:
        s = _sessions.get(identity)
    if s is None:
        raise GoldReplayRefused("Replay session expired; load it again.")
    return s
