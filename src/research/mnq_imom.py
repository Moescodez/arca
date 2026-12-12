"""TF-MNQ-IMOM-v1: market intraday momentum on MNQ. Design frozen in docs/research/mnq_imom/SPEC_v1.json.

One decision per session: at the close of the bar ending 15:25 ET, trade in the direction of the return from the
prior regular session's 16:00 ET close (the 15:59 minute's close) to that 15:25 close; limit entry at the 15:25 close
for three bars (replay_resting_limit_v2), a 0.70% protective stop, no target, forced flat at 15:55 ET.

Executed with the pinned paper engine unchanged (PaperRun, C1DecisionPolicy, report.build, forward_stats.evaluate);
only the signal is new. Causal: the signal uses minutes up to and including 15:24-15:25; nothing later is visible.
Stage E re-admits Candidate B's NQ bars with B's own unchanged functions and refuses to run on any hash mismatch.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import date, datetime
from fractions import Fraction
from pathlib import Path

import numpy as np

from src.paper_execution import forward_stats
from src.paper_execution import topstep_rules as tr
from src.paper_execution.c1_policy import C1DecisionPolicy, C1Rules
from src.paper_execution.profiles import research_account
from src.paper_execution.report import build
from src.paper_execution.runner import PaperRun, reward_label

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "docs/research/mnq_imom/SPEC_v1.json"
SPECS = {"v1": SPEC, "v2": ROOT / "docs/research/mnq_imom/SPEC_v2.json"}
SIGNAL_MINUTE = 924            # the minute 15:24-15:25 ET: its close is the 15:25 bar close
PRIOR_CLOSE_MINUTE = 959       # the minute 15:59-16:00 ET: the regular session's last close
STOP_FRACTION = 0.007


def tickround(x: float, tick: float, away_from_trade: int) -> float:
    """Round to the tick grid: down for a long's stop (away below), up for a short's (away above)."""
    steps = math.floor(x / tick + 1e-9) if away_from_trade > 0 else math.ceil(x / tick - 1e-9)
    return round(steps * tick, 10)


def control_direction(seed: int, session: str) -> int:
    return 1 if hashlib.sha256(f"{seed}:{session}".encode()).digest()[0] % 2 == 0 else -1


class IMOMStrategy:
    """`on_minute(minute, emit) -> signal | None`, the paper runner's contract.

    mode IMOM trades sign(r_rod); CONTROL trades a seeded coin-flip direction and LONG always +1, both only on sessions
    where IMOM itself would trade, with the same times, limits and stop distances."""

    def __init__(self, scheduled_sessions: list[str], *, mode: str = "IMOM", seed: int | None = None, tick: float = 0.25,
                 evaluation_sessions=None, stop_fraction: float = STOP_FRACTION):
        if mode not in ("IMOM", "CONTROL", "LONG"):
            raise ValueError(f"unknown mode {mode}")
        if mode == "CONTROL" and seed is None:
            raise ValueError("CONTROL needs a seed")
        calendar = sorted(set(scheduled_sessions))
        self.previous = {day: calendar[i - 1] if i else None for i, day in enumerate(calendar)}
        self.mode, self.seed, self.tick, self.stop_fraction = mode, seed, tick, stop_fraction
        self.evaluation = set(evaluation_sessions) if evaluation_sessions is not None else None
        self.closes: dict[str, tuple[str, float]] = {}      # session -> (contract, 16:00 close)
        self.recent: list = []                              # the last five minutes of the current session

    def on_minute(self, m, emit):
        if self.recent and self.recent[-1].session != m.session:
            self.recent = []
        self.recent = (self.recent + [m])[-5:]
        if m.et_minute == PRIOR_CLOSE_MINUTE:
            self.closes[m.session] = (m.contract, float(m.close))
        if m.et_minute != SIGNAL_MINUTE:
            return None
        prior = self.closes.get(self.previous.get(m.session))
        if prior is None or prior[0] != m.contract:
            emit("RULE_EVAL", result="NO_SETUP", bar_end=m.iso_end_et, candidate=0,
                 blockers=["NO_PRIOR_CLOSE" if prior is None else "CONTRACT_CHANGE"])
            return None
        close = float(m.close)
        r_rod = close / prior[1] - 1.0
        sign = 1 if r_rod > 0 else -1 if r_rod < 0 else 0
        emit("RULE_EVAL", result="SIGNAL" if sign else "NO_SETUP", bar_end=m.iso_end_et, candidate=sign, blockers=[])
        if not sign or (self.evaluation is not None and m.session not in self.evaluation):
            return None
        direction = sign if self.mode == "IMOM" else 1 if self.mode == "LONG" else control_direction(self.seed, m.session)
        volume5 = sum(float(x.volume) for x in self.recent if x.session == m.session and x.et_minute > SIGNAL_MINUTE - 5)
        stop = tickround(close * (1 - direction * self.stop_fraction), self.tick, direction)
        return {"config": f"IMOM-{self.mode}", "session": m.session, "contract": m.contract, "signal_time": m.iso_end_et,
                "direction": direction, "imom_direction": sign, "signal_close": close, "prior_close": prior[1],
                "r_rod": r_rod, "stop": stop, "limit": close, "prior5_volume": volume5,
                "signal_eligible": True, "reason": "ELIGIBLE", "setup": "market_intraday_momentum"}


# ---------------------------------------------------------------- runs

def load_spec(path: Path = SPEC) -> tuple[dict, str]:
    raw = Path(path).read_bytes()
    return json.loads(raw), hashlib.sha256(raw).hexdigest()


def account_for(layer: dict):
    a = layer["account"]
    if isinstance(a, str):
        return lambda: research_account("50K")
    return lambda: tr.Account(a["kind"], "50K", a["starting_balance_cents"], a["mll_cents"], a["lock_cents"],
                              a["dll_cents"], a["max_micros"])


def run_stage(out_dir: Path, *, stage: str, market: str, data, spec: dict, spec_sha: str, calendar: tr.Calendar,
              scheduled: list[str], evaluation: list[str], feed: dict) -> dict:
    """Run every spec run of one stage and market. Returns {run_name: (run_id, report)}."""
    economics = spec["data"]["stage_D"]["markets"][market] if stage == "D" else spec["data"]["stage_E"]["economics"]
    reports = {}
    for run_name, r in spec["runs"].items():
        if r["stage"] != stage or r["market"] != market:
            continue
        layer = spec["sizing_layers"][r["layer"]]
        folder = Path(out_dir) / run_name
        folder.mkdir(parents=True, exist_ok=False)
        strategy = IMOMStrategy(scheduled, mode=r["strategy"], seed=spec["control"]["seed"] if r["strategy"] == "CONTROL" else None,
                                tick=economics["tick"], evaluation_sessions=evaluation, stop_fraction=STOP_FRACTION)
        policy = C1DecisionPolicy(tick=economics["tick"], point_value=economics["point_value"], fee=economics["fee_usd"],
                                  rules=C1Rules(**layer["rules"]))
        run = PaperRun(run_id=f"{spec['id']}:{run_name}", mode="HISTORICAL_REPLAY", strategy=strategy,
                       strategy_config={"strategy": f"IMOM-{r['strategy']}", "layer": r["layer"], "spec_sha256": spec_sha,
                                        "trials": sorted(k for k, t in spec["trials"].items() if t["run"] == run_name),
                                        "control_seed": spec["control"]["seed"] if r["strategy"] == "CONTROL" else None},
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


def arm_of(spec: dict, reports: dict, trial: str) -> dict:
    t = spec["trials"][trial]
    run_id, report = reports[t["run"]]
    return report["arms"][f"{run_id}:{reward_label(Fraction(t['reward']))}"]


def trades_of(spec: dict, reports: dict, trial: str, evaluation: list[str]) -> list[dict]:
    keep = set(evaluation)
    return [x for x in arm_of(spec, reports, trial)["trades"] if x["exit_kind"] != "OPEN" and x["session"] in keep]


def signals_of(spec: dict, reports: dict, trial: str) -> int:
    """Signals the runner accepted for evaluation sessions (the denominator of the fill rate)."""
    run_id, report = reports[spec["trials"][trial]["run"]]
    return int(report["signals"]["traded"])


def trial_rows(spec: dict, reports: dict, trial: str, evaluation: list[str], tick_value_cents: int) -> list[dict]:
    t = spec["trials"][trial]
    run_id, report = reports[t["run"]]
    arm = f"{run_id}:{reward_label(Fraction(t['reward']))}"
    return forward_stats.trade_rows(report, arm, spec["runs"][t["run"]]["slip"], tick_value_cents, evaluation)


def summary(trades: list[dict]) -> dict:
    n = len(trades)
    gross = [x["net_cents"] + x["fees_cents"] for x in trades]
    return {"trades": n, "net_usd": sum(x["net_cents"] for x in trades) / 100,
            "mean_net_usd": (sum(x["net_cents"] for x in trades) / n / 100) if n else None,
            "mean_gross_usd": (sum(gross) / n / 100) if n else None,
            "win_rate": float(np.mean([x["net_cents"] > 0 for x in trades])) if n else None,
            "fees_usd": sum(x["fees_cents"] for x in trades) / 100,
            "long": sum(x["side"] == 1 for x in trades), "short": sum(x["side"] == -1 for x in trades),
            "exits": dict(Counter(x["exit_kind"] for x in trades))}


def stage_d_gate(spec: dict, reports: dict, evaluation: list[str], signals: int) -> dict:
    """v1 divided fills by all signals; v2 (fill_rate_denominator = accepted_orders) by the orders the policy accepted."""
    trial = spec["stage_D_gate"]["trial"]
    trades = trades_of(spec, reports, trial, evaluation)
    s = summary(trades)
    accepted = int((arm_of(spec, reports, trial).get("decisions") or {}).get("ACCEPTED", 0))
    denominator = accepted if spec["stage_D_gate"].get("fill_rate_denominator") == "accepted_orders" else signals
    fill_rate = (s["trades"] / denominator) if denominator else None
    passed = bool(s["mean_gross_usd"] is not None and s["mean_gross_usd"] >= 4.44 and fill_rate is not None and fill_rate >= 0.60)
    return {"rule": spec["stage_D_gate"]["rule"], "signals": signals, "accepted_orders": accepted, "fill_rate": fill_rate, **s,
            "decision": "GO" if passed else "ECONOMIC_NO_GO"}


def evaluate(spec: dict, reports: dict, evaluation: list[str]) -> dict:
    e, tv = spec["evaluation"], spec["data"]["stage_E"]["economics"]["tick_value_cents"]
    halted = arm_of(spec, reports, e["primary"])["halted"]
    return forward_stats.evaluate(
        primary=trial_rows(spec, reports, e["primary"], evaluation, tv), control=trial_rows(spec, reports, e["control"], evaluation, tv),
        stress=trial_rows(spec, reports, e["stress"], evaluation, tv), secondaries={},
        sessions=evaluation, primary_halted=halted, first_session=evaluation[0] if evaluation else None,
        today=date.fromisoformat(evaluation[-1]) if evaluation else date.min)


def descriptive(spec: dict, reports: dict, evaluation: list[str], stage: str) -> dict:
    out = {}
    for trial, t in spec["trials"].items():
        if spec["runs"][t["run"]]["stage"] != stage or t["run"] not in reports:
            continue
        trades = trades_of(spec, reports, trial, evaluation)
        by_year = defaultdict(list)
        for x in trades:
            by_year[x["session"][:4]].append(x["net_cents"])
        out[trial] = {"role": t["role"], **summary(trades), "halted": arm_of(spec, reports, trial)["halted"],
                      "decisions": arm_of(spec, reports, trial).get("decisions"),
                      "max_closed_trade_drawdown_usd": arm_of(spec, reports, trial)["stats"]["max_closed_trade_drawdown_cents"] / 100,
                      "by_year": {y: {"trades": len(v), "net_usd": sum(v) / 100} for y, v in sorted(by_year.items())}}
    return out
