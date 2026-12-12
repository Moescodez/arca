"""Append-only prospective ES/NQ evidence collector.

No historical partition is read for signal warm-up.  The first 20 admitted
prospective sessions after 2026-10-23 are intentionally warm-up only.
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import tempfile
from datetime import date, datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from dotenv import load_dotenv

from src.backtest.exploratory_futures.engine import _bars5, _execute, _signal, _summary
from src.backtest.exploratory_futures.specs import build_exploratory_specs
from src.backtest.futures_acquisition import MassiveClient, ROOT, contract_windows
from src.backtest.futures_data_audit import MASSIVE_BASE_URL, validate_futures_bars
from src.utils.log_sanitize import mask_secrets

START = date(2026, 10, 24)
STRATEGY_ID = "explore-opening-range-continuation-v1"
BASE = ROOT / "data/futures/prospective"
RAW = BASE / "raw"
LEDGER = BASE / "evidence.jsonl"
STATE = BASE / "state.json"
REPORT = ROOT / "reports/futures/prospective/daily_status.json"
MAX_CATCHUP_SESSIONS = 10
ADMISSION_POLICY_VERSION = "prospective_contract_admission_v2"
EXPECTED_RTH_MINUTES = 390
# Catch-up scheduling (owner approved 2026-11-18, A+B; docs/research/c1_forward/COLLECTOR_CATCHUP_FIX_SCOPE.md). Admission is
# unchanged. A: weekdays inside the bound calendar that are not scheduled sessions (exchange closures) are not re-fetched.
# B: an early close is not re-fetched once a missing-RTH-minutes rejection was recorded after the provider completed it.
# The calendar is the one MNQ-C1's forward protocol pins, read-only and sha-verified; any problem keeps the old behaviour.
CATCHUP_POLICY_VERSION = "catchup_calendar_v1"
FORWARD_GROUP_DIR = ROOT / "reports/paper/forward/TF-PAPER-MNQ-C1-v2"
SETTLED_AFTER = timedelta(days=1, hours=12)   # session date + 1 day 12:00 UTC: well after the provider's ~8 h completion delay


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical(value)).hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    """Replace one file atomically after syncing its complete new contents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent,
        prefix=f".{path.name}.", suffix=".tmp", delete=False,
    )
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temporary.exists():
            temporary.unlink()


def _atomic_write_json(path: Path, value: Any) -> None:
    _atomic_write_text(path, json.dumps(value, indent=2, sort_keys=True, default=str) + "\n")


def _ledger_rows_unlocked() -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    previous = "0" * 64
    if not LEDGER.exists():
        return rows
    for line_number, line in enumerate(LEDGER.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"prospective evidence has an incomplete/corrupt row at line {line_number}"
            ) from exc
        if row["previous_checksum"] != previous:
            raise RuntimeError("prospective evidence checksum chain is broken")
        body = {key: value for key, value in row.items() if key != "event_checksum"}
        if _hash(body) != row["event_checksum"]:
            raise RuntimeError("prospective evidence event checksum mismatch")
        rows.append(row)
        previous = row["event_checksum"]
    return rows


def _existing() -> tuple[set[str], str]:
    ids: set[str] = set()
    lock_path = LEDGER.with_name(f"{LEDGER.name}.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        rows = _ledger_rows_unlocked()
        fcntl.flock(lock, fcntl.LOCK_UN)
    previous = "0" * 64
    for row in rows:
        ids.add(row["observation_id"])
        previous = row["event_checksum"]
    return ids, previous


def append_event(event: dict[str, Any]) -> bool:
    """Append exactly once with a lock and crash-safe atomic replacement."""
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    lock_path = LEDGER.with_name(f"{LEDGER.name}.lock")
    with lock_path.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = _ledger_rows_unlocked()
        identifier = str(event["observation_id"])
        if any(str(row["observation_id"]) == identifier for row in rows):
            fcntl.flock(lock, fcntl.LOCK_UN)
            return False
        previous = rows[-1]["event_checksum"] if rows else "0" * 64
        row = {**event, "previous_checksum": previous}
        row["event_checksum"] = _hash(row)
        current = LEDGER.read_text(encoding="utf-8") if LEDGER.exists() else ""
        line = json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n"
        _atomic_write_text(LEDGER, current + line)
        fcntl.flock(lock, fcntl.LOCK_UN)
    return True


def _last_complete_session(today: date) -> date:
    candidate = today - timedelta(days=1)
    while candidate.weekday() >= 5:
        candidate -= timedelta(days=1)
    return candidate


def _latest_complete_session(now_et: datetime) -> date:
    """Use today's session only after a conservative post-close buffer."""
    if now_et.weekday() < 5 and now_et.time() >= clock_time(16, 15):
        return now_et.date()
    return _last_complete_session(now_et.date())


def _fetch(client: MassiveClient, ticker: str, session: date) -> tuple[pd.DataFrame, dict[str, Any]]:
    request_path = f"/futures/v1/aggs/{ticker}"
    request_params = {
        "resolution": "1min", "window_start.gte": session.isoformat(),
        "window_start.lt": (session + timedelta(days=1)).isoformat(), "limit": 50000,
        "sort": "window_start.asc",
    }
    payload = client.get(f"{MASSIVE_BASE_URL}{request_path}", params=request_params)
    payload_rows = payload.get("results") or []
    timestamps = pd.to_datetime(
        [row["window_start"] for row in payload_rows if row.get("window_start") is not None],
        unit="ns", utc=True,
    )
    receipt = {"provider": "Massive", "ticker": ticker, "session": session.isoformat(),
               "request_id": payload.get("request_id"), "retrieved_at": datetime.now(timezone.utc).isoformat(),
               "request_path": request_path, "request_params": request_params,
               "response_status": payload.get("status"), "raw_result_count": len(payload_rows),
               "first_window_start_utc": None if len(timestamps) == 0 else timestamps.min().isoformat(),
               "last_window_start_utc": None if len(timestamps) == 0 else timestamps.max().isoformat(),
               "next_url_present": bool(payload.get("next_url")), "response_sha256": _hash(payload)}
    target = RAW / session.isoformat() / f"{ticker}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists() and _hash(json.loads(target.read_text(encoding="utf-8"))) != receipt["response_sha256"]:
        target = target.with_name(f"{ticker}.{receipt['response_sha256'][:16]}.json")
    if not target.exists():
        _atomic_write_text(target, json.dumps(payload, sort_keys=True, separators=(",", ":")) + "\n")
    try:
        receipt["raw_path"] = str(target.relative_to(ROOT))
    except ValueError:
        receipt["raw_path"] = str(target)
    rows = pd.DataFrame(payload.get("results") or [])
    return rows, receipt


def _normalize(
    rows: pd.DataFrame,
    ticker: str,
    session: date,
    *,
    require_complete_rth: bool = True,
) -> tuple[pd.DataFrame | None, list[str]]:
    """Normalize one candidate; only the selected execution contract must be complete.

    Massive omits one-minute bars for intervals with no trades. Sparse deferred
    contracts therefore remain usable for causal volume comparison, but they are
    never eligible for strategy execution unless all 390 RTH bars are present.
    """
    issues: list[str] = []
    if rows.empty:
        return None, ["provider_empty"]
    validation = validate_futures_bars(rows, ticker)
    if not validation["admitted"]:
        return None, [f"provider_validation:{value}" for value in validation["errors"]]
    frame = rows.copy()
    frame["timestamp_utc"] = pd.to_datetime(frame.window_start, unit="ns", utc=True)
    frame["timestamp_et"] = frame.timestamp_utc.dt.tz_convert("America/New_York")
    frame = frame[frame.session_end_date.astype(str).eq(session.isoformat())]
    last_session_timestamp = frame.timestamp_et.max() if not frame.empty else None
    clock = frame.timestamp_et.dt.time
    frame = frame[(clock >= pd.Timestamp("09:30").time()) & (clock < pd.Timestamp("16:00").time())]
    expected = pd.date_range(f"{session} 09:30", f"{session} 15:59", freq="min", tz="America/New_York")
    actual = pd.DatetimeIndex(frame.timestamp_et)
    missing, duplicates = expected.difference(actual), int(actual.duplicated().sum())
    if len(missing): issues.append(f"missing_rth_minutes:{len(missing)}")
    if duplicates:
        return None, [f"duplicate_timestamps:{duplicates}"]
    if len(frame) != EXPECTED_RTH_MINUTES: issues.append(f"rth_bar_count:{len(frame)}")
    if frame.empty and last_session_timestamp is not None:
        issues.append(f"stale_provider_last_timestamp_et:{last_session_timestamp.isoformat()}")
    if issues and require_complete_rth:
        return None, issues
    frame["selected_contract"] = ticker
    return frame.sort_values("timestamp_utc"), issues


def _history(product: str, contract: str) -> list[dict[str, Any]]:
    if not LEDGER.exists():
        return []
    history = []
    for line in LEDGER.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("event_type") == "session" and row.get("product") == product and row.get("contract") == contract:
            history.append(row["session_summary"])
    return history


def _setup_audit(bars: pd.DataFrame, history: list[dict[str, Any]], contract: str) -> list[dict[str, Any]]:
    """Record every opening-range breakout and its first causal rejection."""
    opening = bars[(bars.index.time >= pd.Timestamp("09:30").time()) &
                   (bars.index.time < pd.Timestamp("10:00").time())]
    if len(opening) != 6:
        return [{"status": "rejected", "reason": "incomplete_opening_range"}]
    top, bottom = float(opening.high.max()), float(opening.low.min())
    window = bars[(bars.end.dt.time >= pd.Timestamp("10:05").time()) &
                  (bars.end.dt.time <= pd.Timestamp("11:30").time())]
    output = []
    for stamp, bar in window.iterrows():
        long, short = float(bar.close) >= top + .25, float(bar.close) <= bottom - .25
        if long == short:
            continue
        slot = stamp.strftime("%H:%M")
        values = [row["slots"].get(slot) for row in history if row["contract"] == contract]
        values = [float(value) for value in values if value is not None]
        baseline = float(np.median(values[-20:])) if len(values) >= 20 else None
        ratio = None if baseline in (None, 0) else float(bar.volume / baseline)
        accepted = baseline is not None and float(bar.volume) >= baseline
        output.append({"timestamp": bar.end.tz_convert("UTC").isoformat(),
                       "direction": "long" if long else "short", "volume": float(bar.volume),
                       "baseline": baseline, "relative_volume": ratio,
                       "elevated_relative_volume_1_5": None if ratio is None else ratio >= 1.5,
                       "status": "eligible_signal" if accepted else "rejected",
                       "reason": None if accepted else "same_contract_volume_warmup"})
    if not output:
        output.append({"status": "no_signal", "reason": "no_opening_range_breakout"})
    return output


def _select_contract(product: str, session: date) -> list[str]:
    windows = contract_windows(product, session - timedelta(days=45), session + timedelta(days=1))
    active = [row for row in windows if row.start <= session <= row.end]
    return [row.ticker for row in sorted(active, key=lambda value: value.expiry)[:2]]


def collect_session(client: MassiveClient, product: str, session: date) -> dict[str, Any]:
    if session < START:
        raise ValueError("prospective collection cannot observe sessions before 2026-10-24")
    if LEDGER.exists():
        for row in _ledger_rows_unlocked():
            if (row.get("event_type") == "session" and row.get("product") == product
                    and row.get("session") == str(session)):
                return {"product": product, "session": str(session), "status": "duplicate_skipped",
                        "observation_id": row["observation_id"], "appended": False, "issues": []}
    candidates = _select_contract(product, session)
    if not candidates:
        return {"product": product, "session": str(session), "status": "rejected", "issues": ["no_contract"]}
    fetched: dict[str, pd.DataFrame] = {}
    candidate_coverage: dict[str, dict[str, Any]] = {}
    receipts = []
    for ticker in candidates:
        rows, receipt = _fetch(client, ticker, session)
        frame, defects = _normalize(rows, ticker, session, require_complete_rth=False)
        receipts.append(receipt)
        candidate_coverage[ticker] = {
            "rth_bar_count": 0 if frame is None else len(frame),
            "coverage_issues": defects,
            "usable_for_volume_comparison": frame is not None,
            "complete_for_execution": frame is not None and not defects,
        }
        if frame is not None:
            fetched[ticker] = frame
    # Frozen causal roll rule: highest RTH volume, but only prior prospective
    # session evidence may influence a transition. Until then nearest expiry.
    selected_ticker = candidates[0]
    previous = [json.loads(line) for line in LEDGER.read_text(encoding="utf-8").splitlines()] if LEDGER.exists() else []
    prior = [row for row in previous if row.get("event_type") == "session" and row.get("product") == product]
    if prior and len(candidates) == 2:
        last = prior[-1]
        prior_volumes = last.get("candidate_rth_volume") or {}
        if all(ticker in prior_volumes for ticker in candidates):
            selected_ticker = max(candidates, key=lambda ticker: prior_volumes[ticker])
    selected_coverage = candidate_coverage.get(selected_ticker) or {}
    selected_issues = [
        f"{selected_ticker}:{item}"
        for item in selected_coverage.get("coverage_issues", ["provider_unavailable"])
    ]
    if selected_ticker not in fetched or selected_issues:
        result = {
            "product": product, "session": str(session), "status": "rejected",
            "selected_contract": selected_ticker, "issues": selected_issues,
            "candidate_coverage": candidate_coverage, "source_receipts": receipts,
            "admission_policy_version": ADMISSION_POLICY_VERSION,
        }
        result["observation_id"] = _hash({
            "type": "rejected", "product": product, "session": str(session),
            "selected_contract": selected_ticker, "issues": selected_issues,
            "responses": [row.get("response_sha256") for row in receipts],
            "admission_policy_version": ADMISSION_POLICY_VERSION,
        })
        append_event({**result, "event_type": "session_rejection", "recorded_at": datetime.now(timezone.utc).isoformat()})
        return result
    minutes = fetched[selected_ticker]
    bars = _bars5(minutes)
    summary = _summary(minutes, bars)
    history = _history(product, selected_ticker)
    setup_audit = _setup_audit(bars, history, selected_ticker)
    spec = next(row for row in build_exploratory_specs() if row["candidate_id"] == STRATEGY_ID)
    signal, reason = _signal(STRATEGY_ID, bars, history, selected_ticker)
    trade = None
    status = "warmup" if len(history) < 20 else reason
    if signal is not None:
        trade, status = _execute(spec, product, minutes, signal, "prospective")
    elevated = None
    if signal is not None:
        signal_start = signal["time"] - pd.Timedelta(minutes=5)
        signal_bar = bars.loc[signal_start]
        prior_slot = [row["slots"].get(signal_start.strftime("%H:%M")) for row in history]
        prior_slot = [float(value) for value in prior_slot if value is not None]
        if len(prior_slot) >= 20:
            elevated = float(signal_bar.volume / np.median(prior_slot[-20:])) >= 1.5
    event = {
        "event_type": "session", "observation_id": _hash({"strategy": spec["spec_sha256"], "product": product,
        "session": str(session), "contract": selected_ticker}), "recorded_at": datetime.now(timezone.utc).isoformat(),
        "product": product, "session": str(session), "contract": selected_ticker, "status": status,
        "first_failing_condition": None if trade else status, "signal": None if signal is None else {
            "direction": signal["direction"], "timestamp": signal["time"].tz_convert("UTC").isoformat(),
            "elevated_relative_volume_1_5": elevated},
        "setup_audit": setup_audit, "simulated_trade": None if trade is None else trade.__dict__, "strategy_id": STRATEGY_ID,
        "strategy_sha256": spec["spec_sha256"], "relative_volume_threshold": 1.5,
        "session_summary": summary,
        "candidate_rth_volume": {ticker: float(frame.volume.sum()) for ticker, frame in fetched.items()},
        "candidate_coverage": candidate_coverage, "source_receipts": receipts, "issues": [],
        "admission_policy_version": ADMISSION_POLICY_VERSION, "broker_execution_enabled": False,
    }
    event["trade_verification"] = "NOT_APPLICABLE" if trade is None else (
        "MATCH" if _verify_trade(trade.__dict__, minutes) else "MISMATCH")
    appended = append_event(event)
    return {**event, "appended": appended}


def _verify_trade(trade: dict[str, Any], minutes: pd.DataFrame) -> bool:
    """Independently replay stop-before-target execution and P&L arithmetic."""
    side = 1 if trade["direction"] == "long" else -1
    point = 50.0 if trade["product"] == "ES" else 20.0
    future = minutes[minutes.timestamp_utc >= pd.Timestamp(trade["entry_time"])]
    observed_price = observed_reason = observed_time = None
    stop, target = float(trade["stop_price"]), float(trade["target_price"])
    for row in future.itertuples():
        if row.timestamp_et.time() >= pd.Timestamp("15:55").time():
            observed_price, observed_reason, observed_time = float(row.open) - side * .25, "session_exit", row.timestamp_utc
            break
        if side == 1:
            if row.open <= stop: observed_price, observed_reason = float(row.open) - .25, "gap_stop"
            elif row.low <= stop: observed_price, observed_reason = stop - .25, "stop"
            elif row.high >= target: observed_price, observed_reason = target - .25, "target"
        else:
            if row.open >= stop: observed_price, observed_reason = float(row.open) + .25, "gap_stop"
            elif row.high >= stop: observed_price, observed_reason = stop + .25, "stop"
            elif row.low <= target: observed_price, observed_reason = target + .25, "target"
        if observed_price is not None:
            observed_time = row.timestamp_utc
            break
    expected = side * (float(trade["exit_price"]) - float(trade["entry_price"])) * point - 5.0
    return (observed_price is not None and abs(observed_price - float(trade["exit_price"])) < 1e-9 and
            observed_reason == trade["exit_reason"] and observed_time.isoformat() == trade["exit_time"] and
            abs(expected - float(trade["net_pnl_usd"])) < 1e-9 and
            abs(expected / float(trade["initial_risk_usd"]) - float(trade["net_r"])) < 1e-9)


def _accepted_product_sessions() -> set[tuple[str, str]]:
    if not LEDGER.exists():
        return set()
    return {
        (str(row.get("product")), str(row.get("session")))
        for row in _ledger_rows_unlocked()
        if row.get("event_type") == "session"
    }


def _catchup_sessions(target: date) -> list[date]:
    if target < START:
        return []
    sessions: list[date] = []
    current = START
    while current <= target:
        if current.weekday() < 5:
            sessions.append(current)
        current += timedelta(days=1)
    return sessions


def _bound_calendar() -> tuple[dict[str, Any] | None, str | None]:
    """The forward protocol's bound calendar, verified against the sha its config pins; (None, issue) on any problem."""
    try:
        want = json.loads((FORWARD_GROUP_DIR / "FORWARD_CONFIG.json").read_text(encoding="utf-8"))["calendar"]["sha256"]
        raw = (FORWARD_GROUP_DIR / "CALENDAR.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != want:
            return None, "catchup_calendar_unavailable:sha_mismatch"
        calendar = json.loads(raw)
        if not calendar.get("scheduled_sessions"):
            return None, "catchup_calendar_unavailable:empty"
        return calendar, None
    except Exception as exc:  # never stop the live job over its scheduling aid
        return None, mask_secrets(f"catchup_calendar_unavailable:{type(exc).__name__}")


def _is_closure(session: str, calendar: dict[str, Any] | None) -> bool:
    """A weekday inside the calendar's range that is not a scheduled session (an exchange closure)."""
    if not calendar:
        return False
    days = calendar["scheduled_sessions"]
    return days[0] <= session <= days[-1] and session not in set(days)


def _settled_early_closes(rows: list[dict[str, Any]], calendar: dict[str, Any] | None) -> set[tuple[str, str]]:
    """(product, session) early closes already rejected for missing regular-hours minutes after the provider completed them."""
    if not calendar:
        return set()
    early = set(calendar.get("early_close") or {})
    out = set()
    for row in rows:
        session = str(row.get("session"))
        if row.get("event_type") != "session_rejection" or session not in early:
            continue
        if not any("missing_rth_minutes" in str(issue) for issue in row.get("issues") or []):
            continue
        try:
            recorded = datetime.fromisoformat(str(row.get("recorded_at")))
        except ValueError:
            continue
        cutoff = datetime.combine(date.fromisoformat(session), clock_time(0), tzinfo=timezone.utc) + SETTLED_AFTER
        if recorded.tzinfo and recorded >= cutoff:
            out.add((str(row.get("product")), session))
    return out


def _pending(sessions: list[date], accepted: set[tuple[str, str]], rows: list[dict[str, Any]],
             calendar: dict[str, Any] | None) -> tuple[list[tuple[str, date]], dict[str, int]]:
    """Product-sessions to fetch, oldest first, after the catch-up policy; plus counts of what it skipped."""
    settled = _settled_early_closes(rows, calendar)
    closures = {str(s) for s in sessions if _is_closure(str(s), calendar)}
    out = [(product, session) for session in sessions for product in ("ES", "NQ")
           if (product, str(session)) not in accepted and str(session) not in closures and (product, str(session)) not in settled]
    return out, {"skipped_closures": len(closures), "settled_early_close_pairs": len(settled)}


def _read_state() -> dict[str, Any] | None:
    if not STATE.exists():
        return None
    try:
        value = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"status": "UNREADABLE"}
    return value if isinstance(value, dict) else {"status": "UNREADABLE"}


def daily_collect(as_of: date | None = None) -> dict[str, Any]:
    from src.research.experiment_registry import ensure_prospective_registered

    spec = next(row for row in build_exploratory_specs() if row["candidate_id"] == STRATEGY_ID)
    ensure_prospective_registered(spec)
    target = as_of or _latest_complete_session(datetime.now(timezone.utc).astimezone())
    run_id = _hash({"started_at": datetime.now(timezone.utc).isoformat(), "pid": os.getpid()})
    prior_state = _read_state()
    recovered_interrupted = bool(prior_state and prior_state.get("status") == "RUNNING")
    _atomic_write_json(STATE, {
        "schema_version": "prospective_collector_state_v1", "status": "RUNNING",
        "run_id": run_id, "target_session": str(target),
        "started_at": datetime.now(timezone.utc).isoformat(),
        "recovered_interrupted_run": recovered_interrupted,
    })
    try:
        results = []
        sessions = [target] if as_of is not None else _catchup_sessions(target)
        accepted = _accepted_product_sessions()
        calendar, calendar_issue = (None, None) if as_of is not None else _bound_calendar()
        all_pending, skipped = _pending(sessions, accepted, _ledger_rows_unlocked() if LEDGER.exists() else [], calendar)
        pending = all_pending[: MAX_CATCHUP_SESSIONS * 2]
        if pending:
            load_dotenv(ROOT / ".env")
            key = os.getenv("MASSIVE_API_KEY") or os.getenv("POLYGON_API_KEY") or ""
            if not key:
                results.append({"status": "provider_failure", "issues": ["missing_massive_api_key"]})
            else:
                client = MassiveClient(key)
                for product, session in pending:
                    try:
                        results.append(collect_session(client, product, session))
                    except Exception as exc:
                        results.append({"product": product, "session": str(session), "status": "provider_failure",
                                        "issues": [mask_secrets(f"{type(exc).__name__}:{exc}")]})
        ids, checksum = _existing()
        rows = _ledger_rows_unlocked() if LEDGER.exists() else []
        strategy_rows = [row for row in rows if row.get("product") in {"ES", "NQ"}]
        completed = sum(int(row.get("simulated_trade") is not None) for row in strategy_rows)
        elevated = sum(int(bool((row.get("signal") or {}).get("elevated_relative_volume_1_5")))
                       for row in strategy_rows)
        report = {"schema_version": "prospective_daily_status_v2", "generated_at": datetime.now(timezone.utc).isoformat(),
                  "target_session": str(target), "sessions_considered": [str(row) for row in sessions],
                  "pending_product_sessions": len(pending),
                  "deferred_product_sessions": max(0, len(all_pending) - len(pending)),
                  "new_results": results, "observation_count": len(ids),
                  "completed_simulated_trades": completed, "elevated_relative_volume_signals": elevated,
                  "ledger_tip_checksum": checksum, "start_after": "2026-10-23",
                  "admission_policy_version": ADMISSION_POLICY_VERSION, "validation": "SEALED_UNTOUCHED",
                  "holdout": "SEALED_UNTOUCHED", "broker_execution_enabled": False,
                  "recovered_interrupted_run": recovered_interrupted,
                  "catchup_policy": CATCHUP_POLICY_VERSION, "catchup_skipped": skipped,
                  "unresolved_issues": [issue for row in results for issue in row.get("issues", [])]
                  + ([calendar_issue] if calendar_issue else [])}
        _atomic_write_json(REPORT, report)
        _atomic_write_json(STATE, {
            "schema_version": "prospective_collector_state_v1", "status": "COMPLETED",
            "run_id": run_id, "target_session": str(target),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "report_sha256": hashlib.sha256(REPORT.read_bytes()).hexdigest(),
            "recovered_interrupted_run": recovered_interrupted,
        })
        return report
    except Exception as exc:
        _atomic_write_json(STATE, {
            "schema_version": "prospective_collector_state_v1", "status": "FAILED",
            "run_id": run_id, "target_session": str(target),
            "failed_at": datetime.now(timezone.utc).isoformat(),
            "error": mask_secrets(f"{type(exc).__name__}:{exc}"),
            "broker_execution_enabled": False,
        })
        raise


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--date", help="completed session date YYYY-MM-DD")
    args = parser.parse_args()
    report = daily_collect(date.fromisoformat(args.date) if args.date else None)
    print(json.dumps(report, indent=2, default=str))
    if report.get("unresolved_issues"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()
