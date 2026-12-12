"""Arca Command Portal v2.1 actions: the portal's only code that writes a file or starts a process.

Three actions, each behind the server's CSRF checks (src/portal/server.py) and the scopes in configs/arca_portal_v1.json
"actions":
- log:   appends one PAPER entry to data/journal/arca_desk_v1.jsonl through src/desk/five_agent.journal_log, the desk's own
         validator and hash chain. Nothing else is written.
- size:  pure arithmetic through five_agent.size_day / size_shares_swing and risk.max_loss. Writes nothing, reads only the
         two desk configs. The prices are the owner's typed inputs, echoed back; no repo price is read.
- fetch: runs `scripts/arca_desk.py --mode swing|day --fetch` as a child process, one at a time. Its writes are confined
         to data/desk/live_cache by live_fetch.guard_path; its network code stays in that child, never in the portal.

No network library is imported here, no broker is touched, no trial is registered, data/historical is never opened and
src/data_acquisition/protected.py is never written.
"""
from __future__ import annotations

import hmac
import math
import os
import re
import secrets
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from src.portal import collect as C

ROOT = C.ROOT
DESK_SCRIPT = ROOT / "scripts/arca_desk.py"
FORBIDDEN = ("data/historical", "src/data_acquisition/protected.py")
TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")
PORTAL_GRADES = ("A", "B", "C")
SUMMARY_LINE = re.compile(r"^candidates for the subagents: .*$", re.M)
SECRETISH = re.compile(r"[A-Za-z0-9_\-]{24,}")
ERROR_NAME = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception|Violation|Refused))\b", re.M)


class ActionError(Exception):
    """A refused or invalid action: HTTP status plus a reason that carries no path, key or file content."""

    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status, self.reason = status, reason


def write_target(path: Path, root: Path = ROOT, cfg: Optional[Dict[str, Any]] = None) -> Path:
    """The resolved journal path, if it is a .jsonl file outside every denied and forbidden path; else ActionError."""
    cfg = cfg or C.load_config()
    p = Path(path).resolve()
    rel = p.relative_to(root.resolve()).as_posix() if p.is_relative_to(root.resolve()) else None
    for f in FORBIDDEN:
        fp = (root / f).resolve()
        if p == fp or p.is_relative_to(fp):
            raise ActionError(403, f"refused: the portal never writes under {f}")
    if rel is not None:
        for pre in cfg["deny_read_prefixes"]:
            if rel == pre or rel.startswith(pre + "/") or (pre == ".env" and rel.startswith(".env")):
                raise ActionError(403, f"refused: the portal never writes under {pre}")
    if p.suffix != ".jsonl":
        raise ActionError(403, "refused: the journal must be a .jsonl file")
    return p


def _num(body: Dict[str, Any], key: str, *, required: bool = False, positive: bool = False) -> Optional[float]:
    v = body.get(key)
    if v is None or v == "":
        if required:
            raise ActionError(400, f"{key} is required")
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ActionError(400, f"{key} must be a number") from None
    if not math.isfinite(x):
        raise ActionError(400, f"{key} must be finite")
    if positive and x <= 0:
        raise ActionError(400, f"{key} must be positive")
    return x


def _text(body: Dict[str, Any], key: str, limit: int) -> str:
    v = body.get(key, "")
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ActionError(400, f"{key} must be text")
    v = v.strip()
    if len(v) > limit:
        raise ActionError(400, f"{key} is longer than {limit} characters")
    return v


def _texts(body: Dict[str, Any], key: str, limit: int, most: int) -> List[str]:
    v = body.get(key) or []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v) or len(v) > most:
        raise ActionError(400, f"{key} must be a list of at most {most} texts")
    out = [x.strip() for x in v]
    if any(len(x) > limit for x in out):
        raise ActionError(400, f"each {key} item must be at most {limit} characters")
    return out


class FetchRunner:
    """One `arca_desk.py --fetch` child at a time. State is in memory only; nothing is logged to disk."""

    def __init__(self, timeout_s: float, command: Optional[Callable[[str], List[str]]] = None):
        self.timeout_s = timeout_s
        self.command = command or (lambda mode: [sys.executable, str(DESK_SCRIPT), "--mode", mode, "--fetch"])
        self._lock = threading.Lock()
        self._thread: Optional[threading.Thread] = None
        self.state: Dict[str, Any] = {"state": "idle", "mode": None, "started_at": None, "finished_at": None,
                                      "exit_code": None, "duration_s": None, "summary": None, "error": None,
                                      "last_done": {"swing": None, "day": None}}

    def status(self) -> Dict[str, Any]:
        with self._lock:
            s = {**self.state, "last_done": dict(self.state["last_done"])}
        if s["state"] == "running" and s["started_at"]:
            s["elapsed_s"] = round(time.time() - s["_t0"], 1) if "_t0" in s else None
        s.pop("_t0", None)
        return s

    def start(self, mode: str) -> Dict[str, Any]:
        if mode not in ("swing", "day"):
            raise ActionError(400, "mode must be swing or day")
        with self._lock:
            if self.state["state"] == "running":
                raise ActionError(409, f"a {self.state['mode']} fetch is already running (started {self.state['started_at']})")
            self.state.update(state="running", mode=mode, started_at=_now(), finished_at=None, exit_code=None,
                              duration_s=None, summary=None, error=None, _t0=time.time())
            cmd = self.command(mode)
            self._thread = threading.Thread(target=self._run, args=(mode, cmd), daemon=True)
            self._thread.start()
        return self.status()

    def wait(self, timeout: Optional[float] = None) -> None:
        t = self._thread
        if t:
            t.join(timeout)

    def _run(self, mode: str, cmd: List[str]) -> None:
        t0 = time.time()
        env = {**os.environ, "OMP_NUM_THREADS": "1", "PYTHONUNBUFFERED": "1"}
        code: Optional[int] = None
        summary = error = None
        try:
            p = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=self.timeout_s,
                               stdin=subprocess.DEVNULL)
            code = p.returncode
            m = SUMMARY_LINE.findall(p.stdout or "")
            summary = SECRETISH.sub("•••", m[-1])[:240] if m else None
            if code != 0:
                names = ERROR_NAME.findall(p.stderr or "")
                error = names[-1].split(".")[-1] if names else f"exit {code}"
        except subprocess.TimeoutExpired:
            error = f"timed out after {int(self.timeout_s)} s"
        except Exception as exc:                      # type only: never a path, a value or a key
            error = type(exc).__name__
        with self._lock:
            ok = code == 0 and error is None
            done = _now()
            self.state.update(state="done" if ok else "error", finished_at=done, exit_code=code,
                              duration_s=round(time.time() - t0, 1), summary=summary, error=error)
            self.state.pop("_t0", None)
            if ok:
                self.state["last_done"][mode] = done


def _now() -> str:
    return datetime.now(timezone.utc).astimezone(C.ET).isoformat(timespec="seconds")


class Actions:
    def __init__(self, journal: Optional[Path] = None, root: Path = ROOT, cfg: Optional[Dict[str, Any]] = None,
                 runner: Optional[FetchRunner] = None):
        from src.desk import five_agent as A
        self.A = A
        self.cfg = cfg or C.load_config()
        self.acfg = self.cfg["actions"]
        self.desk_cfg = A.load(A.CONFIG)
        if self.desk_cfg.get("broker_execution_enabled") is not False:
            raise RuntimeError("desk config must keep broker_execution_enabled false")
        if self.desk_cfg["journal"] != self.acfg["journal"]:
            raise RuntimeError("the portal journal scope and the desk journal differ")
        self.journal = write_target(journal or (root / self.acfg["journal"]), root, self.cfg)
        self.token = secrets.token_urlsafe(32)
        self.runner = runner or FetchRunner(float(self.acfg["fetch_timeout_seconds"]))
        self._jlock = threading.Lock()

    # ------------------------------------------------------------ session
    def session(self) -> Dict[str, Any]:
        d, s = self.desk_cfg["day"], self.desk_cfg["swing"]
        return {"token": self.token, "book": self.acfg["journal_book"], "grades": list(PORTAL_GRADES),
                "decisions": sorted(self.A.DECISIONS), "writes": self.acfg["writes"],
                "broker_execution_enabled": False,
                "defaults": {"account_usd": self.desk_cfg["account_size_usd"], "day_fixed_risk_usd": d["fixed_dollar_risk_usd"],
                             "day_risk_pct_max": d["risk_pct_max"], "day_stop_atr_mult": d["stop_atr_mult"],
                             "iml_min_cushion_pct": d["iml_min_cushion_pct"], "intraday_leverage": d["intraday_leverage"],
                             "swing_risk_pct_max": s["sleeve_risk_pct_max"]}}

    def valid_token(self, given: Optional[str]) -> bool:
        return bool(given) and hmac.compare_digest(given.encode(), self.token.encode())

    # ------------------------------------------------------------ log
    def log(self, body: Dict[str, Any]) -> Dict[str, Any]:
        mode = body.get("mode")
        if mode not in ("day", "swing"):
            raise ActionError(400, "mode must be day or swing")
        ticker = _text(body, "ticker", 10).upper()
        if not TICKER.match(ticker):
            raise ActionError(400, "ticker must be 1-10 characters: letters, digits, '.' or '-'")
        decision = body.get("decision")
        if decision not in self.A.DECISIONS:
            raise ActionError(400, f"decision must be one of {sorted(self.A.DECISIONS)}")
        rules = body.get("rules")
        if rules not in ("followed", "broken"):
            raise ActionError(400, "rules must be followed or broken")
        book = body.get("book", "PAPER")
        if book != self.acfg["journal_book"]:
            raise ActionError(403, "the portal logs PAPER entries only")
        grade = _text(body, "grade", 2)
        if grade and grade not in PORTAL_GRADES:
            raise ActionError(400, "grade must be A, B or C")
        bear = _texts(body, "bear_case", 300, 3)
        if len(bear) != 3 or not all(bear):
            raise ActionError(400, "write all three bear-case bullets")
        broken = [b for b in _texts(body, "broken_rules", 200, 8) if b]
        pnl, r = _num(body, "pnl_usd"), _num(body, "r_multiple")
        if decision != "CLOSED" and (pnl is not None or r is not None):
            raise ActionError(400, "P&L and R belong on a CLOSED entry only")
        with self._jlock:
            try:
                row = self.A.journal_log(self.journal, mode=mode, ticker=ticker, decision=decision,
                                         rules_followed=rules == "followed", broken_rules=broken, bear_case=bear,
                                         setup=_text(body, "setup", 200), grade=grade, book=book, pnl_usd=pnl,
                                         r_multiple=r, note=_text(body, "note", 500))
                rows = self.A.journal_read(self.journal)
            except ValueError as exc:                 # the desk validator's own message (no path, no file content)
                raise ActionError(400, str(exc)) from None
        return {"logged": row["seq"], "sha256": row["sha256"][:12], "ticker": row["ticker"], "decision": row["decision"],
                "book": row["book"], "chain": "VERIFIED", "summary": self.A.journal_summary(rows)}

    # ------------------------------------------------------------ size
    def size(self, body: Dict[str, Any]) -> Dict[str, Any]:
        from src.desk.risk import max_loss
        mode = body.get("mode")
        if mode not in ("day", "swing"):
            raise ActionError(400, "mode must be day or swing")
        account = _num(body, "account", positive=True) or float(self.desk_cfg["account_size_usd"])
        entry = _num(body, "entry", required=True, positive=True)
        atr14 = _num(body, "atr14", positive=True)
        stop = _num(body, "stop", positive=True)
        if stop is not None and stop >= entry:
            raise ActionError(400, "the stop must be below the entry (long only)")
        ticker = _text(body, "ticker", 10).upper()
        out: Dict[str, Any] = {"mode": mode, "ticker": ticker or None, "account_usd": account,
                               "label": "your typed inputs, not saved; DISCRETIONARY_PROCESS_UNTESTED; no order is placed"}
        if mode == "day":
            d = self.desk_cfg["day"]
            if stop is not None:
                atr_eff, basis = (entry - stop) / d["stop_atr_mult"], "custom stop (replaces 0.25 x ATR14)"
            elif atr14 is not None:
                atr_eff, basis = atr14, f"{d['stop_atr_mult']} x ATR14"
            else:
                raise ActionError(400, "enter ATR14 or a stop price")
            open_notional = _num(body, "open_notional") or 0.0
            try:
                z = self.A.size_day(entry, atr_eff, d, account, open_notional=open_notional)
            except ValueError as exc:
                raise ActionError(400, str(exc)) from None
            risk = min(d["fixed_dollar_risk_usd"], d["risk_pct_max"] * account)
            out["day"] = {**z, "stop_basis": basis, "open_notional_usd": open_notional,
                          "buying_power_usd": round(account * d["intraday_leverage"], 2),
                          "iml_min_cushion_pct": d["iml_min_cushion_pct"],
                          "iml_ok": z["shares"] > 0 and z["iml_cushion_pct"] >= d["iml_min_cushion_pct"],
                          "formula": (f"floor(min(${d['fixed_dollar_risk_usd']:.0f}, {d['risk_pct_max'] * 100:.1f}% x ${account:,.0f}) "
                                      f"= ${risk:,.2f} / stop {z['stop_distance']})")}
            return out
        s = self.desk_cfg["swing"]
        fb = self.A.load(ROOT / "configs/arca_desk_fetch_v1_1.json")["share_fallback"]
        if atr14 is None:
            raise ActionError(400, "enter ATR14 (the swing stop is never closer than 1 x ATR14)")
        sma50 = _num(body, "sma50", positive=True)
        line = sma50 if sma50 is not None else stop
        if line is None:
            raise ActionError(400, "enter the 50-DMA or a stop price")
        try:
            z = self.A.size_shares_swing(entry, line, atr14, s, fb, account)
        except ValueError as exc:
            raise ActionError(400, str(exc)) from None
        if sma50 is None:
            z["stop_basis"] = z.get("stop_basis", "").replace("50-DMA", "custom stop line")
        out["shares"] = {**z, "line_basis": "50-DMA" if sma50 is not None else "custom stop line (in place of the 50-DMA)",
                         "max_notional_pct": fb["max_notional_pct_of_account"], "min_stop_atr": fb["min_stop_atr"]}
        fees = self.A.load(self.A.RISK_CONFIG)["fees"]
        budget = s["sleeve_risk_pct_max"] * account
        cents = int(budget)                          # a premium in dollars per share: $budget/100 is the ceiling
        while cents > 0 and max_loss("long_call", 1, premium=cents / 100, fees=fees)["max_loss_usd"] > budget:
            cents -= 1
        opt: Dict[str, Any] = {"budget_usd": round(budget, 2), "max_ask_per_share": cents / 100 if cents else None,
                               "max_contract_cost_usd": round(cents, 2) if cents else None,
                               "rules": {"dte": [s["dte_min"], s["dte_target_max"]], "dte_hard_max": s["dte_hard_max"],
                                         "delta_target": s["delta_target"], "delta_band": s["delta_band"],
                                         "max_spread_pct_of_mid": s["max_spread_pct_of_mid"],
                                         "min_open_interest": s["min_open_interest"], "premium_stop_pct": s["premium_stop_pct"],
                                         "time_exit_dte": s["time_exit_dte"]},
                               "fill_assumption": "bought at the ask, sold at the bid; mid is reference only"}
        ask = _num(body, "call_ask", positive=True)
        if ask is not None:
            one = max_loss("long_call", 1, premium=ask, fees=fees)["max_loss_usd"]
            q = 0
            while q < 1000 and max_loss("long_call", q + 1, premium=ask, fees=fees)["max_loss_usd"] <= budget:
                q += 1
            opt.update(call_ask=ask, contracts=q, r_per_contract_usd=one,
                       status="SIZED" if q else "REJECTED_OVER_BUDGET",
                       premium_stop=round(ask * (1 - s["premium_stop_pct"] / 100), 2))
        out["option"] = opt
        return out
