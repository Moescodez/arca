"""Desk trade journal: append-only, hash-chained JSONL (docs/desk/STAGE_C_JOURNAL_DESIGN_DRAFT.md, owner-approved 2026-11-23).

- One file, data/journal/desk_journal.jsonl. Every line: schema desk.journal.v1, seq, event_id, recorded_at, mode,
  trade_id, event_type, payload, config_sha256, prev_hash, hash. Lines are only ever appended; corrections are events.
- LIVE and PAPER are fixed per trade at PLAN (trade IDs L-/P-). LIVE plans are checked here against the $5 live limit
  (src/desk/risk.py, LIVE mode); a plan over the limit is stored as PLAN_REJECTED and cannot take an entry.
- Allow-listed payloads only. No account, login or order-ID field exists. Free text is refused if it looks sensitive.
  TradingView MCP quotes and untimed quotes are refused. Manual execution only: nothing here places an order.
- restore: dry run by default; never deletes; refuses when the journal and the backup have diverged.

    .venv/bin/python -m src.desk.journal verify
    .venv/bin/python -m src.desk.journal restore --from ~/ThesisForge_Backups/<generation> [--apply]
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
from zoneinfo import ZoneInfo

from src.desk import risk

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "data/journal/desk_journal.jsonl"
REL = "data/journal/desk_journal.jsonl"
SCHEMA = "desk.journal.v1.1"   # v1.1 = v1 + PLAN.conviction + REVIEW (additive; v1 lines stay valid, never rewritten)
KNOWN_SCHEMAS = {"desk.journal.v1", SCHEMA}
JOURNAL_CONFIG = Path(__file__).resolve().parents[2] / "configs/desk_journal_v1.json"
ET = ZoneInfo("America/New_York")
MODES = {"LIVE": "L", "PAPER": "P"}
MARKET = "MARKET"  # envelope mode of OBSERVATION events: market context, neither a live nor a paper trade
EVENT_TYPES = {"PLAN", "PLAN_REJECTED", "RISK_SNAPSHOT", "ENTRY_REPORTED", "EXIT_REPORTED", "CANCEL", "CORRECTION", "NOTE",
               "OBSERVATION", "REVIEW"}
UNDERLYINGS = ("TQQQ", "SQQQ")
OCC = re.compile(r"^(TQQQ|SQQQ)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$")
QUOTE_SOURCES = {"MANUAL_OBSERVATION"}
FILL_SOURCES = {"LIVE": {"BROKER_CONFIRMATION"}, "PAPER": {"PAPER_ASSUMED"}}
EXIT_REASONS = {"stop", "target", "time", "discretion", "before_expiry_close"}
CORRECTABLE = {"ENTRY_REPORTED": {"quantity", "avg_price", "fill_time", "fees_usd"},
               "EXIT_REPORTED": {"quantity", "avg_price", "fill_time", "fees_usd", "reason"}}
SENSITIVE = [(re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "an email address"),
             (re.compile(r"\d{9,}"), "a long digit sequence (account or ID number?)"),
             (re.compile(r"(?i)\b(pass(word|code)|api[\s_-]?key|token|secret|ssn|social security|routing|account\s*(number|no\.?|#))\b"),
              "credential or account wording")]


class JournalError(ValueError):
    pass


def _canon(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _iso(value: Any, field: str) -> str:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise JournalError(f"{field} must be an ISO time with a UTC offset")
    if stamp.tzinfo is None:
        raise JournalError(f"{field} must include a UTC offset")
    return stamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _number(value: Any, field: str, *, integer: bool = False) -> Any:
    ok = isinstance(value, int) if integer else isinstance(value, (int, float))
    if not ok or isinstance(value, bool) or value != value or value in (float("inf"), float("-inf")) or value <= 0:
        raise JournalError(f"{field} must be a positive {'whole number' if integer else 'number'}")
    return value


def _text(value: Any, field: str, *, limit: int = 2000) -> str:
    text = str(value or "").strip()
    if len(text) > limit:
        raise JournalError(f"{field} is longer than {limit} characters")
    for pattern, what in SENSITIVE:
        if pattern.search(text):
            raise JournalError(f"{field} refused: it looks like {what}. Do not store credentials or account information")
    return text


# ---------------------------------------------------------------- reading and verification

def read(path: Path = PATH) -> List[Dict[str, Any]]:
    """All events, after verifying schema, sequence and the hash chain. Raises JournalError at the first bad line."""
    path = Path(path)
    if not path.exists():
        return []
    rows, prev = [], "0" * 64
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            raise JournalError(f"line {n}: blank line")
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            raise JournalError(f"line {n}: not valid JSON")
        if row.get("schema") not in KNOWN_SCHEMAS:
            raise JournalError(f"line {n}: unknown schema {row.get('schema')!r}; the journal is read-only for this version")
        if row.get("seq") != n or row.get("prev_hash") != prev:
            raise JournalError(f"line {n}: sequence or chain broken")
        body = {k: v for k, v in row.items() if k != "hash"}
        if _sha(_canon(body)) != row.get("hash"):
            raise JournalError(f"line {n}: hash mismatch (edited or corrupt)")
        rows.append(row)
        prev = row["hash"]
    return rows


def verify(path: Path = PATH, *, backups: Optional[Path] = None) -> Dict[str, Any]:
    try:
        rows = read(path)
    except JournalError as exc:
        return {"status": "BROKEN", "error": str(exc), "path": str(path)}
    out = {"status": "VERIFIED", "events": len(rows), "tip": rows[-1]["hash"] if rows else None, "path": str(path),
           "live_trades": len({r["trade_id"] for r in rows if r["mode"] == "LIVE" and r["trade_id"]}),
           "paper_trades": len({r["trade_id"] for r in rows if r["mode"] == "PAPER" and r["trade_id"]}),
           "observations": sum(r["event_type"] == "OBSERVATION" for r in rows)}
    latest = latest_backup(backups)
    out["latest_backup_with_journal"] = latest
    return out


def latest_backup(parent: Optional[Path] = None) -> Optional[Dict[str, Any]]:
    parent = Path(parent) if parent else Path.home() / "ThesisForge_Backups"
    if not parent.is_dir():
        return None
    for gen in sorted((p for p in parent.iterdir() if p.is_dir() and p.name[:8].isdigit()), reverse=True):
        if (gen / "files" / REL).exists():
            stamp = datetime.strptime(gen.name[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            return {"generation": gen.name, "age_hours": round((datetime.now(timezone.utc) - stamp).total_seconds() / 3600, 1)}
    return None


# ---------------------------------------------------------------- appending

@contextmanager
def _locked(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.parent / f".{path.name}.lock"
    fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _config_sha() -> str:
    return hashlib.sha256(risk.CONFIG.read_bytes()).hexdigest()


def _append(path: Path, mode: str, trade_id: Any, event_type: str, payload: Dict[str, Any],
            now: Optional[datetime] = None) -> Dict[str, Any]:
    if event_type not in EVENT_TYPES or (mode not in MODES and not (mode == MARKET and event_type == "OBSERVATION")) \
            or (event_type == "OBSERVATION" and (mode != MARKET or trade_id is not None)):
        raise JournalError("invalid mode or event type")
    with _locked(path):
        rows = read(path)  # refuses to append to a broken or unknown-version journal
        if callable(trade_id):
            trade_id = trade_id(rows)  # assigned under the same lock as the append
        body = {"schema": SCHEMA, "seq": len(rows) + 1, "recorded_at": _iso((now or datetime.now(timezone.utc)).isoformat(), "recorded_at"),
                "mode": mode, "trade_id": trade_id, "event_type": event_type, "payload": payload,
                "config_sha256": _config_sha(), "prev_hash": rows[-1]["hash"] if rows else "0" * 64}
        body["event_id"] = _sha(_canon({k: v for k, v in body.items() if k not in ("seq", "prev_hash")}))
        row = {**body, "hash": _sha(_canon(body))}
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, (_canon(row) + "\n").encode("utf-8"))
            os.fsync(fd)
        finally:
            os.close(fd)
        os.chmod(path, 0o600)
    return row


def _trades(rows: Iterable[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        if r.get("trade_id"):
            out.setdefault(r["trade_id"], []).append(r)
    return out


def _next_trade_id(rows: List[Dict[str, Any]], mode: str, day: date) -> str:
    prefix = f"{MODES[mode]}-{day:%Y%m%d}-"
    used = [int(t[len(prefix):]) for t in _trades(rows) if t.startswith(prefix)]
    return f"{prefix}{max(used, default=0) + 1:03d}"


def _parse_contract(contract: Dict[str, Any], underlying: str) -> Dict[str, Any]:
    occ = str(contract.get("occ_symbol") or "").replace(" ", "")
    m = OCC.match(occ)
    if not m:
        raise JournalError("contract.occ_symbol must look like TQQQ261218C00080000")
    sym, yy, mm, dd, cp, strike = m.groups()
    expiry = date(2000 + int(yy), int(mm), int(dd))
    right = "call" if cp == "C" else "put"
    if sym != underlying:
        raise JournalError("contract symbol does not match the underlying")
    if contract.get("expiry") and str(contract["expiry"]) != expiry.isoformat():
        raise JournalError("contract.expiry does not match the OCC symbol")
    if contract.get("right") and contract["right"] != right:
        raise JournalError("contract.right does not match the OCC symbol")
    if contract.get("strike") is not None and abs(float(contract["strike"]) - int(strike) / 1000) > 1e-9:
        raise JournalError("contract.strike does not match the OCC symbol")
    return {"occ_symbol": occ, "expiry": expiry.isoformat(), "right": right, "strike": int(strike) / 1000}


def plan(*, mode: str, underlying: str, structure: str, contract: Dict[str, Any], quantity: int, limit_price: float,
         quote: Dict[str, Any], exits: Optional[Dict[str, Any]] = None, setup_tags: Iterable[str] = (), thesis: str = "",
         conviction: Optional[int] = None, conviction_reason: str = "",
         now: Optional[datetime] = None, path: Path = PATH, config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Record a PLAN (or PLAN_REJECTED). The risk check is computed here in the trade's own mode, never taken from input."""
    if mode not in MODES:
        raise JournalError("mode must be LIVE or PAPER")
    if underlying not in UNDERLYINGS:
        raise JournalError(f"underlying must be one of {UNDERLYINGS}")
    c = _parse_contract(contract, underlying)
    if structure not in ("long_call", "long_put") or (structure == "long_call") != (c["right"] == "call"):
        raise JournalError("structure must be long_call for a call contract or long_put for a put contract")
    _number(quantity, "quantity", integer=True)
    _number(limit_price, "limit_price")
    if not isinstance(quote, dict) or quote.get("source") not in QUOTE_SOURCES:
        raise JournalError("quote.source must be MANUAL_OBSERVATION (TradingView MCP values are never stored)")
    q = {"source": "MANUAL_OBSERVATION", "quote_time": _iso(quote.get("quote_time"), "quote.quote_time"),
         "bid": _number(quote.get("bid"), "quote.bid"), "ask": _number(quote.get("ask"), "quote.ask")}
    if q["bid"] > q["ask"]:
        raise JournalError("quote is crossed (bid above ask)")
    for opt in ("iv", "delta"):
        if quote.get(opt) is not None:
            if not isinstance(quote[opt], (int, float)) or isinstance(quote[opt], bool):
                raise JournalError(f"quote.{opt} must be a number")
            q[opt] = quote[opt]
    now = now or datetime.now(timezone.utc)
    dte = (date.fromisoformat(c["expiry"]) - now.astimezone(ET).date()).days
    check = risk.risk_check(structure, premium=limit_price, proposed_contracts=quantity, days_to_expiry=dte,
                            mode=mode.lower(), config=config)
    ex = {}
    for k in ("stop_premium", "target_premium"):
        if exits and exits.get(k) is not None:
            ex[k] = _number(exits[k], f"exits.{k}")
    if exits and exits.get("time_exit"):
        ex["time_exit"] = _iso(exits["time_exit"], "exits.time_exit")
    tags = [_text(t, "setup_tags", limit=60) for t in setup_tags]
    payload = {"underlying": underlying, "structure": structure, "contract": c, "quantity": quantity,
               "limit_price": limit_price, "quote": q, "exits": ex, "exits_note": "information only",
               "setup_tags": tags, "thesis": _text(thesis, "thesis"), "days_to_expiry": dte,
               "conviction": _conviction(conviction), "conviction_reason": _text(conviction_reason, "conviction_reason", limit=300),
               "risk": {k: check.get(k) for k in ("verdict", "mode", "limit_usd", "max_loss_per_contract_usd", "max_contracts",
                                                   "proposed_max_loss_usd", "reason", "exposure")}}
    event = "PLAN" if check["verdict"] == "WITHIN_BUDGET" else "PLAN_REJECTED"
    day = now.astimezone(ET).date()
    return _append(path, mode, lambda rows: _next_trade_id(rows, mode, day), event, payload, now)


def _trade(path: Path, trade_id: str) -> List[Dict[str, Any]]:
    events = _trades(read(path)).get(trade_id)
    if not events:
        raise JournalError(f"unknown trade {trade_id}")
    return events


def _open_quantity(events: List[Dict[str, Any]]) -> int:
    entered = sum(e["payload"]["quantity"] for e in events if e["event_type"] == "ENTRY_REPORTED")
    exited = sum(e["payload"]["quantity"] for e in events if e["event_type"] == "EXIT_REPORTED")
    return entered - exited


def _fill(events: List[Dict[str, Any]], quantity: int, avg_price: float, fill_time: str, source: str,
          fees_usd: Optional[float]) -> Dict[str, Any]:
    mode = events[0]["mode"]
    if source not in FILL_SOURCES[mode]:
        raise JournalError(f"{mode} fills need source {sorted(FILL_SOURCES[mode])}")
    payload = {"quantity": _number(quantity, "quantity", integer=True), "avg_price": _number(avg_price, "avg_price"),
               "fill_time": _iso(fill_time, "fill_time"), "source": source}
    if fees_usd is not None:
        if not isinstance(fees_usd, (int, float)) or isinstance(fees_usd, bool) or fees_usd < 0:
            raise JournalError("fees_usd must be zero or positive")
        payload["fees_usd"] = fees_usd
    return payload


def entry(trade_id: str, *, quantity: int, avg_price: float, fill_time: str, source: str, fees_usd: Optional[float] = None,
          fill_rule: str = "", path: Path = PATH, now: Optional[datetime] = None) -> Dict[str, Any]:
    events = _trade(path, trade_id)
    kinds = {e["event_type"] for e in events}
    if events[0]["event_type"] != "PLAN":
        raise JournalError("only a PLAN within the risk limit can take an entry (this trade was rejected)")
    if "CANCEL" in kinds:
        raise JournalError("this plan was cancelled")
    payload = _fill(events, quantity, avg_price, fill_time, source, fees_usd)
    if events[0]["mode"] == "PAPER":
        payload["fill_rule"] = _text(fill_rule, "fill_rule", limit=200) or "not stated"
    plan_p = events[0]["payload"]
    entered = sum(e["payload"]["quantity"] for e in events if e["event_type"] == "ENTRY_REPORTED") + quantity
    breaches = []
    if entered > plan_p["quantity"]:
        breaches.append("ENTRY_ABOVE_PLANNED_QUANTITY")
    if entered > (plan_p["risk"].get("max_contracts") or 0):
        breaches.append("ENTRY_ABOVE_RISK_LIMIT")
    if avg_price > plan_p["limit_price"]:
        breaches.append("FILL_ABOVE_LIMIT_PRICE")
    payload["breaches"] = breaches
    return _append(path, events[0]["mode"], trade_id, "ENTRY_REPORTED", payload, now)


def exit(trade_id: str, *, quantity: int, avg_price: float, fill_time: str, source: str, reason: str,
         fees_usd: Optional[float] = None, path: Path = PATH, now: Optional[datetime] = None) -> Dict[str, Any]:  # noqa: A001
    events = _trade(path, trade_id)
    if reason not in EXIT_REASONS:
        raise JournalError(f"reason must be one of {sorted(EXIT_REASONS)}")
    if quantity > _open_quantity(events):
        raise JournalError("exit quantity is larger than the open quantity")
    payload = _fill(events, quantity, avg_price, fill_time, source, fees_usd)
    payload["reason"] = reason
    expiry = date.fromisoformat(events[0]["payload"]["contract"]["expiry"])
    filled = datetime.fromisoformat(payload["fill_time"].replace("Z", "+00:00")).astimezone(ET).date()
    payload["breaches"] = ["EXIT_ON_OR_AFTER_EXPIRATION_DAY"] if filled >= expiry else []
    return _append(path, events[0]["mode"], trade_id, "EXIT_REPORTED", payload, now)


def _journal_config() -> Dict[str, Any]:
    return json.loads(JOURNAL_CONFIG.read_text())


def _conviction(value: Any) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or str(value) not in _journal_config()["conviction_levels"]:
        raise JournalError("conviction must be 1 (low), 2 (medium) or 3 (high)")
    return value


def review(trade_id: str, *, mfe_premium: Optional[float] = None, mae_premium: Optional[float] = None,
           mistake_tags: Iterable[str] = (), notes: str = "", path: Path = PATH, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Post-trade review of a CLOSED trade (owner 2026-11-24): MFE/MAE option prices and mistake tags. Owner-reported.
    Several reviews may exist; analytics use the latest."""
    events = _trade(path, trade_id)
    if not any(e["event_type"] == "ENTRY_REPORTED" for e in events) or _open_quantity(events) != 0:
        raise JournalError("only a closed trade (entered and fully exited) can be reviewed")
    tags = list(dict.fromkeys(mistake_tags))
    unknown = [t for t in tags if t not in _journal_config()["mistake_tags"]]
    if unknown:
        raise JournalError(f"unknown mistake tags {unknown}; see configs/desk_journal_v1.json")
    payload = {"mistake_tags": tags, "notes": _text(notes, "notes", limit=1000), "source": "MANUAL_OBSERVATION"}
    entry_price = max(e["payload"]["avg_price"] for e in events if e["event_type"] == "ENTRY_REPORTED")
    for key, value in (("mfe_premium", mfe_premium), ("mae_premium", mae_premium)):
        if value is not None:
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0 or value != value:
                raise JournalError(f"{key} must be zero or a positive option price")
            payload[key] = value
    if "mfe_premium" in payload and "mae_premium" in payload and payload["mae_premium"] > payload["mfe_premium"]:
        raise JournalError("mae_premium (lowest price) cannot exceed mfe_premium (highest price)")
    if "mae_premium" in payload and payload["mae_premium"] > entry_price:
        payload["note_mae"] = "lowest price above the entry: the trade never went against you"
    return _append(path, events[0]["mode"], trade_id, "REVIEW", payload, now)


def cancel(trade_id: str, *, reason: str, path: Path = PATH, now: Optional[datetime] = None) -> Dict[str, Any]:
    events = _trade(path, trade_id)
    if any(e["event_type"] == "ENTRY_REPORTED" for e in events):
        raise JournalError("a trade with an entry cannot be cancelled; record an exit")
    return _append(path, events[0]["mode"], trade_id, "CANCEL", {"reason": _text(reason, "reason", limit=300)}, now)


def correction(trade_id: str, *, target_event_id: str, field: str, new_value: Any, reason: str, path: Path = PATH,
               now: Optional[datetime] = None) -> Dict[str, Any]:
    events = _trade(path, trade_id)
    target = next((e for e in events if e["event_id"] == target_event_id), None)
    if target is None:
        raise JournalError("target event is not part of this trade")
    if field not in CORRECTABLE.get(target["event_type"], set()):
        raise JournalError(f"{field} cannot be corrected on a {target['event_type']} event")
    if field == "fill_time":
        new_value = _iso(new_value, "new_value")
    elif field == "reason":
        if new_value not in EXIT_REASONS:
            raise JournalError("invalid exit reason")
    elif field == "quantity":
        _number(new_value, "new_value", integer=True)
    elif field == "fees_usd":
        if not isinstance(new_value, (int, float)) or isinstance(new_value, bool) or new_value < 0:
            raise JournalError("fees_usd must be zero or positive")
    else:
        _number(new_value, "new_value")
    payload = {"target_event_id": target_event_id, "field": field, "old_value": target["payload"].get(field),
               "new_value": new_value, "reason": _text(reason, "reason", limit=300)}
    return _append(path, events[0]["mode"], trade_id, "CORRECTION", payload, now)


def note(*, mode: str, text: str, trade_id: Optional[str] = None, path: Path = PATH, now: Optional[datetime] = None) -> Dict[str, Any]:
    if trade_id is not None and _trade(path, trade_id)[0]["mode"] != mode:
        raise JournalError("note mode does not match the trade's mode")
    return _append(path, mode, trade_id, "NOTE", {"text": _text(text, "text")}, now)


def observe(*, key: str, value: Any, observed_at: str, source: str = "MANUAL_OBSERVATION", path: Path = PATH,
            now: Optional[datetime] = None) -> Dict[str, Any]:
    """Store one market observation (owner approval 2026-11-23: 'save observations too'). Keys and types come from
    configs/desk_checklist_v1.json via setup_checklist; only MANUAL_OBSERVATION is accepted."""
    from src.desk import setup_checklist
    if source != "MANUAL_OBSERVATION":
        raise JournalError("observations must be MANUAL_OBSERVATION (TradingView MCP values are never stored)")
    stamp = _iso(observed_at, "observed_at")
    now = now or datetime.now(timezone.utc)
    checked = setup_checklist._clean({key: {"value": value, "observed_at": stamp, "source": source}}, now, float("inf"))[key]
    if checked["status"] == "INVALID":
        raise JournalError(f"observation {key!r} refused: {checked['reason']}")
    return _append(path, MARKET, None, "OBSERVATION", {"key": key, "value": value, "observed_at": stamp, "source": source}, now)


def latest_observations(path: Path = PATH) -> Dict[str, Dict[str, Any]]:
    """The most recently observed value of each key (by observed_at), for the checklist and context views."""
    out: Dict[str, Dict[str, Any]] = {}
    for r in read(path):
        if r["event_type"] == "OBSERVATION":
            p = r["payload"]
            if p["key"] not in out or p["observed_at"] >= out[p["key"]]["observed_at"]:
                out[p["key"]] = {"value": p["value"], "observed_at": p["observed_at"], "source": p["source"]}
    return out


# ---------------------------------------------------------------- export and restore

def export(mode: str, destination: Path, path: Path = PATH) -> Dict[str, Any]:
    if mode not in MODES:
        raise JournalError("mode must be LIVE or PAPER")
    rows = [r for r in read(path) if r["mode"] == mode]
    destination = Path(destination)
    destination.write_text("".join(_canon(r) + "\n" for r in rows), encoding="utf-8")
    os.chmod(destination, 0o400)
    return {"mode": mode, "events": len(rows), "destination": str(destination),
            "note": "read-only copy of one mode's events; the chain hashes refer to the full journal"}


def _inventory_hash(generation: Path) -> str:
    inv = generation / "inventory.json"
    recorded = (generation / "inventory.sha256").read_text().strip()
    if hashlib.sha256(inv.read_bytes()).hexdigest() != recorded:
        raise JournalError("backup inventory checksum mismatch")
    rows = {r.get("source"): r for r in json.loads(inv.read_text())["files"]}
    if REL not in rows:
        raise JournalError("this backup generation has no desk journal")
    return rows[REL]["sha256"]


def restore(generation: Path, *, path: Path = PATH, apply: bool = False, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Plan (and with apply=True perform) a restore from a backup generation. Never deletes; refuses on divergence."""
    generation, path = Path(generation), Path(path)
    backup = generation / "files" / REL
    expected = _inventory_hash(generation)
    if hashlib.sha256(backup.read_bytes()).hexdigest() != expected:
        raise JournalError("backed-up journal does not match its inventory hash (tampered or damaged backup)")
    backup_rows = read(backup)  # chain check on the backup itself
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    keep_as = None
    if not path.exists():
        action = "RESTORE_MISSING"
    else:
        try:
            current = read(path)
        except JournalError as exc:
            action, keep_as = "RESTORE_CORRUPT", path.with_name(f"{path.name}.corrupt-{stamp}")
            detail = str(exc)
        else:
            b, c = [r["hash"] for r in backup_rows], [r["hash"] for r in current]
            if c[:len(b)] == b:
                return {"action": "NOTHING_TO_RESTORE", "reason": "the backup is a prefix of the current journal",
                        "current_events": len(c), "backup_events": len(b), "applied": False}
            if b[:len(c)] == c:
                action, keep_as = "RESTORE_MISSING_TAIL", path.with_name(f"{path.name}.replaced-{stamp}")
            else:
                return {"action": "REFUSED_DIVERGED", "reason": "the journal and the backup each hold events the other lacks",
                        "current_tip": c[-1] if c else None, "backup_tip": b[-1] if b else None, "applied": False}
    out = {"action": action, "backup_events": len(backup_rows), "generation": str(generation), "applied": False,
           "keeps_previous_file_as": str(keep_as) if keep_as else None}
    if action == "RESTORE_CORRUPT":
        out["corruption"] = detail
    if not apply:
        out["note"] = "dry run: nothing changed. Re-run with --apply to restore"
        return out
    with _locked(path):
        tmp = path.with_name(f".{path.name}.restore-{stamp}")
        shutil.copyfile(backup, tmp)
        os.chmod(tmp, 0o600)
        if [r["hash"] for r in read(tmp)] != [r["hash"] for r in backup_rows]:
            raise JournalError("copied journal failed verification; nothing replaced")
        if keep_as:
            os.replace(path, keep_as)  # rename, never delete
        os.replace(tmp, path)
    out["applied"] = True
    out["verified_after_restore"] = verify(path, backups=generation.parent)["status"]
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Desk trade journal (manual execution only)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("verify")
    r = sub.add_parser("restore")
    r.add_argument("--from", dest="generation", required=True, type=Path)
    r.add_argument("--apply", action="store_true")
    r.add_argument("--to", type=Path, default=None,
                   help="restore into this file instead of the live journal (a restoration drill; the live journal is untouched)")
    e = sub.add_parser("export")
    e.add_argument("--mode", required=True, choices=sorted(MODES))
    e.add_argument("--to", required=True, type=Path)
    args = ap.parse_args(argv)
    try:
        # PATH is read here, at call time, never from a default bound at import (tests and drills redirect it).
        if args.cmd == "verify":
            out = verify(PATH)
        elif args.cmd == "restore":
            out = restore(args.generation, path=args.to or PATH, apply=args.apply)
        else:
            out = export(args.mode, args.to, path=PATH)
    except JournalError as exc:
        print(json.dumps({"status": "REFUSED", "error": str(exc)}, indent=1))
        return 1
    print(json.dumps(out, indent=1, default=str))
    return 0 if out.get("status") != "BROKEN" and not str(out.get("action", "")).startswith("REFUSED") else 1


if __name__ == "__main__":
    sys.exit(main())
