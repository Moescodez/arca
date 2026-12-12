"""TF-MNQ-FOMCC-v1: FOMC-cycle even weeks on MNQ economics (Cieslak, Morse and Vissing-Jorgensen, JF 2019).
Design frozen in docs/research/mnq_fomc_cycle/SPEC_v1.json; calendar in FOMC_CALENDAR_v1.json.

One decision per session, known before the open: the session's FOMC-cycle week from the public calendar.
EVEN (weeks 0, 2, 4, 6) and ODD (weeks -1, 1, 3, 5) arms buy one contract at the close of the 09:30-09:31 ET bar
(limit, three eligible bars, replay_resting_limit_v2), protect it with a 0.70% stop and go flat at 15:55 ET.
ALL trades every session in weeks -1..6. Executed with the pinned paper engine unchanged; only the signal is new.

Cycle time (as in the paper): weekdays, holidays included. If the next day 0 is k weekdays ahead with 1 <= k <= 6,
cycle day = -k; otherwise cycle day = weekdays since the last day 0. Week 0 = days -1..3, week -1 = days -6..-2,
then five-day weeks (week 1 = 4..8, ..., week 6 = 29..33). Days of week 7 or later are in no arm.
"""
from __future__ import annotations

import bisect
import json
from datetime import date
from fractions import Fraction
from pathlib import Path

import numpy as np

from src.paper_execution import topstep_rules as tr
from src.paper_execution.c1_policy import C1DecisionPolicy, C1Rules
from src.paper_execution.report import build
from src.paper_execution.runner import PaperRun
from src.research.mnq_imom import (account_for, arm_of, descriptive, evaluate, load_spec, signals_of, summary,  # noqa: F401
                                   tickround, trades_of, trial_rows)

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "docs/research/mnq_fomc_cycle/SPEC_v1.json"
CALENDAR = ROOT / "docs/research/mnq_fomc_cycle/FOMC_CALENDAR_v1.json"
SIGNAL_MINUTE = 570            # the minute 09:30-09:31 ET: its close is the entry limit
STOP_FRACTION = 0.007
EVEN, ODD = frozenset({0, 2, 4, 6}), frozenset({-1, 1, 3, 5})


def statement_days(path: Path = CALENDAR) -> list[str]:
    return list(json.loads(Path(path).read_text())["statement_days"])


def cycle_day(session: str, days: list[str]) -> int | None:
    """FOMC-cycle day of a weekday session; None if the calendar does not bracket it."""
    i = bisect.bisect_left(days, session)
    nxt = days[i] if i < len(days) else None
    if nxt is not None and nxt != session:
        k = int(np.busday_count(session, nxt))
        if 1 <= k <= 6:
            return -k
    last = session if nxt == session else (days[i - 1] if i > 0 else None)
    if last is None:
        return None
    return int(np.busday_count(last, session))


def cycle_week(day: int | None) -> int | None:
    if day is None:
        return None
    if -6 <= day <= -2:
        return -1
    if -1 <= day <= 3:
        return 0
    if day >= 4:
        return 1 + (day - 4) // 5
    return None


def arm_of_session(session: str, days: list[str]) -> str | None:
    week = cycle_week(cycle_day(session, days))
    if week is None or week > 6:
        return None
    return "EVEN" if week in EVEN else "ODD" if week in ODD else None


class FOMCCStrategy:
    """`on_minute(minute, emit) -> signal | None`, the paper runner's contract. Long only."""

    def __init__(self, days: list[str], *, mode: str = "EVEN", tick: float = 0.25, evaluation_sessions=None,
                 stop_fraction: float = STOP_FRACTION):
        if mode not in ("EVEN", "ODD", "ALL"):
            raise ValueError(f"unknown mode {mode}")
        self.days, self.mode, self.tick, self.stop_fraction = sorted(days), mode, tick, stop_fraction
        self.evaluation = set(evaluation_sessions) if evaluation_sessions is not None else None
        self.recent: list = []      # this session's minutes, at most five (the policy's liquidity input)

    def wants(self, session: str) -> bool:
        arm = arm_of_session(session, self.days)
        return arm is not None and (self.mode == "ALL" or arm == self.mode)

    def on_minute(self, m, emit):
        if self.recent and self.recent[-1].session != m.session:
            self.recent = []
        self.recent = (self.recent + [m])[-5:]
        if m.et_minute != SIGNAL_MINUTE:
            return None
        if self.evaluation is not None and m.session not in self.evaluation:
            return None
        arm = arm_of_session(m.session, self.days)
        if not self.wants(m.session):
            emit("RULE_EVAL", result="NO_SETUP", bar_end=m.iso_end_et, candidate=0, blockers=[f"CYCLE_{arm or 'NONE'}"])
            return None
        close = float(m.close)
        stop = tickround(close * (1 - self.stop_fraction), self.tick, 1)
        volume5 = sum(float(x.volume) for x in self.recent if x.session == m.session and x.et_minute > SIGNAL_MINUTE - 5)
        emit("RULE_EVAL", result="SIGNAL", bar_end=m.iso_end_et, candidate=1, blockers=[])
        return {"config": f"FOMCC-{self.mode}", "session": m.session, "contract": m.contract, "signal_time": m.iso_end_et,
                "direction": 1, "cycle_day": cycle_day(m.session, self.days), "cycle_arm": arm, "signal_close": close,
                "stop": stop, "limit": close, "prior5_volume": volume5, "signal_eligible": True, "reason": "ELIGIBLE",
                "setup": "fomc_cycle_even_weeks"}


def run_stage(out_dir: Path, *, market: str, data, spec: dict, spec_sha: str, calendar: tr.Calendar,
              evaluation: list[str], feed: dict, days: list[str]) -> dict:
    """Run every spec run. Returns {run_name: (run_id, report)}."""
    economics = spec["data"]["stage_E"]["economics"]
    reports = {}
    for run_name, r in spec["runs"].items():
        layer = spec["sizing_layers"][r["layer"]]
        folder = Path(out_dir) / run_name
        folder.mkdir(parents=True, exist_ok=False)
        strategy = FOMCCStrategy(days, mode=r["strategy"], tick=economics["tick"], evaluation_sessions=evaluation)
        policy = C1DecisionPolicy(tick=economics["tick"], point_value=economics["point_value"], fee=economics["fee_usd"],
                                  rules=C1Rules(**layer["rules"]))
        run = PaperRun(run_id=f"{spec['id']}:{run_name}", mode="HISTORICAL_REPLAY", strategy=strategy,
                       strategy_config={"strategy": f"FOMCC-{r['strategy']}", "layer": r["layer"], "spec_sha256": spec_sha,
                                        "trials": sorted(k for k, t in spec["trials"].items() if t["run"] == run_name)},
                       symbol=market, journal_path=folder / "journal.jsonl", calendar=calendar, kill_path=folder / "KILL-not-used",
                       registration=spec["id"], rewards=[Fraction(x) for x in r["rewards"]], slip_ticks=r["slip"],
                       entry_eligible_bars=spec["strategy"]["entry_eligible_bars"], flat_et_minute=spec["strategy"]["flat_et_minute"],
                       evaluation_sessions=evaluation, policy=policy, entry_kind=spec["strategy"]["entry_kind"],
                       account_factory=account_for(layer), feed=feed)
        run.run(data)
        report = build(folder / "journal.jsonl")
        (folder / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
        reports[run_name] = (run.run_id, report)
    return reports


def per_session_contrast(spec: dict, reports: dict, evaluation: list[str], days: list[str]) -> dict:
    """The paper's contrast on traded sessions: mean net of EVEN-arm trades minus mean net of ODD-arm trades (USD),
    with a moving-block bootstrap over sessions (block 10, 10,000 draws, seed 20261113). Descriptive companion to H2."""
    ev = [x["net_cents"] / 100 for x in trades_of(spec, reports, spec["evaluation"]["primary"], evaluation)]
    od = [x["net_cents"] / 100 for x in trades_of(spec, reports, spec["evaluation"]["control"], evaluation)]
    rng = np.random.default_rng(20261113)

    def boot(xs):
        xs = np.array(xs)
        n = len(xs)
        if n < 20:
            return np.full(10000, np.nan)
        nb = int(np.ceil(n / 10))
        starts = rng.integers(0, n - 10 + 1, size=(10000, nb))
        idx = (starts[:, :, None] + np.arange(10)[None, None, :]).reshape(10000, -1)[:, :n]
        return xs[idx].mean(axis=1)
    diff = boot(ev) - boot(od)
    return {"even_trades": len(ev), "odd_trades": len(od), "even_mean_net_usd": float(np.mean(ev)) if ev else None,
            "odd_mean_net_usd": float(np.mean(od)) if od else None,
            "difference_usd": (float(np.mean(ev) - np.mean(od)) if ev and od else None),
            "difference_ci95": [float(np.nanpercentile(diff, 2.5)), float(np.nanpercentile(diff, 97.5))] if ev and od else None}
