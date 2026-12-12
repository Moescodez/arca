"""TF-MNQ-C1-INDEPENDENT-02 implementation: unchanged MNQ-C1 on unseen NQ history 2019-05-06..2022-10-21.

The design is frozen in docs/research/c1_hist_b/SPEC_v1.json (registered by its sha256 before any data was fetched).
This module executes it with forward protocol v2's pinned modules, none of them edited:
- admission: the prospective collector's `_select_contract` roll candidates and `_normalize` 390-minute admission, applied
  to Databento raw rows converted to the collector's raw format; prices must sit on the 0.25 grid;
- runs: `PaperRun` with `C1Strategy` / `C1RandomControl`, `C1DecisionPolicy` and `replay_resting_limit_v2` (LIMIT, 5 bars,
  same-bar re-entry blocked), as forward.rebuild builds them, with the spec's two sizing layers;
- evaluation: `forward_stats.evaluate`, unchanged.
Run mode is HISTORICAL_REPLAY, the ledger's only historical mode that is not a reproduction (the pinned ledger has no
"independent historical" mode); B's own outputs label it a preregistered independent historical test.
"""
from __future__ import annotations

import hashlib
import io
import json
from collections import Counter, defaultdict
from datetime import date, datetime
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd

from src.paper_execution import forward_stats
from src.paper_execution import topstep_rules as tr
from src.paper_execution.c1_policy import C1DecisionPolicy, C1Rules
from src.paper_execution.c1_random_control import C1RandomControl
from src.paper_execution.c1_strategy import C1Strategy
from src.paper_execution.profiles import research_account
from src.paper_execution.report import build
from src.paper_execution.runner import PaperRun, minute_frame, reward_label
from src.research.prospective_futures_collector import _normalize, _select_contract

ROOT = Path(__file__).resolve().parents[2]
SPEC = ROOT / "docs/research/c1_hist_b/SPEC_v1.json"
TICK = 0.25
RAW_COLUMNS = ("ts_event", "open", "high", "low", "close", "volume", "symbol")


def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_spec() -> tuple[dict, str]:
    return json.loads(SPEC.read_text()), sha(SPEC)


# ---------------------------------------------------------------- raw Databento rows -> collector raw format
def load_raw(raw_dir: Path, symbols: set[str]) -> dict[tuple[str, str], pd.DataFrame]:
    """(ticker, session) -> raw rows in the collector's format, regular-hours minutes only. Outright symbols only."""
    frames = []
    for path in sorted(Path(raw_dir).glob("ohlcv-1m_*.csv")):
        df = pd.read_csv(path, usecols=list(RAW_COLUMNS), dtype={"symbol": str})
        df = df[df.symbol.isin(symbols)]
        ts = pd.to_datetime(df.ts_event, utc=True)
        et = ts.dt.tz_convert("America/New_York")
        clock = et.dt.hour * 60 + et.dt.minute
        keep = (clock >= 570) & (clock < 960) & (et.dt.weekday < 5)
        df, ts, et = df[keep], ts[keep], et[keep]
        frames.append(pd.DataFrame({"window_start": ts.astype("datetime64[ns, UTC]").astype("int64").to_numpy(),
                                    "open": df.open.to_numpy(float), "high": df.high.to_numpy(float),
                                    "low": df.low.to_numpy(float), "close": df.close.to_numpy(float),
                                    "volume": df.volume.to_numpy(float), "session_end_date": et.dt.date.astype(str).to_numpy(),
                                    "ticker": df.symbol.to_numpy()}))
    allrows = pd.concat(frames, ignore_index=True).sort_values(["ticker", "window_start"], kind="mergesort")
    dup = allrows.duplicated(["ticker", "window_start"])
    if dup.any():
        raise ValueError(f"duplicate raw minutes across files: {int(dup.sum())}")
    return {(t, d): g.reset_index(drop=True) for (t, d), g in allrows.groupby(["ticker", "session_end_date"], sort=True)}


def definitions(raw_dir: Path, symbols: set[str]) -> dict[str, dict]:
    out = {}
    for path in sorted(Path(raw_dir).glob("definition_*.csv")):
        df = pd.read_csv(path, dtype=str)
        for _, r in df[df.raw_symbol.isin(symbols)].iterrows():
            out.setdefault(r.raw_symbol, {"expiration": r.get("expiration"), "min_price_increment": r.get("min_price_increment"),
                                          "instrument_class": r.get("instrument_class"), "instrument_id": r.get("instrument_id"),
                                          "asset": r.get("asset"), "exchange": r.get("exchange")})
    return out


# ---------------------------------------------------------------- admission (collector rules)
def admit(raw: dict, scheduled: list[str], early_close: dict) -> dict:
    """Session by session, in calendar order, exactly as the collector would have admitted them."""
    admitted, refused, rows, frames = [], [], [], []
    prior_volumes = None                                     # candidate_rth_volume of the previous ADMITTED session
    for day in scheduled:
        d = date.fromisoformat(day)
        candidates = _select_contract("NQ", d)
        fetched, coverage = {}, {}
        for t in candidates:
            r = raw.get((t, day))
            frame, defects = _normalize(r if r is not None else pd.DataFrame(), t, d, require_complete_rth=False)
            coverage[t] = {"rth_bars": 0 if frame is None else len(frame), "issues": defects}
            if frame is not None:
                fetched[t] = frame
        selected = candidates[0] if candidates else None
        if prior_volumes and len(candidates) == 2 and all(t in prior_volumes for t in candidates):
            selected = max(candidates, key=lambda t: prior_volumes[t])
        volumes = {t: float(f.volume.sum()) for t, f in fetched.items()}
        issues = [] if selected in fetched and not coverage[selected]["issues"] else \
            [f"{selected}:{i}" for i in (coverage.get(selected, {}).get("issues") or ["provider_unavailable"])]
        if not issues:
            f = fetched[selected]
            p = f[["open", "high", "low", "close"]].to_numpy(dtype=float) / TICK
            if (abs(p - p.round()) > 1e-6).any():
                issues = [f"{selected}:prices_off_tick_grid"]
        row = {"session": day, "candidates": candidates, "selected_contract": selected, "candidate_rth_volume": volumes,
               "coverage": coverage, "early_close": day in early_close}
        if issues:
            refused.append({**row, "issues": issues})
            continue
        admitted.append(day)
        rows.append(row)
        prior_volumes = volumes
        frames.append(fetched[selected])
    return {"admitted": admitted, "refused": refused, "rows": rows, "frames": frames}


def canonical(frames: list[pd.DataFrame]) -> tuple[pd.DataFrame, str]:
    cols = ["window_start", "open", "high", "low", "close", "volume", "session_end_date", "selected_contract"]
    frame = pd.concat(frames, ignore_index=True)
    buf = io.StringIO()
    frame[cols].to_csv(buf, index=False, float_format="%.6f")
    return frame, hashlib.sha256(buf.getvalue().encode()).hexdigest()


# ---------------------------------------------------------------- runs
class OneFilteredRecordPerBar:
    """Journal-only repair for TF-MNQ-C1-INDEPENDENT-02-TECHNICAL-FAILURE-1. Wraps C1RandomControl unchanged.

    The pinned runner journals each FILTERED candidate of a minute under one id ("{session}:{bar_end}:filtered"). With
    3+ control draws on one bar the control emits a FILTERED record per surplus draw; two records with different
    directions collide and the journal refuses the second. This wrapper forwards the unique FILTERED payloads of a bar:
    one payload passes unchanged (what the pinned runner records), several distinct ones become one combined record.
    The control's return value, the only thing that can trade, is passed through untouched."""

    def __init__(self, inner):
        self.inner = inner

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def on_minute(self, m, emit):
        held = []
        out = self.inner.on_minute(m, lambda kind, **p: held.append((kind, p)))
        bars: dict = {}
        for kind, p in held:
            if kind == "RULE_EVAL" and p.get("result") == "FILTERED":
                group = bars.setdefault(p.get("bar_end"), [])
                if p not in group:
                    group.append(p)
            else:
                emit(kind, **p)
        for bar_end, group in bars.items():
            if len(group) == 1:
                emit("RULE_EVAL", **group[0])
            else:
                emit("RULE_EVAL", result="FILTERED", candidate=[g.get("candidate") for g in group],
                     blockers=[b for g in group for b in (g.get("blockers") or [])], bar_end=bar_end)
        return out


def account_for(layer: dict):
    a = layer["account"]
    if isinstance(a, str):
        return lambda: research_account("50K")
    return lambda: tr.Account(a["kind"], "50K", a["starting_balance_cents"], a["mll_cents"], a["lock_cents"],
                              a["dll_cents"], a["max_micros"])


def run_all(out_dir: Path, *, data, spec: dict, spec_sha: str, binding_sha: str, calendar: dict, evaluation: list[str]) -> dict:
    out_dir = Path(out_dir)
    cal = tr.Calendar(calendar["source"], early_close={date.fromisoformat(d): datetime.strptime(t, "%H:%M").time()
                                                       for d, t in calendar["early_close"].items()})
    reports = {}
    for run_name, r in spec["runs"].items():
        layer = spec["sizing_layers"][r["layer"]]
        folder = out_dir / run_name
        folder.mkdir(parents=True, exist_ok=False)
        strategy = (C1Strategy(calendar["scheduled_sessions"], evaluation_sessions=evaluation) if r["strategy"] == "C1" else
                    OneFilteredRecordPerBar(C1RandomControl(calendar["scheduled_sessions"], seed=spec["control"]["seed"],
                                                            evaluation_sessions=evaluation)))
        policy = C1DecisionPolicy(tick=TICK, point_value=2.0, fee=1.22, rules=C1Rules(**layer["rules"]))
        run = PaperRun(run_id=f"{spec['id']}:{run_name}", mode="HISTORICAL_REPLAY", strategy=strategy,
                       strategy_config={"strategy": r["strategy"], "layer": r["layer"], "spec_sha256": spec_sha,
                                        "trials": sorted(k for k, t in spec["trials"].items() if t["run"] == run_name),
                                        "control_seed": spec["control"]["seed"] if r["strategy"] == "CONTROL" else None},
                       symbol="MNQ", journal_path=folder / "journal.jsonl", calendar=cal, kill_path=folder / "KILL-not-used",
                       registration=spec["id"], rewards=[Fraction(x) for x in r["rewards"]], slip_ticks=r["slip"],
                       entry_eligible_bars=spec["strategy"]["entry_eligible_bars"], flat_et_minute=spec["strategy"]["flat_et_minute"],
                       evaluation_sessions=evaluation, policy=policy, entry_kind=spec["strategy"]["entry_kind"],
                       account_factory=account_for(layer),
                       feed={"kind": "preregistered_independent_historical", "product": "NQ", "source": "Databento GLBX.MDP3",
                             "spec_sha256": spec_sha, "admission_binding_sha256": binding_sha,
                             "calendar_sha256": spec["calendar"]["sha256"]})
        run.run(data)
        report = build(folder / "journal.jsonl")
        (folder / "report.json").write_text(json.dumps(report, indent=2, default=str) + "\n")
        reports[run_name] = (run.run_id, report)
    return reports


def trial_rows(spec: dict, reports: dict, trial: str, evaluation: list[str]) -> list[dict]:
    t = spec["trials"][trial]
    run_id, report = reports[t["run"]]
    arm = f"{run_id}:{reward_label(Fraction(t['reward']))}"
    return forward_stats.trade_rows(report, arm, spec["runs"][t["run"]]["slip"], 50, evaluation)


def evaluate(spec: dict, reports: dict, evaluation: list[str]) -> dict:
    e = spec["evaluation"]
    run_id, rep = reports[spec["trials"][e["primary"]]["run"]]
    halted = rep["arms"][f"{run_id}:{reward_label(Fraction(spec['trials'][e['primary']]['reward']))}"]["halted"]
    return forward_stats.evaluate(
        primary=trial_rows(spec, reports, e["primary"], evaluation), control=trial_rows(spec, reports, e["control"], evaluation),
        stress=trial_rows(spec, reports, e["stress"], evaluation),
        secondaries={k: trial_rows(spec, reports, v, evaluation) for k, v in e["secondaries"].items()},
        sessions=evaluation, primary_halted=halted, first_session=evaluation[0] if evaluation else None,
        today=date.fromisoformat(evaluation[-1]) if evaluation else date.min)


def descriptive(spec: dict, reports: dict, evaluation: list[str]) -> dict:
    out = {}
    for trial, t in spec["trials"].items():
        run_id, report = reports[t["run"]]
        arm = report["arms"][f"{run_id}:{reward_label(Fraction(t['reward']))}"]
        trades = [x for x in arm["trades"] if x["exit_kind"] != "OPEN" and x["session"] in set(evaluation)]
        rows = trial_rows(spec, reports, trial, evaluation)
        by_year = defaultdict(list)
        for x, rr in zip(trades, rows):
            by_year[x["session"][:4]].append((x["net_cents"], rr["net_r"]))
        risk = [(abs(x["entry_fill"] - x["stop"]) + spec["runs"][t["run"]]["slip"]) * 50 * x["quantity"] + x["fees_cents"] for x in trades]
        out[trial] = {
            "role": t["role"], "trades": len(trades), "net_usd": sum(x["net_cents"] for x in trades) / 100,
            "mean_net_r": float(np.mean([r["net_r"] for r in rows])) if rows else None,
            "win_rate": float(np.mean([x["net_cents"] > 0 for x in trades])) if trades else None,
            "fees_usd": sum(x["fees_cents"] for x in trades) / 100,
            "fee_share_of_risk": float(np.mean([x["fees_cents"] / k for x, k in zip(trades, risk)])) if trades else None,
            "by_year": {y: {"trades": len(v), "net_usd": sum(a for a, _ in v) / 100, "mean_net_r": float(np.mean([b for _, b in v]))}
                        for y, v in sorted(by_year.items())},
            "long": {"trades": sum(x["side"] == 1 for x in trades), "net_usd": sum(x["net_cents"] for x in trades if x["side"] == 1) / 100},
            "short": {"trades": sum(x["side"] == -1 for x in trades), "net_usd": sum(x["net_cents"] for x in trades if x["side"] == -1) / 100},
            "exits": dict(Counter(x["exit_kind"] for x in trades)), "halted": arm["halted"], "decisions": arm.get("decisions"),
            "max_closed_trade_drawdown_usd": arm["stats"]["max_closed_trade_drawdown_cents"] / 100}
    return out
