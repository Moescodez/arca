"""Validated research operations behind Arca's MCP server.

Every function wraps an existing Arca service. Nothing here calculates fills, risk or
statistics of its own. Inputs are fixed enumerations or strictly patterned ids, never
paths, code, SQL or shell text. Only admitted development data can be opened, and no
tool places orders or reaches TradingView.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(ROOT / "scripts"))

MCP_FOLDER = ROOT / "reports/futures/claude_research/mcp_v1"
RESEARCH = ROOT / "reports/futures/claude_research"
RUNNABLE_MARKETS = ("MNQ", "MES", "M2K")
READABLE_MARKETS = ("MNQ", "MES", "M2K", "NQ", "ES")
FAMILIES = ("OR_RETEST", "TREND_PULLBACK", "STRUCTURE_RECLAIM")
TIMEFRAMES = (5, 15)
EXITS = ("2R", "3R")
ENTRIES = ("IOC", "RESTING")
STUDIES = ("mnq_htf_v2", "mes_htf_v2", "mes_htf_v1", "modifications_v1")
REPORTS = {"mnq_htf_v2": "reports/futures/claude_research/mnq_htf_v2/REPORT.md", "mes_htf_v2": "reports/futures/claude_research/mes_htf_v2/REPORT.md",
           "mes_htf_v1": "reports/futures/claude_research/mes_htf_v1/REPORT.md", "modifications_v1": "reports/futures/claude_research/modifications_v1/REPORT.md",
           "trade_first_library": "reports/futures/trade_first/REPORT.md", "arca_v1_release": "docs/ARCA_V1_RELEASE.md", "technical_audit": "docs/audit/README.md"}
from src.data_acquisition.protected import windows as _protected_windows  # noqa: E402
RESERVED_WINDOWS = _protected_windows("index")   # single source of truth: src/data_acquisition/protected.py
DEVELOPMENT_PARTITION_PREFIXES = ("development_only", "reused_development", "additional_development")
MAX_NEW_TRIALS_PER_DAY = 12
MAX_JOB_SECONDS = 600
DEFAULT_JOB_SECONDS = 300
MIN_WINDOW_SESSIONS = 20
MAX_PAGE = 200
MAX_REPORT_CHARS = 20000
OUTCOME_FIELDS = ("net_profit", "stress_net", "commission_usd", "trades", "disposition", "card_sha256", "result_id", "result_sha256")
RUN_REF = re.compile(r"^(?:(mnq_htf_v2|mes_htf_v2|mes_htf_v1|modifications_v1)/(TF-[A-Za-z0-9_-]{1,100})|mcp/([0-9a-f]{24}))$")
LIBRARY_ID = re.compile(r"^(MNQ|MES|M2K|NQ|ES)-[A-C][1-3]$")
STRATEGY_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:|-]{0,160}$")
EXPERIMENT_ID = re.compile(r"^[0-9a-f]{64}$")
JOB_KEY = re.compile(r"^[0-9a-f]{24}$")
ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FAMILY_RULES = {
    "OR_RETEST": "Opening range is 09:30 to 09:45 ET. A completed bar closes at least one tick beyond it and arms that side for 45 minutes. A later bar touches the level, closes a tick back beyond it and closes in that direction. Stop is one tick beyond the retest bar or valid 15-minute structure.",
    "TREND_PULLBACK": "The previous bar closed beyond its EMA20. The current bar touches the EMA20, then closes a tick beyond it, in the trend direction. Stop is one tick beyond the extreme of the current and two preceding bars, or valid 15-minute structure.",
    "STRUCTURE_RECLAIM": "The current bar sweeps at least a tick past confirmed 15-minute structure, closes a tick back through it, and closes in that direction. Stop is one tick beyond the bar's extreme.",
}
COMMON_RULES = ("Signals close from 09:50 through 11:30 ET, with a matching last-completed 1-hour trend and 15-minute structure. One position, at most two entries a session, flat by 15:45 ET. "
                "Risk is the least of $250, 0.5% of equity and the remaining daily and account buffers. Fees are $1.22 round turn.")


class ArcaToolError(Exception):
    """A refusal or failure reported to the client with a stable code."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


def _require(condition: bool, code: str, message: str) -> None:
    if not condition:
        raise ArcaToolError(code, message)


def _choice(value: Any, allowed: tuple, name: str) -> Any:
    _require(value in allowed, "INVALID_INPUT", f"{name} must be one of {list(allowed)}")
    return value


def _page(offset: int, limit: int) -> tuple[int, int]:
    _require(isinstance(offset, int) and offset >= 0, "INVALID_INPUT", "offset must be zero or more")
    _require(isinstance(limit, int) and 1 <= limit <= MAX_PAGE, "INVALID_INPUT", f"limit must be from 1 to {MAX_PAGE}")
    return offset, limit


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read(path: Path) -> Any:
    return json.loads(path.read_text())


def _registry():
    from src.research import experiment_registry
    return experiment_registry


def _load_binding(market: str) -> dict:
    import diagnose_htf_study as diagnose
    try:
        return diagnose.load_market_binding(market)
    except ValueError as exc:
        raise ArcaToolError("DATA_NOT_ADMITTED", str(exc)) from exc


def _trim_outcome(row: dict) -> dict | None:
    outcome = row.get("outcome")
    return {k: outcome[k] for k in OUTCOME_FIELDS if k in outcome} if isinstance(outcome, dict) else None


def _development_partition(partition: str | None) -> bool:
    return bool(partition) and partition.startswith(DEVELOPMENT_PARTITION_PREFIXES)


def _event_view(row: dict, partition_of: dict[str, str]) -> dict:
    partition = row.get("dataset_partition") or partition_of.get(row.get("experiment_id", ""))
    view = {k: row[k] for k in ("event_type", "strategy_id", "experiment_id", "recorded_at", "status", "historical_status", "instrument", "timeframe",
                                "next_question", "source") if k in row}
    view["dataset_partition"] = partition
    if _development_partition(partition):
        view["outcome"] = _trim_outcome(row)
    elif row.get("outcome") is not None:
        view["outcome_withheld"] = "This server is development-only, and this partition is not."
    return view


def _partitions(rows: list[dict]) -> dict[str, str]:
    return {r["experiment_id"]: r.get("dataset_partition", "") for r in rows if r["event_type"] == "experiment_registration"}


def arca_status() -> dict:
    rows = _registry().read_registry()
    studies = {}
    for study in STUDIES:
        path = RESEARCH / study / "verification.json"
        studies[study] = _read(path)["verification"] if path.exists() else "MISSING"
    today = datetime.now(timezone.utc).date().isoformat()
    used = _trials_on(rows, today)
    return {"permissions": "development_only", "broker_execution_enabled": False, "tradingview_integration": "none", "registry_events": len(rows),
            "registry_chain": "VERIFIED", "registrations": sum(r["event_type"] == "experiment_registration" for r in rows),
            "study_verification": studies, "active_job": _active_job(), "new_trials_today": used, "new_trial_limit_per_day": MAX_NEW_TRIALS_PER_DAY,
            "independent_validation": "None. No strategy is validated, and nothing here can promote one."}


def arca_list_markets() -> dict:
    import run_htf_modifications as mods
    rows = []
    for market in READABLE_MARKETS:
        spec = mods.PRODUCTS.get(market)
        rows.append({"market": market, "backtest_enabled": market in RUNNABLE_MARKETS, **({"tick": spec["tick"], "point_value": spec["point"], "round_turn_fee_usd": spec["fee"], "max_contracts": spec["max_qty"]} if spec else {}),
                     "note": None if market in RUNNABLE_MARKETS else "Readable only. The $250 risk limit leaves mini contracts mostly unfillable."})
    return {"markets": rows, "families": list(FAMILIES), "timeframes_minutes": list(TIMEFRAMES), "exits": list(EXITS), "entries": {"IOC": "Next-minute fill or cancel at the signal limit", "RESTING": "Limit rests for one entry bar, per the specification"}, "higher_timeframe": "Last completed 1-hour trend, plus 15-minute structure"}


def arca_list_admitted_datasets() -> dict:
    rows = []
    for market in READABLE_MARKETS:
        info = _load_binding(market)
        rows.append({"id": f"{market}-development-20250317-20260102", "market": market, "status": info.get("status") or "BOUND_TO_TRADE_FIRST_STUDY", "first_session": info["admitted_sessions"][0], "last_session": info["admitted_sessions"][-1],
                     "first_evaluation_session": info["evaluation_sessions"][0], "evaluation_sessions": len(info["evaluation_sessions"]), "warmup_sessions": len(info["warmup_sessions"]),
                     "roll_sessions_excluded": info.get("roll_sessions", []), "sha256": info["sha256"], "hash_verified": True, "reuse": info.get("reuse")})
    return {"datasets": rows, "use": "Development only. These dates have already been studied, so results here are not independent evidence.",
            "reserved_never_served": [{"from": a, "to": b, "reason": c} for a, b, c in RESERVED_WINDOWS]}


def arca_list_strategies(market: str | None = None, offset: int = 0, limit: int = 50) -> dict:
    offset, limit = _page(offset, limit)
    if market is not None:
        _choice(market, READABLE_MARKETS, "market")
    rows = _registry().read_registry()
    grouped: dict[str, dict] = {}
    for row in rows:
        strategy = row.get("strategy_id")
        if not strategy:
            continue
        entry = grouped.setdefault(strategy, {"strategy_id": strategy, "instrument": None, "registrations": 0, "outcomes": 0, "latest_status": None})
        if row["event_type"] == "experiment_registration":
            entry["registrations"] += 1
            entry["instrument"] = row.get("instrument")
        elif row["event_type"] == "experiment_outcome":
            entry["outcomes"] += 1
        entry["latest_status"] = row.get("status") or row.get("historical_status") or entry["latest_status"]
    selected = [e for e in grouped.values() if market is None or e["instrument"] == market or (e["instrument"] or "").endswith(f":{market}1!")]
    return {"total": len(selected), "offset": offset, "strategies": selected[offset:offset + limit]}


def arca_get_strategy(strategy_id: str) -> dict:
    _require(isinstance(strategy_id, str) and bool(STRATEGY_ID.match(strategy_id)), "INVALID_INPUT", "strategy_id has an invalid format")
    if LIBRARY_ID.match(strategy_id):
        from src.app import strategy_evidence as evidence
        try:
            summary = evidence._lookup(strategy_id)
        except KeyError as exc:
            raise ArcaToolError("NOT_FOUND", f"No library strategy {strategy_id}") from exc
        return {"strategy_id": strategy_id, "source": "trade_first_library", "summary": summary, "scope": evidence.SCOPE}
    rows = _registry().read_registry()
    partition_of = _partitions(rows)
    events = [_event_view(r, partition_of) for r in rows if r.get("strategy_id") == strategy_id]
    _require(bool(events), "NOT_FOUND", f"No registered strategy {strategy_id}")
    registration = next((r for r in rows if r.get("strategy_id") == strategy_id and r["event_type"] == "experiment_registration"), {})
    config = registration.get("parameters", {}).get("config") or {}
    return {"strategy_id": strategy_id, "hypothesis": registration.get("hypothesis"), "spec_sha256": registration.get("spec_sha256"), "config": config,
            "rules": {"family": FAMILY_RULES.get(config.get("family")), "common": COMMON_RULES} if config.get("family") else None, "events": events[:MAX_PAGE]}


def arca_get_experiment(experiment_id: str) -> dict:
    _require(isinstance(experiment_id, str) and bool(EXPERIMENT_ID.match(experiment_id)), "INVALID_INPUT", "experiment_id must be 64 hexadecimal characters")
    rows = _registry().read_registry()
    partition_of = _partitions(rows)
    events = [r for r in rows if r.get("experiment_id") == experiment_id]
    _require(bool(events), "NOT_FOUND", "No such experiment")
    return {"experiment_id": experiment_id, "events": [_event_view(r, partition_of) for r in events]}


def arca_get_research_history(market: str | None = None, event_type: str | None = None, strategy_prefix: str | None = None, offset: int = 0, limit: int = 50) -> dict:
    offset, limit = _page(offset, limit)
    if market is not None:
        _choice(market, READABLE_MARKETS, "market")
    if event_type is not None:
        _choice(event_type, ("experiment_registration", "experiment_outcome", "experiment_disposition", "experiment_gate_status", "experiment_outcome_correction"), "event_type")
    if strategy_prefix is not None:
        _require(isinstance(strategy_prefix, str) and bool(STRATEGY_ID.match(strategy_prefix)), "INVALID_INPUT", "strategy_prefix has an invalid format")
    rows = _registry().read_registry()
    partition_of = _partitions(rows)
    market_of = {r["experiment_id"]: r.get("instrument") for r in rows if r["event_type"] == "experiment_registration"}
    picked = [r for r in reversed(rows) if (event_type is None or r["event_type"] == event_type) and (strategy_prefix is None or str(r.get("strategy_id", "")).startswith(strategy_prefix))
              and (market is None or market_of.get(r.get("experiment_id")) == market)]
    return {"total": len(picked), "offset": offset, "newest_first": True, "events": [_event_view(r, partition_of) for r in picked[offset:offset + limit]]}


def _parse_run_ref(run_ref: str) -> tuple[Path, str, dict | None]:
    _require(isinstance(run_ref, str), "INVALID_INPUT", "run_ref must be text")
    match = RUN_REF.match(run_ref)
    _require(bool(match), "INVALID_RUN_REF", "run_ref must be '<study>/<preset id>' for a listed study, or 'mcp/<job id>'. Paths are not accepted.")
    study, preset, key = match.groups()
    if key:
        folder = MCP_FOLDER / key
        _require((folder / "job.json").exists(), "NOT_FOUND", "No such MCP job")
        return folder, key, None
    folder = RESEARCH / study / "runs" / preset
    _require(folder.resolve().is_relative_to((RESEARCH / study).resolve()) and folder.is_dir(), "NOT_FOUND", f"No run {preset} in {study}")
    return folder, preset, {"study": study}


def _verified_files(root: Path, manifest: dict, folder: Path, names: tuple[str, ...]) -> None:
    for name in names:
        relative = str((folder / name).relative_to(root))
        expected = manifest.get(relative)
        if expected is None or _sha(folder / name) != expected:
            raise ArcaToolError("EVIDENCE_INTEGRITY_FAILED", f"{relative} failed its checksum")


def _load_run(run_ref: str) -> dict:
    """Open one saved run. Refuses anything unverified or altered."""
    folder, name, study = _parse_run_ref(run_ref)
    root = folder if study is None else RESEARCH / study["study"]
    _require((root / "verification.json").exists() and (root / "CHECKSUMS.json").exists(), "NOT_VERIFIED", "This run has no sealed verification yet")
    if _read(root / "verification.json")["verification"] != "PASSED":
        raise ArcaToolError("NOT_VERIFIED", "This run did not pass verification")
    stress_name = "stress_3_tick.json"
    _verified_files(root, _read(root / "CHECKSUMS.json"), folder, ("base.json", stress_name, "card.json"))
    card = _read(folder / "card.json")
    market = card["config"].get("market") or re.match(r"TF-[A-Z]+-HTF-([A-Z0-9]+)-", name).group(1)
    return {"run_ref": run_ref, "market": market, "base": _read(folder / "base.json"), "stress": _read(folder / stress_name), "card": card, "folder": folder, "root": root}


def arca_get_trade_ledger(run_ref: str, offset: int = 0, limit: int = 50) -> dict:
    offset, limit = _page(offset, limit)
    _require(isinstance(run_ref, str), "INVALID_INPUT", "run_ref must be text")
    library = re.match(r"^library/(.+)$", run_ref)
    if library:
        identifier = library.group(1)
        _require(bool(LIBRARY_ID.match(identifier)), "INVALID_RUN_REF", "Library references look like library/MNQ-C1")
        from src.app import strategy_evidence as evidence
        try:
            tier = evidence._tier(evidence._lookup(identifier), "base")
        except KeyError as exc:
            raise ArcaToolError("NOT_FOUND", f"No library strategy {identifier}") from exc
        except evidence.EvidenceIntegrityError as exc:
            raise ArcaToolError("EVIDENCE_INTEGRITY_FAILED", str(exc)) from exc
        trades = tier["trades"]
    else:
        trades = _load_run(run_ref)["base"]["trades"]
    return {"run_ref": run_ref, "total": len(trades), "offset": offset, "simulated": True, "trades": trades[offset:offset + limit]}


def arca_get_risk_report(run_ref: str) -> dict:
    from src.backtest.funded_account_compliance import replay_account_risk
    run = _load_run(run_ref)
    report = {}
    for name in ("base", "stress"):
        scenario = run[name]
        report[name] = {"replay": replay_account_risk(scenario["equity_ranges"], scenario["sessions"], scenario["metrics"]), "engine_loss_limit_status": scenario["metrics"]["topstep_mll_status"],
                        "trades": len(scenario["trades"]), "net_usd": round(scenario["metrics"]["net_profit"], 2), "closed_trade_drawdown_usd": round(scenario["metrics"]["closed_trade_max_drawdown"], 2),
                        "intrabar_drawdown_bound_usd": round(scenario["metrics"]["intrabar_max_drawdown_upper_bound"], 2), "worst_losing_streak": scenario["metrics"]["worst_losing_streak"]}
    return {"run_ref": run_ref, "market": run["market"], **report, "limits": "Frozen research thresholds replayed on minute bars. Not current Topstep rules, and not actual account survival."}


def arca_run_cost_sensitivity(run_ref: str) -> dict:
    import run_htf_modifications as mods
    run = _load_run(run_ref)
    return {"run_ref": run_ref, "new_trial": False, "trades": len(run["base"]["trades"]), "net_usd_same_fills_by_extra_ticks_per_side": mods.net_at_extra_ticks(run["base"]["trades"], run["market"]),
            "engine_3_tick": {"net_usd": round(run["stress"]["metrics"]["net_profit"], 2), "fills": len(run["stress"]["trades"])},
            "notes": ["Repriced from saved fills. No backtest ran.", "Extra ticks are charged on every exit, which overstates the cost of target exits.", "For IOC entries, the engine's 3-tick run cancels fills it cannot price, so zero fills means untested."]}


def arca_compare_results(run_ref_a: str, run_ref_b: str) -> dict:
    import run_htf_modifications as mods
    a, b = _load_run(run_ref_a), _load_run(run_ref_b)
    _require(a["market"] == b["market"], "NOT_COMPARABLE", "Runs must be on the same market")
    _require({s["session"] for s in a["base"]["sessions"]} == {s["session"] for s in b["base"]["sessions"]}, "NOT_COMPARABLE", "Runs must cover the same sessions")
    summary = lambda run: {"run_ref": run["run_ref"], "trades": len(run["base"]["trades"]), "net_usd": round(run["base"]["metrics"]["net_profit"], 2), "net_3_tick_usd": round(run["stress"]["metrics"]["net_profit"], 2),
                           "fills_3_tick": len(run["stress"]["trades"]), "intrabar_drawdown_bound_usd": round(run["base"]["metrics"]["intrabar_max_drawdown_upper_bound"], 2)}
    return {"a": summary(a), "b": summary(b), "b_minus_a_paired_daily": mods.paired(a["base"]["sessions"], b["base"]["sessions"]), "attribution_b_against_a": mods.attribute(a["base"]["trades"], b["base"]["trades"]),
            "new_trial": False, "note": "The sign-flip p-value is for this one comparison, uncorrected for the other trials in the registry."}


def arca_verify_evidence(run_ref: str) -> dict:
    """Recheck a saved run offline: manifest, arithmetic, risk replay, registry link."""
    import run_htf_modifications as mods
    from src.backtest.funded_account_compliance import replay_account_risk
    run = _load_run(run_ref)
    problems = []
    spec = mods.PRODUCTS[run["market"]]
    for name in ("base", "stress"):
        for t in run[name]["trades"]:
            gross = t["direction"] * (t["exit"] - t["entry"]) * spec["point"] * t["quantity"]
            if abs(gross - t["gross_pnl"]) > .005 or abs(gross - spec["fee"] * t["quantity"] - t["net_pnl"]) > .005:
                problems.append(f"{name} {t['entry_time']}: P&L does not follow from fill prices")
            if t["initial_risk_usd"] > 250 + 1e-7:
                problems.append(f"{name} {t['entry_time']}: opening risk above $250")
    if abs(sum(t["net_pnl"] for t in run["base"]["trades"]) - run["card"].get("net_base_usd", 0)) > .005:
        problems.append("Card net differs from the trades")
    if replay_account_risk(run["base"]["equity_ranges"], run["base"]["sessions"], run["base"]["metrics"]) != run["card"]["account_risk"]["base"]:
        problems.append("Account risk differs on replay")
    rows = _registry().read_registry()
    strategy = run["card"]["id"]
    registered = [r for r in rows if r.get("strategy_id") == strategy and r["event_type"] == "experiment_registration"]
    outcomes = [r for r in rows if r.get("strategy_id") == strategy and r["event_type"] == "experiment_outcome"]
    card_sha = _sha(run["folder"] / "card.json")
    if len(registered) != 1 or len(outcomes) != 1:
        problems.append("Expected one registry registration and one outcome")
    elif registered[0]["recorded_at"] >= outcomes[0]["recorded_at"]:
        problems.append("Outcome was recorded before its registration")
    elif outcomes[0]["outcome"].get("card_sha256") != card_sha:
        problems.append("Registry outcome does not match the saved card")
    return {"run_ref": run_ref, "result": "PASSED" if not problems else "FAILED", "problems": problems[:50], "checks": ["sealed checksums", "study verification file", "registry checksum chain", "fill arithmetic", "$250 opening risk", "card totals", "account risk replay", "registration before outcome"],
            "not_rechecked_here": "Fills against price bars and signal replay run in the study verifier when the job finishes.", "stored_verification": _read(run["root"] / "verification.json")["verification"]}


def arca_get_research_report(report: str, offset: int = 0) -> dict:
    _choice(report, tuple(REPORTS), "report")
    _require(isinstance(offset, int) and offset >= 0, "INVALID_INPUT", "offset must be zero or more")
    path = ROOT / REPORTS[report]
    _require(path.exists(), "NOT_FOUND", "That report is not on this machine")
    text = path.read_text()
    return {"report": report, "sha256": _sha(path), "total_chars": len(text), "offset": offset, "next_offset": offset + MAX_REPORT_CHARS if offset + MAX_REPORT_CHARS < len(text) else None, "text": text[offset:offset + MAX_REPORT_CHARS]}


def _validated_window(market: str, date_from: str | None, date_to: str | None) -> tuple[str, str, int]:
    info = _load_binding(market)
    sessions = info["evaluation_sessions"]
    first, last = sessions[0], sessions[-1]
    start, end = date_from or first, date_to or last
    for name, value in (("date_from", start), ("date_to", end)):
        _require(isinstance(value, str) and bool(ISO_DATE.match(value)), "INVALID_DATE", f"{name} must be YYYY-MM-DD")
        try:
            date.fromisoformat(value)
        except ValueError as exc:
            raise ArcaToolError("INVALID_DATE", f"{name} is not a real date") from exc
    _require(start <= end, "INVALID_DATE", "date_from must not be after date_to")
    for low, high, reason in RESERVED_WINDOWS:
        _require(end < low or start > high, "RESERVED_DATA", f"{start} to {end} overlaps the {reason}. Nothing was opened.")
    _require(start >= first and end <= last, "OUTSIDE_ADMITTED_WINDOW", f"{market} development data covers {first} to {last}")
    count = sum(start <= s <= end for s in sessions)
    _require(count >= MIN_WINDOW_SESSIONS, "WINDOW_TOO_SHORT", f"The window has {count} evaluation sessions, and at least {MIN_WINDOW_SESSIONS} are required")
    return start, end, count


def _prior_equivalent(rows: list[dict], market: str, family: str, tf: int, exit_rule: str, entry: str) -> str | None:
    """Same market, rules, exit and entry already studied with corrected signals."""
    for row in rows:
        if row["event_type"] != "experiment_registration" or row.get("instrument") != market:
            continue
        config = row.get("parameters", {}).get("config") or {}
        if (config.get("family"), config.get("tf"), config.get("exit")) != (family, tf, exit_rule):
            continue
        modification = config.get("modification")
        strategy = row["strategy_id"]
        prior = config.get("entry") or ("RESTING" if modification == "M1_RESTING_LIMIT" else "IOC" if modification == "BASELINE" or (modification is None and strategy.endswith("-v2")) else None)
        if prior == entry:
            return strategy
    return None


def _trials_on(rows: list[dict], day: str) -> int:
    return sum(r["event_type"] == "experiment_registration" and str(r.get("source", "")).startswith("reports/futures/claude_research/mcp_v1") and r["recorded_at"].startswith(day) for r in rows)


def arca_register_experiment(market: str, family: str, timeframe_minutes: int, exit_rule: str, entry: str, hypothesis: str, approved: bool, date_from: str | None = None, date_to: str | None = None) -> dict:
    import run_htf_market_study as study
    import run_htf_modifications as mods
    from src.backtest import research_execution as execution
    from src.backtest import research_signals
    from src.backtest import research_workbench as w
    _require(approved is True, "APPROVAL_REQUIRED", "Set approved=true only after the owner has approved this trial")
    _choice(market, RUNNABLE_MARKETS, "market")
    _choice(family, FAMILIES, "family")
    _choice(timeframe_minutes, TIMEFRAMES, "timeframe_minutes")
    _choice(exit_rule, EXITS, "exit_rule")
    _choice(entry, ENTRIES, "entry")
    _require(isinstance(hypothesis, str) and 10 <= len(hypothesis) <= 500, "INVALID_INPUT", "hypothesis must be 10 to 500 characters")
    start, end, sessions = _validated_window(market, date_from, date_to)
    rows = _registry().read_registry()
    prior = _prior_equivalent(rows, market, family, timeframe_minutes, exit_rule, entry)
    _require(prior is None, "DUPLICATE_EXPERIMENT", f"This configuration was already studied as {prior}. Read that result instead of repeating it.")
    today = datetime.now(timezone.utc).date().isoformat()
    _require(_trials_on(rows, today) < MAX_NEW_TRIALS_PER_DAY, "TRIAL_LIMIT_REACHED", f"Only {MAX_NEW_TRIALS_PER_DAY} new trials a day can be registered through this server")
    info = _load_binding(market)
    config = {"id": f"TF-MCP-HTF-{market}-{family}-{timeframe_minutes}-{exit_rule}-{entry}-v1", "market": market, "family": family, "tf": timeframe_minutes, "exit": exit_rule, "entry": entry,
              "reward_risk": int(exit_rule[0]), "htf": True, "modification": "M1_RESTING_LIMIT" if entry == "RESTING" else "BASELINE", "date_from": start, "date_to": end}
    sources = {str(Path(p).relative_to(ROOT)): _sha(Path(p)) for p in (research_signals.__file__, w.__file__, execution.__file__, mods.__file__, Path(__file__).with_name("job.py"), Path(__file__).with_name("research_operator.py"))}
    spec = _sha(w.STUDY / "STRATEGY_SPECIFICATIONS.md")
    plan = study.digest({"config": config, "data": info["sha256"], "spec": spec, "sources": sources})
    key = plan[:24]
    folder = MCP_FOLDER / key
    _require(not folder.exists(), "DUPLICATE_EXPERIMENT", "This plan is already registered")
    registered_at = datetime.now(timezone.utc).isoformat()
    w.write(folder / "registration.json", {"key": key, "plan_sha256": plan, "config": config, "hypothesis": hypothesis, "data_sha256": info["sha256"], "snapshot": info["snapshot"], "spec_sha256": spec, "sources": sources,
                                           "window": {"from": start, "to": end, "evaluation_sessions": sessions}, "registered_at": registered_at, "partition": "reused_development_20250317_20260102", "broker_execution_enabled": False})
    (folder / "registration.sha256").write_text(_sha(folder / "registration.json") + "\n")
    _registry().register_experiment(hypothesis=hypothesis, strategy_id=config["id"], spec_sha256=spec, parameters={"plan_sha256": plan, "config": config}, instrument=market,
                                    timeframe=f"{timeframe_minutes}m entry, 15m structure, 1h trend", partition="reused_development_20250317_20260102", status="REGISTERED_EXPLORATORY_MCP",
                                    timestamp=registered_at, source=str(folder.relative_to(ROOT)))
    return {"job_id": key, "strategy_id": config["id"], "plan_sha256": plan, "window": {"from": start, "to": end, "evaluation_sessions": sessions}, "state": "registered", "counted_trial": True, "next": "Call arca_run_development_backtest with this job_id."}


def _job_path(job_id: str) -> Path:
    _require(isinstance(job_id, str) and bool(JOB_KEY.match(job_id)), "INVALID_INPUT", "job_id must be 24 hexadecimal characters")
    folder = MCP_FOLDER / job_id
    _require((folder / "registration.json").exists(), "NOT_FOUND", "No such registered job")
    return folder


def _alive(pid: Any) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _active_job() -> str | None:
    if not MCP_FOLDER.exists():
        return None
    for path in MCP_FOLDER.glob("*/job.json"):
        job = _read(path)
        if job["state"] in ("starting", "running", "verifying") and _alive(job.get("pid")):
            return path.parent.name
    return None


def _controller_busy() -> bool:
    queue = ROOT / "reports/futures/controller/queue.sqlite"
    if not queue.exists():
        return False
    connection = sqlite3.connect(f"file:{queue}?mode=ro", uri=True, timeout=5)
    try:
        return connection.execute("SELECT count(*) FROM jobs WHERE state='running'").fetchone()[0] > 0
    finally:
        connection.close()


def arca_run_development_backtest(job_id: str, approved: bool, max_seconds: int = DEFAULT_JOB_SECONDS) -> dict:
    from src.backtest import research_workbench as w
    folder = _job_path(job_id)
    _require(approved is True, "APPROVAL_REQUIRED", "Set approved=true only after the owner has approved this run")
    _require(isinstance(max_seconds, int) and 30 <= max_seconds <= MAX_JOB_SECONDS, "INVALID_INPUT", f"max_seconds must be from 30 to {MAX_JOB_SECONDS}")
    if _sha(folder / "registration.json") != (folder / "registration.sha256").read_text().strip():
        raise ArcaToolError("EVIDENCE_INTEGRITY_FAILED", "The registration changed after it was written")
    active = _active_job()
    _require(active is None, "ENGINE_BUSY", f"Job {active} is running. One job runs at a time on this 8 GB Mac.")
    _require(not _controller_busy(), "ENGINE_BUSY", "An Arca controller job is running")
    path = folder / "job.json"
    if path.exists():
        state = _read(path)["state"]
        _require(state in ("failed", "cancelled", "timed_out", "abandoned"), "ALREADY_RUN", f"This job is already {state}. A completed plan cannot be repeated.")
        _require(not (folder / "card.json").exists(), "ALREADY_RUN", "This job already produced a result")
    w.write(path, {"job_id": job_id, "state": "starting", "pid": None, "max_seconds": max_seconds, "started_at": datetime.now(timezone.utc).isoformat()})
    env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG", "TMPDIR") if k in os.environ}
    env.update({"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "VECLIB_MAXIMUM_THREADS": "1", "PYTHONPATH": str(ROOT)})
    with (folder / "worker.log").open("a") as log:
        process = subprocess.Popen([sys.executable, "-m", "src.arca_mcp.job", job_id, str(max_seconds)], cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    job = _read(path)
    job["pid"] = process.pid
    w.write(path, job)
    return {"job_id": job_id, "state": "starting", "max_seconds": max_seconds, "next": "Poll arca_get_job_status."}


def arca_get_job_status(job_id: str) -> dict:
    folder = _job_path(job_id)
    path = folder / "job.json"
    if not path.exists():
        return {"job_id": job_id, "state": "registered"}
    job = _read(path)
    if job["state"] in ("starting", "running", "verifying") and job.get("pid") and not _alive(job["pid"]):
        job["state"] = "abandoned"
        job["detail"] = "The worker ended without a final state. It can be started again, because no result exists."
    view = {k: job.get(k) for k in ("job_id", "state", "stage", "started_at", "finished_at", "max_seconds", "peak_memory_mb", "detail")}
    if job["state"] == "completed":
        card = _read(folder / "card.json")
        view["result"] = {"run_ref": f"mcp/{job_id}", "trades": card["trades"], "net_usd": round(card["net_base_usd"], 2), "net_3_tick_usd": round(card["net_3_tick_usd"], 2), "fills_3_tick": card["trades_3_tick"],
                          "disposition": card["disposition"], "promotion_allowed": False, "verification": _read(folder / "verification.json")["verification"], "simulated": True}
    return view


def arca_cancel_research_job(job_id: str) -> dict:
    from src.backtest import research_workbench as w
    folder = _job_path(job_id)
    path = folder / "job.json"
    _require(path.exists(), "NOT_RUNNING", "This job has not started")
    job = _read(path)
    _require(job["state"] in ("starting", "running", "verifying") and _alive(job.get("pid")), "NOT_RUNNING", f"This job is {job['state']}")
    pid = job["pid"]
    _require(os.getpgid(pid) == pid, "NOT_RUNNING", "The process is not this job's worker")
    os.killpg(pid, signal.SIGTERM)
    w.write(folder / "cancel_requested.json", {"at": datetime.now(timezone.utc).isoformat()})
    return {"job_id": job_id, "state": "cancelling", "note": "The registered trial stays counted in the registry."}
