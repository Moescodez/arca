"""Process-kill drill for the offline paper engine (M5). Offline and synthetic: no network, broker or market data.

The venue lives in the parent process, because it is external to the engine. The engine (one AccountController with
its journal) runs in a child process and reaches the venue through a pipe. The parent SIGKILLs the child at random:

- before a request reaches the venue (the request is lost);
- after the venue acted but before the reply (the engine never learns the outcome);
- at a random instant while the child works between requests, possibly mid-journal-write.

After each kill the parent restarts the child on the same journal and re-sends the current bar; a torn journal tail is
quarantined first, as an operator would. `verify` then checks the M5 gate on the final state.
"""
from __future__ import annotations

import multiprocessing as mp
import random
import threading
from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from src.paper_execution import ledger
from src.paper_execution import topstep_rules as tr
from src.paper_execution.controller import AccountController, Signal
from src.paper_execution.fake_adapter import Bar, FakeVenue
from src.paper_execution.journal import Journal, JournalTornTail

ACCOUNT = "drill"
CALENDAR = tr.Calendar("synthetic drill calendar")
MAX_RESTARTS_PER_BAR = 12


class VenueProxy:
    """The child's view of the parent's venue. Every call can be lost when the child is killed."""

    def __init__(self, conn):
        self.conn = conn

    def _call(self, method, *args, **kwargs):
        self.conn.send(("call", method, args, kwargs))
        kind, value = self.conn.recv()
        if kind == "error":
            raise value
        return value

    def submit(self, req, *, at_ms):
        return self._call("submit", req, at_ms=at_ms)

    def cancel(self, client_id, *, at_ms):
        return self._call("cancel", client_id, at_ms=at_ms)

    def request_flatten(self, client_id):
        return self._call("request_flatten", client_id)

    def poll(self, after=None):
        return self._call("poll", after)

    def snapshot(self):
        return self._call("snapshot")

    @property
    def brackets(self):
        return self._call("brackets_view")


def controller(journal: Journal, venue, kill_path: Path) -> AccountController:
    return AccountController(ACCOUNT, tr.account("COMBINE", "50K"), journal, venue, CALENDAR, [], kill_path=kill_path)


def engine_main(conn, journal_path: str, kill_path: str) -> None:
    ctl = controller(Journal(Path(journal_path)), VenueProxy(conn), Path(kill_path))
    while True:
        message = conn.recv()
        if message[0] == "stop":
            conn.send(("stopped",))
            return
        _, bar, sig, eod = message
        ctl.after_bar(bar, "MGC")
        if sig is not None:
            ctl.propose(sig, at_ms=bar.open_ms)
        if eod is not None:
            ctl.close_day(eod, at_ms=bar.open_ms)
        conn.send(("done",))


def scenario(rng: random.Random, days: int) -> list[tuple[Bar, Signal | None, date | None]]:
    """Ten-minute synthetic MGC bars with occasional gaps, signals at random bars, and an end-of-day step."""
    script, price = [], 40000
    day = date(2026, 11, 2)
    for _ in range(days):
        minutes = list(range(8 * 60 + 30, 15 * 60, 10)) + [15 * 60 + 7, 15 * 60 + 8, 15 * 60 + 11]
        for i, minute in enumerate(minutes):
            moment = datetime(day.year, day.month, day.day, minute // 60, minute % 60, tzinfo=tr.CT)
            jump = rng.choice((0, 0, 0, 0, rng.randint(-30, 30)))
            o = price + jump
            c = o + rng.randint(-12, 12)
            bar = Bar(int(moment.timestamp() * 1000), o, max(o, c) + rng.randint(0, 8), min(o, c) - rng.randint(0, 8), c)
            price = c
            sig = None
            if minute < 15 * 60 and rng.random() < 0.35:
                side = rng.choice((1, -1))
                sig = Signal(f"{day.isoformat()}-{i}", "MGC", side, c, c - side * rng.randint(6, 14), 2, eligible_bars=2)
            script.append((bar, sig, day if minute == 15 * 60 + 11 else None))
        day += timedelta(days=1)
    return script


def _execute(venue: FakeVenue, method: str, args, kwargs):
    try:
        if method == "brackets_view":
            return ("ok", {cid: {"request": b["request"], "state": b["state"], "flatten": b["flatten"]}
                           for cid, b in venue.brackets.items()})
        return ("ok", getattr(venue, method)(*args, **kwargs))
    except Exception as exc:                                     # Disconnected, ValueError: returned to the engine
        return ("error", exc)


def run(workdir: Path, seed: int, *, days: int = 3, kill_rate: float = 0.06, timer_kill_rate: float = 0.05):
    """Run the scenario under random kills. Returns (venue, journal path, kill path, stats)."""
    rng, stats = random.Random(seed), Counter()
    ctx = mp.get_context("spawn")
    venue = FakeVenue(slip_ticks=1)
    journal_path, kill_path = workdir / "drill.jsonl", workdir / "KILL"

    def spawn():
        parent_end, child_end = ctx.Pipe()
        proc = ctx.Process(target=engine_main, args=(child_end, str(journal_path), str(kill_path)), daemon=True)
        proc.start()
        child_end.close()
        return proc, parent_end

    class Killed(Exception):
        pass

    proc, conn = spawn()
    for bar, sig, eod in scenario(rng, days):
        venue.on_bar(bar)
        restarts = 0
        while True:
            try:
                conn.send(("bar", bar, sig, eod))
                while True:
                    message = conn.recv()
                    if message[0] == "done":
                        break
                    _, method, args, kwargs = message
                    if rng.random() < kill_rate / 2:
                        stats["killed_before_venue"] += 1
                        raise Killed
                    reply = _execute(venue, method, args, kwargs)
                    if rng.random() < kill_rate / 2:
                        stats["killed_after_venue_before_reply"] += 1
                        raise Killed
                    conn.send(reply)
                    if rng.random() < timer_kill_rate:
                        stats["timer_kills_armed"] += 1
                        threading.Timer(rng.uniform(0, 0.004), proc.kill).start()
                break
            except (Killed, EOFError, BrokenPipeError, ConnectionResetError, OSError):
                proc.kill()
                proc.join(timeout=10)
                conn.close()
                stats["restarts"] += 1
                restarts += 1
                if restarts > MAX_RESTARTS_PER_BAR:
                    raise RuntimeError(f"engine cannot get past bar {bar} (exit code {proc.exitcode})")
                try:
                    Journal(journal_path).rows()
                except JournalTornTail:
                    Journal(journal_path).quarantine_torn_tail()  # the operator's explicit recovery step
                    stats["torn_tails_quarantined"] += 1
                proc, conn = spawn()
    try:
        conn.send(("stop",))
        conn.recv()
    except (EOFError, BrokenPipeError, OSError):
        pass
    proc.join(timeout=10)
    return venue, journal_path, kill_path, stats


def verify(venue: FakeVenue, journal_path: Path, kill_path: Path) -> dict:
    """The M5 gate on the final state: recovery by identity, no double order, no lost fill, no false halt."""
    journal = Journal(journal_path)
    ctl = controller(journal, venue, kill_path)
    ctl.client.sync()
    reconciled, detail = ctl.client.reconcile()
    state = journal.state()
    venue_fills = {e["fill_id"] for _, e in venue.events if e["type"] == "FILL"}
    entries = [cid for cid in venue.brackets]
    acct = state["accounts"][ACCOUNT]
    return {
        "reconciled": reconciled,
        "lost_fills": sorted(venue_fills - set(state["fills"])),
        "phantom_fills": sorted(set(state["fills"]) - venue_fills),
        "double_orders": len(entries) - len(set(entries)),
        "client_id_conflicts": sum(1 for e in acct.get("risk_events", []) if e["rule"] == "CLIENT_ID_CONFLICT"),
        "halt_reason": acct["halt_reason"],
        "position": ledger.position(state, ACCOUNT, "MGC"),
        "fills": len(venue_fills),
        "orders": len(entries),
        "journal_rows": len(journal.rows()),
        "detail": None if reconciled else detail,
    }
