"""Worker for one registered development backtest. Started only by the MCP tools.

Uses the corrected signals, the frozen engine and the existing risk replay. It opens
only the bound development snapshot, holds the research engine's lock, enforces time
and memory limits, verifies its own result, and records the outcome last.
"""
from __future__ import annotations

import fcntl
import json
import resource
import signal
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import diagnose_htf_study as diagnose  # noqa: E402
import pandas as pd  # noqa: E402
import run_htf_modifications as mods  # noqa: E402
from src.arca_mcp import research_operator, tools  # noqa: E402
from src.backtest import research_execution as execution  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.backtest.funded_account_compliance import replay_account_risk  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402
from src.utils.log_sanitize import mask_secrets  # noqa: E402

MAX_MEMORY_MB = 1500
FORBIDDEN_DATA_ROOT = "data/futures/massive"


class Stopped(Exception):
    def __init__(self, state, detail):
        super().__init__(detail)
        self.state, self.detail = state, detail


def now():
    return datetime.now(timezone.utc).isoformat()


def peak_mb():
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 1)


def update(folder, **fields):
    path = folder / "job.json"
    job = json.loads(path.read_text())
    job.update(fields)
    w.write(path, job)


def check_memory():
    if peak_mb() > MAX_MEMORY_MB:
        raise Stopped("failed", f"Memory limit of {MAX_MEMORY_MB} MB exceeded")


def admitted_data(registration):
    """Open only the registered snapshot, confined to the validated window."""
    market, window = registration["config"]["market"], registration["window"]
    info = diagnose.load_market_binding(market)
    if info["sha256"] != registration["data_sha256"]:
        raise Stopped("failed", "The admitted data changed since registration")
    if str(info["snapshot"]).startswith(FORBIDDEN_DATA_ROOT):
        raise Stopped("failed", "The binding points at mixed partitions")
    if max(info["admitted_sessions"]) > mods.LAST_DEVELOPMENT_SESSION:
        raise Stopped("failed", "The snapshot reaches beyond the development window")
    for low, high, reason in tools.RESERVED_WINDOWS:
        if any(low <= s <= high for s in info["admitted_sessions"]):
            raise Stopped("failed", f"The snapshot contains the {reason}")
    sessions = [s for s in info["evaluation_sessions"] if window["from"] <= s <= window["to"]]
    if len(sessions) != window["evaluation_sessions"]:
        raise Stopped("failed", "The session count differs from the registration")
    loaded_info, minute = diagnose.load_market(market)
    if loaded_info != info:
        raise Stopped("failed", "Admission binding changed during load")
    return {**info, "evaluation_sessions": sessions}, minute


def causal_problems(config, trades, minute, info, tick):
    """A traded signal must exist, unchanged, on data cut at its bar's close."""
    problems = []
    for trade in trades:
        signal_time = trade.get("signal_bar_end") or trade["signal_time"]
        seen = minute[minute.bar_start_et < pd.Timestamp(signal_time)]
        rows = mods.scaled_signals(config, seen, w.features(seen, config["tf"]), info, tick)
        match = [r for r in rows if r["signal_time"] == signal_time]
        if len(match) != 1 or match[0]["direction"] != trade["direction"] or abs(match[0]["stop"] - trade["initial_stop"]) > 1e-9:
            problems.append(f"{signal_time}: signal changes without future data")
    return problems


def verify(folder, config, runs, card, minute, info):
    spec = mods.PRODUCTS[config["market"]]
    bars = minute.set_index("bar_start_et")
    problems = []
    for scenario, slip in ((runs[1], 1), (runs[3], 3)):
        mods.check_trades(scenario["trades"], bars, spec, slip, config["id"], set(info["evaluation_sessions"]), info.get("roll_sessions", []), problems)
    if replay_account_risk(runs[1]["equity_ranges"], runs[1]["sessions"], runs[1]["metrics"]) != card["account_risk"]["base"]:
        problems.append("Account risk differs on replay")
    problems += causal_problems(config, runs[1]["trades"], minute, info, spec["tick"])
    return problems


def run(key, max_seconds, budget_stop=None):
    folder = tools.MCP_FOLDER / key
    if w.sha(folder / "registration.json") != (folder / "registration.sha256").read_text().strip():
        raise Stopped("failed", "The registration changed after it was written")
    registration = w.read(folder / "registration.json")
    config = registration["config"]
    update(folder, state="running", stage="loading admitted data")
    w.OUTPUT.mkdir(parents=True, exist_ok=True)
    lock = (w.OUTPUT / ".execution.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as exc:
        raise Stopped("failed", "Another process owns the research engine") from exc
    info, minute = admitted_data(registration)
    coverage = research_operator.bar_coverage(minute, info)
    w.write(folder / "coverage.json", coverage)
    if coverage["problems"]:
        raise Stopped("failed", f"Bar coverage failed before any signal ran: {coverage['problems'][:3]}")
    market, spec = config["market"], mods.PRODUCTS[config["market"]]
    execution.PRODUCTS.update({market: spec})
    check_memory()
    update(folder, stage="building signals")
    frame = w.features(minute, config["tf"])
    raw = mods.scaled_signals(config, minute, frame, info, spec["tick"])
    by_session = {str(k): g for k, g in minute.groupby("session_end_date")}
    signals, dropped = mods.prepare_signals(config, raw, by_session, {}, spec["tick"])
    check_memory()
    update(folder, stage="running engine at 1 and 3 ticks")
    runs = mods.run_scenarios(config, signals, minute, info)
    card = mods.card_for(config, runs, dropped)
    check_memory()
    w.write(folder / "base.json", {**runs[1], "dropped_signals": dropped})
    w.write(folder / "stress_3_tick.json", runs[3])
    w.write(folder / "card.json", card)
    update(folder, state="verifying", stage="checking fills and replaying signals")
    problems = verify(folder, config, runs, card, minute, info)
    w.write(folder / "verification.json", {"verification": "PASSED" if not problems else "FAILED", "problems": problems[:50], "trades_checked": len(runs[1]["trades"]) + len(runs[3]["trades"]), "signals_replayed": len(runs[1]["trades"]), "broker_execution_enabled": False})
    if problems:
        raise Stopped("failed", f"Verification found {len(problems)} problems, so no outcome was recorded")
    if budget_stop is not None:
        budget_stop.set()  # Final small registry transaction must not be interrupted.
    # Past this point the result is final, so a stop or timeout must not interrupt the registry write.
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    signal.alarm(0)
    registry.record_experiment_outcome(strategy_id=config["id"], plan_sha256=registration["plan_sha256"], status="EXPLORATORY_DEVELOPMENT_RESULT",
                                       outcome={"card_sha256": w.sha(folder / "card.json"), "net_profit": card["net_base_usd"], "stress_net": card["net_3_tick_usd"], "commission_usd": card["fees_usd"], "trades": card["trades"], "disposition": card["disposition"]},
                                       source=str(folder.relative_to(ROOT)), recorded_at=now())
    sealed = {p.name: w.sha(p) for p in sorted(folder.iterdir()) if p.name in ("registration.json", "coverage.json", "base.json", "stress_3_tick.json", "card.json", "verification.json")}
    (folder / "CHECKSUMS.json").write_text(json.dumps(sealed, indent=2) + "\n")
    update(folder, state="completed", stage=None, finished_at=now(), peak_memory_mb=peak_mb())


def main():
    key, max_seconds = sys.argv[1], int(sys.argv[2])
    if not tools.JOB_KEY.match(key):
        raise SystemExit(2)
    folder = tools.MCP_FOLDER / key

    def stop_cancelled(*_):
        raise Stopped("cancelled", "Cancelled on request. The registered trial stays counted.")

    def stop_timed_out(*_):
        raise Stopped("timed_out", f"Stopped at the {max_seconds} second limit")

    signal.signal(signal.SIGTERM, stop_cancelled)
    signal.signal(signal.SIGALRM, stop_timed_out)
    signal.alarm(max_seconds)
    resource.setrlimit(resource.RLIMIT_CPU, (max_seconds + 30, max_seconds + 60))
    from src.arca_mcp.resource_budget import start_watchdog
    budget_stop = start_watchdog(
        lambda reason: update(folder, state="failed", stage=None, detail=reason,
                              finished_at=now(), peak_memory_mb=peak_mb()),
        memory_mb=MAX_MEMORY_MB, seconds=max_seconds)
    try:
        run(key, max_seconds, budget_stop)
    except Stopped as stopped:
        update(folder, state=stopped.state, stage=None, detail=mask_secrets(stopped.detail), finished_at=now(), peak_memory_mb=peak_mb())
        raise SystemExit(1)
    except Exception as exc:
        update(folder, state="failed", stage=None, detail=mask_secrets(f"{type(exc).__name__}: {exc}")[:500], finished_at=now(), peak_memory_mb=peak_mb())
        raise SystemExit(1)

    finally:
        budget_stop.set()


if __name__ == "__main__":
    main()
