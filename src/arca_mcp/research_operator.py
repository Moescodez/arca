"""Arca Operator: one deterministic research workflow, driven through MCP tools.

Start checks the engine and the data records, registers the trial, then launches the
existing job worker. Inspect reports state and failures. Evaluate rechecks the evidence,
writes the report and records the conclusion. Nothing here calculates fills or statistics,
and nothing here reaches TradingView, a broker, or any desktop app.
"""
from __future__ import annotations

import hashlib
import json
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from src.arca_mcp import tools
from src.arca_mcp.tools import ArcaToolError, _require
from src.utils.log_sanitize import mask_secrets

EXPECTED_SESSION_MINUTES = 390
LOG_TAIL_LINES = 20
FAILED_STATES = ("failed", "timed_out", "abandoned", "cancelled")
SERVICE_URL = "http://127.0.0.1:8000/api/terminal/status"
QUALIFIES = "INVESTIGATE_ONLY_NOT_VALIDATED"
NOT_QUALIFIED = "NOT_QUALIFIED_NOT_PURSUED"
NOT_ESTABLISHED = ["Native TradingView parity", "Tick-level fills", "Independent validation", "Actual Topstep account survival"]
MANUAL_VALIDATION = {"status": "NOT_PERFORMED", "operator": "The owner, by hand. This operator never touches TradingView.", "checklist": "docs/research/NATIVE_SESSION_CHECKLIST.md",
                     "note": "The checklist registers its own configuration. A different configuration needs its own native registration first."}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def service_status(url: str = SERVICE_URL) -> dict:
    """Read Arca's own status API on loopback. Optional, because backtests do not need the server."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=3) as response:
            status = json.loads(response.read())
    except (OSError, ValueError, urllib.error.URLError) as exc:
        return {"reachable": False, "detail": type(exc).__name__}
    return {"reachable": True, "broker_enabled": status.get("forward", {}).get("broker_enabled")}


def record_coverage(info: dict, window_sessions: list[str]) -> dict:
    """Check the admission records for a window. Opens no price data, so it can run before registration."""
    scheduled, admitted = set(info["scheduled_sessions"]), set(info["admitted_sessions"])
    excluded = {row["session_end_date"]: row.get("reason") for row in info.get("excluded_sessions", [])}
    problems = []
    if not admitted <= scheduled:
        problems.append(f"{len(admitted - scheduled)} admitted sessions are not on the schedule")
    if scheduled - admitted != set(excluded):
        problems.append("Excluded sessions do not account for every unadmitted session")
    if not set(window_sessions) <= admitted:
        problems.append(f"{len(set(window_sessions) - admitted)} sessions in the window are not admitted")
    if set(window_sessions) & set(excluded):
        problems.append("The window contains an excluded session")
    return {"source": "admission record", "scheduled_sessions": len(scheduled), "admitted_sessions": len(admitted), "excluded_sessions": excluded,
            "evaluation_sessions_in_window": len(window_sessions), "roll_sessions_skipped_in_window": sorted(set(info.get("roll_sessions", [])) & set(window_sessions)),
            "first_session": window_sessions[0] if window_sessions else None, "last_session": window_sessions[-1] if window_sessions else None, "snapshot_sha256": info["sha256"], "problems": problems}


def bar_coverage(minute, info: dict) -> dict:
    """Check the opened snapshot bar by bar. Describes bars only, never a strategy outcome."""
    problems = []
    days = minute.session_end_date.astype(str)
    admitted = set(info["admitted_sessions"])
    if set(days) != admitted:
        problems.append(f"Snapshot sessions differ from the admitted list by {len(set(days) ^ admitted)}")
    if minute.bar_start_utc.duplicated().any():
        problems.append(f"{int(minute.bar_start_utc.duplicated().sum())} duplicate minutes")
    prices = minute[["open", "high", "low", "close"]]
    if prices.isna().any().any() or (prices <= 0).any().any():
        problems.append("Missing or non-positive prices")
    if (minute.high < minute[["open", "close"]].max(axis=1)).any() or (minute.low > minute[["open", "close"]].min(axis=1)).any():
        problems.append("A bar's high or low does not contain its open and close")
    short, gapped, mixed = [], [], []
    for day, group in minute.groupby(days, sort=True):
        if len(group) != EXPECTED_SESSION_MINUTES:
            short.append(day)
        gaps = group.bar_start_et.sort_values().diff().dropna()
        if len(gaps) and not (gaps == gaps.iloc[0]).all():
            gapped.append(day)
        if group.selected_contract.nunique() != 1:
            mixed.append(day)
    for label, rows in (("do not have 390 minutes", short), ("have a gap between minutes", gapped), ("mix contracts", mixed)):
        if rows:
            problems.append(f"{len(rows)} sessions {label}: {rows[:5]}")
    return {"source": "minute bars", "rows": len(minute), "sessions": len(set(days)), "expected_minutes_per_session": EXPECTED_SESSION_MINUTES, "contracts": sorted(minute.selected_contract.astype(str).unique()),
            "first_session": min(days), "last_session": max(days), "result": "PASSED" if not problems else "FAILED", "problems": problems}


def _operator_path(job_id: str) -> Path:
    return tools.MCP_FOLDER / job_id / "operator.json"


def _write_steps(job_id: str, steps: list[dict], request: dict) -> None:
    from src.backtest import research_workbench as w
    w.write(_operator_path(job_id), {"job_id": job_id, "request": request, "steps": steps, "tradingview_used": False, "broker_execution_enabled": False})


def arca_operator_start(market: str, family: str, timeframe_minutes: int, exit_rule: str, entry: str, hypothesis: str, approved: bool, date_from: str | None = None, date_to: str | None = None, max_seconds: int = tools.DEFAULT_JOB_SECONDS) -> dict:
    _require(approved is True, "APPROVAL_REQUIRED", "Set approved=true only after the owner has approved this trial")
    tools._choice(market, tools.RUNNABLE_MARKETS, "market")
    start, end, _ = tools._validated_window(market, date_from, date_to)
    tools.arca_status()  # Reads the registry, which raises if its checksum chain is broken.
    active = tools._active_job()
    _require(active is None, "ENGINE_BUSY", f"Job {active} is running. Nothing was registered.")
    _require(not tools._controller_busy(), "ENGINE_BUSY", "An Arca controller job is running. Nothing was registered.")
    service = service_status()
    _require(service.get("broker_enabled") is not True, "BROKER_ENABLED", "Arca reports broker execution enabled. Nothing was registered.")
    info = tools._load_binding(market)
    coverage = record_coverage(info, [s for s in info["evaluation_sessions"] if start <= s <= end])
    _require(not coverage["problems"], "COVERAGE_FAILED", f"Nothing was registered: {coverage['problems']}")
    steps = [{"step": "preflight", "status": "passed", "at": _now(), "service": service, "coverage": coverage}]
    registered = tools.arca_register_experiment(market, family, timeframe_minutes, exit_rule, entry, hypothesis, approved, date_from, date_to)
    job_id = registered["job_id"]
    request = {"market": market, "family": family, "timeframe_minutes": timeframe_minutes, "exit_rule": exit_rule, "entry": entry, "window": registered["window"], "max_seconds": max_seconds}
    steps.append({"step": "register", "status": "passed", "at": _now(), "strategy_id": registered["strategy_id"], "plan_sha256": registered["plan_sha256"]})
    _write_steps(job_id, steps, request)
    try:
        tools.arca_run_development_backtest(job_id, approved, max_seconds)
    except ArcaToolError as exc:
        steps.append({"step": "start_worker", "status": "failed", "at": _now(), "code": exc.code, "detail": mask_secrets(str(exc))})
        _write_steps(job_id, steps, request)
        return {"job_id": job_id, "state": "start_failed", "counted_trial": True, "failure": steps[-1], "next": "Read the failure. The registered trial stays counted."}
    steps.append({"step": "start_worker", "status": "passed", "at": _now()})
    _write_steps(job_id, steps, request)
    return {"job_id": job_id, "strategy_id": registered["strategy_id"], "state": "started", "counted_trial": True, "coverage": coverage, "next": "Poll arca_operator_inspect, then call arca_operator_evaluate once it completes."}


def _log_tail(folder: Path) -> list[str]:
    path = folder / "worker.log"
    if not path.exists():
        return []
    return [mask_secrets(line)[:500] for line in path.read_text(errors="replace").splitlines()[-LOG_TAIL_LINES:]]


def arca_operator_inspect(job_id: str) -> dict:
    folder = tools._job_path(job_id)
    status = tools.arca_get_job_status(job_id)
    path = _operator_path(job_id)
    view = {**status, "steps": tools._read(path)["steps"] if path.exists() else None, "evaluated": (folder / "evaluation.json").exists(), "tradingview_used": False, "simulated": True}
    if (folder / "coverage.json").exists():
        view["bar_coverage"] = tools._read(folder / "coverage.json")
    if status["state"] in FAILED_STATES:
        view["failure"] = {"state": status["state"], "stage": tools._read(folder / "job.json").get("stage"), "detail": status.get("detail"), "worker_log_tail": _log_tail(folder), "outcome_recorded": _outcome_for(job_id) is not None}
    elif status["state"] in ("starting", "running", "verifying"):
        started = datetime.fromisoformat(status["started_at"])
        elapsed = (datetime.now(timezone.utc) - started).total_seconds()
        view["elapsed_seconds"] = round(elapsed, 1)
        view["past_time_limit"] = elapsed > status["max_seconds"] + 30
    return view


def _outcome_for(job_id: str) -> dict | None:
    registration = tools._read(tools.MCP_FOLDER / job_id / "registration.json")
    for row in tools._registry().read_registry():
        if row["event_type"] == "experiment_outcome" and row.get("plan_sha256") == registration["plan_sha256"]:
            return row
    return None


def _baseline_comparison(run_ref: str, config: dict) -> dict:
    """Compare with the same rules under the other entry model, if a verified run of it exists."""
    other = "IOC" if config["entry"] == "RESTING" else "RESTING"
    rows = tools._registry().read_registry()
    strategy = tools._prior_equivalent(rows, config["market"], config["family"], config["tf"], config["exit"], other)
    if strategy is None:
        return {"status": "NONE", "detail": f"No prior {other} run of these rules on {config['market']}"}
    for study in ("mnq_htf_v2", "mes_htf_v2", "modifications_v1"):
        reference = f"{study}/{strategy}"
        try:
            return {"status": "COMPARED", "against": reference, **tools.arca_compare_results(reference, run_ref)}
        except ArcaToolError as exc:
            if exc.code != "NOT_FOUND":
                return {"status": "NOT_COMPARABLE", "against": reference, "detail": str(exc)}
    return {"status": "NONE", "detail": f"{strategy} is registered, but has no verified run in a listed study"}


def _report_text(evaluation: dict) -> str:
    card = evaluation["result"]
    money = lambda value: f"{'-' if value < 0 else ''}${abs(value):,.2f}"
    window = evaluation["window"]
    extra = card["net_same_fills_by_extra_ticks_per_side"]
    risk = evaluation["risk"]["base"]
    lines = [f"# {evaluation['strategy_id']}", "", f"Simulated results on already-studied development data, {window['from']} to {window['to']}, {window['evaluation_sessions']} sessions. Not independent validation.", "",
             f"**Hypothesis.** {evaluation['hypothesis']}", "", f"**Conclusion: {evaluation['status']}.** Promotion is not available from this workflow.", "", "| Measure | Value |", "|---|---:|",
             f"| Trades | {card['trades']} |", f"| Net at 1 tick | {money(card['net_base_usd'])} |", f"| Fees | {money(card['fees_usd'])} |", f"| Same fills, 2 extra ticks per side | {money(extra['2'])} |",
             f"| Engine at 3 ticks | {money(card['net_3_tick_usd'])} on {card['trades_3_tick']} fills |", f"| Net without best trade | {money(card['net_without_best_trade'])} |",
             f"| Intrabar drawdown bound | {money(card['intrabar_drawdown_bound_usd'])} |", f"| Worst session | {money(risk['replay']['worst_session_net_usd'] or 0)} |", f"| Modeled account status | {risk['replay']['status']} |", "",
             "## Why", ""] + [f"- {reason}" for reason in evaluation["reasons"]]
    comparison = evaluation["comparison"]
    if comparison["status"] == "COMPARED":
        change = comparison["b_minus_a_paired_daily"]
        lines += ["", "## Against the other entry model", "", f"Compared with `{comparison['against']}`: {money(change['total_difference_usd'])} total difference, uncorrected p {change['sign_flip_p']}."]
    else:
        lines += ["", "## Against the other entry model", "", comparison["detail"] + "."]
    coverage = evaluation["bar_coverage"]
    lines += ["", "## Data and checks", "", f"- Bar coverage {coverage['result']}: {coverage['rows']} minutes across {coverage['sessions']} sessions, {coverage['first_session']} to {coverage['last_session']}.",
              f"- Evidence recheck {evaluation['evidence']['result']}. Job verification {evaluation['job_verification']}.", f"- Risk thresholds are frozen research values, not current Topstep rules.", "",
              "## Not established", ""] + [f"- {item}" for item in evaluation["not_established"]] + ["", "## Manual TradingView validation", "", f"{evaluation['manual_tradingview_validation']['status']}. Checklist: `{evaluation['manual_tradingview_validation']['checklist']}`.", "",
              "## Next question", "", evaluation["next_question"], ""]
    return "\n".join(lines)


def _record_conclusion(job_id: str, folder: Path, evaluation: dict) -> None:
    """Write the disposition and extend the seal. Safe to repeat after an interruption."""
    registration, outcome = tools._read(folder / "registration.json"), _outcome_for(job_id)
    tools._registry().append_event({"event_id": hashlib.sha256(json.dumps(["operator_disposition", outcome["event_id"]]).encode()).hexdigest(), "event_type": "experiment_disposition", "experiment_id": outcome["experiment_id"],
                                    "outcome_event_id": outcome["event_id"], "result_sha256": outcome["result_sha256"], "strategy_id": evaluation["strategy_id"], "spec_sha256": registration["spec_sha256"], "status": evaluation["status"],
                                    "next_question": evaluation["next_question"], "source": str((folder / "evaluation.json").relative_to(tools.ROOT)), "source_sha256": tools._sha(folder / "evaluation.json"), "recorded_at": evaluation["evaluated_at"], "broker_execution_enabled": False})
    sealed = tools._read(folder / "CHECKSUMS.json")
    sealed.update({"evaluation.json": tools._sha(folder / "evaluation.json"), "REPORT.md": tools._sha(folder / "REPORT.md")})
    (folder / "CHECKSUMS.json").write_text(json.dumps(sealed, indent=2) + "\n")


def arca_operator_evaluate(job_id: str) -> dict:
    from src.backtest import research_workbench as w
    import run_htf_modifications as mods
    folder = tools._job_path(job_id)
    status = tools.arca_get_job_status(job_id)
    if status["state"] != "completed":
        return {"job_id": job_id, "state": status["state"], "evaluated": False, "detail": status.get("detail") or "The job has not completed, so there is nothing to evaluate."}
    path = folder / "evaluation.json"
    if path.exists():
        expected = tools._read(folder / "CHECKSUMS.json").get("evaluation.json")
        _require(expected is None or expected == tools._sha(path), "EVIDENCE_INTEGRITY_FAILED", "evaluation.json changed after it was sealed")
        evaluation = tools._read(path)
        _record_conclusion(job_id, folder, evaluation)
        return {**evaluation, "report": str((folder / "REPORT.md").relative_to(tools.ROOT)), "evaluated": True, "reused_saved_evaluation": True}
    run_ref = f"mcp/{job_id}"
    evidence = tools.arca_verify_evidence(run_ref)
    _require(evidence["result"] == "PASSED", "EVIDENCE_INTEGRITY_FAILED", f"No conclusion recorded: {evidence['problems'][:5]}")
    run = tools._load_run(run_ref)
    card, registration = run["card"], tools._read(folder / "registration.json")
    review = card["review"]
    reasons = list(review["reasons"])
    if card["trades_3_tick"] == 0 and card["trades"] > 0:
        reasons.insert(0, "The engine's 3-tick run had 0 fills, so that stress test did not run. Any FAILED_ECONOMICS label from it is not a measured loss.")
    evaluation = {"job_id": job_id, "strategy_id": card["id"], "hypothesis": registration["hypothesis"], "window": registration["window"], "status": QUALIFIES if review["disposition"] == "INVESTIGATE_ONLY" else NOT_QUALIFIED,
                  "engine_disposition": review["disposition"], "reasons": reasons, "promotion_allowed": False, "simulated": True, "result": {k: card[k] for k in ("trades", "net_base_usd", "net_3_tick_usd", "trades_3_tick", "fees_usd", "profit_factor", "net_without_best_trade", "intrabar_drawdown_bound_usd", "closed_trade_drawdown_usd", "net_same_fills_by_extra_ticks_per_side", "monthly_net_usd", "exit_reasons", "signal_dispositions")},
                  "risk": tools.arca_get_risk_report(run_ref), "evidence": evidence, "job_verification": tools._read(folder / "verification.json")["verification"], "bar_coverage": tools._read(folder / "coverage.json"), "comparison": _baseline_comparison(run_ref, card["config"]),
                  "not_established": NOT_ESTABLISHED, "manual_tradingview_validation": {**MANUAL_VALIDATION, "symbol": f"CME_MINI:{card['config']['market']}1!"}, "next_question": mods.NEXT_QUESTION, "evaluated_at": _now(), "broker_execution_enabled": False}
    w.write(path, evaluation)
    (folder / "REPORT.md").write_text(_report_text(evaluation))
    _record_conclusion(job_id, folder, evaluation)
    return {**evaluation, "report": str((folder / "REPORT.md").relative_to(tools.ROOT)), "evaluated": True, "reused_saved_evaluation": False}
