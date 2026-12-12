"""M2 journal and ledger: integrity, replay, refused transitions, torn tails, kill and concurrency drills. Synthetic."""
import json
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from src.paper_execution import ledger
from src.paper_execution.journal import Journal, JournalCorrupt, JournalTornTail, replay

ROOT = Path(__file__).resolve().parents[1]


def submit(oid, side, qty, kind="MARKET", price=None, reduce_only=False, account="a"):
    return {"type": "ORDER_SUBMITTED", "account": account, "order_id": oid, "symbol": "MGC", "side": side,
            "quantity": qty, "kind": kind, "price_ticks": price, "reduce_only": reduce_only, "tick_value_cents": 100}


def fill(oid, fid, qty, price, fee=192):
    return {"type": "FILL", "order_id": oid, "fill_id": fid, "quantity": qty, "price_ticks": price, "fee_cents": fee}


@pytest.fixture
def journal(tmp_path):
    j = Journal(tmp_path / "paper.jsonl")
    j.append("open-a", {"type": "ACCOUNT_OPENED", "account": "a", "starting_balance_cents": 5_000_000}, at_ms=1)
    return j


def lines(j):
    return j.path.read_bytes().count(b"\n")


def test_lifecycle_fifo_pnl_and_replay(journal):
    events = [submit("o1", 1, 3), {"type": "ORDER_ACKED", "order_id": "o1"}, fill("o1", "f1", 3, 40000, 288),
              submit("o2", 1, 2), fill("o2", "f2", 2, 40010, 192),
              submit("o3", -1, 6), fill("o3", "f3", 6, 40020, 576)]            # closes 5 FIFO, flips short 1
    for i, e in enumerate(events, start=2):
        journal.append(f"e{i}", e, at_ms=i)
    s = journal.state()
    acct = s["accounts"]["a"]
    assert acct["realized_cents"] == (3 * 20 + 2 * 10) * 100                  # FIFO: 3 lots at +20, 2 at +10 ticks
    assert acct["fees_cents"] == 288 + 192 + 576
    assert ledger.position(s, "a", "MGC") == -1
    assert ledger.cash_cents(s, "a") == 5_000_000 + 8_000 - 1_056
    assert s == replay(journal.path) == Journal(journal.path).state()        # recovery is a replay


@pytest.mark.parametrize("event", [
    fill("missing", "f9", 1, 40000),                                          # unknown order
    {"type": "ORDER_ACKED", "order_id": "missing"},
    {"type": "NOT_A_TYPE"},
    submit("o1", 1, 0),                                                       # zero quantity
    submit("o1", 2, 1),                                                       # bad side
    submit("o1", 1, 1, kind="LIMIT"),                                         # limit without a price
    submit("o1", -1, 1, reduce_only=True),                                    # reduce-only with nothing held
    submit("o1", 1, 1, account="nobody"),
])
def test_invalid_transitions_are_refused_and_never_written(journal, event):
    before = journal.path.read_bytes()
    with pytest.raises(ledger.LedgerError):
        journal.append("bad", event, at_ms=5)
    assert journal.path.read_bytes() == before


def test_order_state_machine_and_duplicates(journal):
    journal.append("s1", submit("o1", 1, 2), at_ms=2)
    journal.append("f1", fill("o1", "fa", 1, 40000), at_ms=3)
    for event in (fill("o1", "fa", 1, 40000), fill("o1", "fb", 2, 40000)):     # duplicate fill id; overfill
        with pytest.raises(ledger.LedgerError):
            journal.append("x", event, at_ms=4)
    journal.append("f2", fill("o1", "fb", 1, 40001), at_ms=4)
    for event in ({"type": "ORDER_CANCELLED", "order_id": "o1"}, {"type": "ORDER_ACKED", "order_id": "o1"}):
        with pytest.raises(ledger.LedgerError):                                 # o1 is FILLED
            journal.append("y", event, at_ms=5)
    with pytest.raises(ledger.LedgerError):                                     # reduce-only may not enlarge a long
        journal.append("z", submit("o2", 1, 1, reduce_only=True), at_ms=5)
    with pytest.raises(ledger.LedgerError):                                     # time may not go backwards
        journal.append("t", submit("o2", -1, 1, reduce_only=True), at_ms=3)


def test_halt_latches_and_only_reduce_only_orders_pass(journal):
    journal.append("s1", submit("o1", 1, 2), at_ms=2)
    journal.append("f1", fill("o1", "fa", 2, 40000), at_ms=3)
    journal.append("h1", {"type": "HALTED", "account": "a", "reason": "reconciliation mismatch"}, at_ms=4)
    with pytest.raises(ledger.LedgerError, match="halted"):
        journal.append("s2", submit("o2", 1, 1), at_ms=5)
    journal.append("s3", submit("o3", -1, 2, reduce_only=True), at_ms=5)        # flattening is still allowed
    journal.append("f3", fill("o3", "fc", 2, 39990), at_ms=6)
    s = journal.state()
    assert ledger.position(s, "a", "MGC") == 0 and s["accounts"]["a"]["halted"]


def test_idempotent_retry_and_conflicting_reuse(journal):
    seq = journal.append("s1", submit("o1", 1, 1), at_ms=2)
    count = lines(journal)
    assert journal.append("s1", submit("o1", 1, 1), at_ms=2) == seq and lines(journal) == count
    with pytest.raises(ledger.LedgerError, match="already used"):
        journal.append("s1", submit("o1", 1, 2), at_ms=2)


@pytest.mark.parametrize("tamper", ["edit", "delete", "swap", "forge"])
def test_tampering_is_detected(journal, tamper):
    for i in range(2, 6):
        journal.append(f"o{i}", {"type": "ACCOUNT_OPENED", "account": f"a{i}", "starting_balance_cents": i}, at_ms=i)
    rows = journal.path.read_bytes().splitlines(keepends=True)
    if tamper == "edit":
        rows[2] = rows[2].replace(b'"starting_balance_cents":3', b'"starting_balance_cents":4')
    elif tamper == "delete":
        del rows[2]
    elif tamper == "swap":
        rows[2], rows[3] = rows[3], rows[2]
    else:
        row = json.loads(rows[-1])
        row.update(seq=row["seq"] + 1, event_id="forged", previous="f" * 64)
        rows.append((json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n").encode())
    journal.path.write_bytes(b"".join(rows))
    with pytest.raises(JournalCorrupt):
        Journal(journal.path).state()


def test_torn_tail_fails_closed_until_quarantined(journal):
    journal.append("s1", submit("o1", 1, 1), at_ms=2)
    with open(journal.path, "ab") as f:
        f.write(b'{"seq":3,"event_id":"half')                                  # a crash mid-write
    torn = journal.path.read_bytes()
    with pytest.raises(JournalTornTail):
        Journal(journal.path).state()
    with pytest.raises(JournalTornTail):
        Journal(journal.path).append("s2", submit("o2", 1, 1), at_ms=3)
    assert journal.path.read_bytes() == torn                                   # nothing appended
    recovered = Journal(journal.path)
    side = recovered.quarantine_torn_tail()
    assert side.read_bytes() == b'{"seq":3,"event_id":"half'
    assert recovered.append("s2", submit("o2", 1, 1), at_ms=3) == 3


WRITER = textwrap.dedent("""
    import sys
    sys.path.insert(0, sys.argv[1])
    from pathlib import Path
    from src.paper_execution.journal import Journal
    j = Journal(Path(sys.argv[2]))
    for i in range(int(sys.argv[4])):
        seq = j.append(f"{sys.argv[3]}-{i}", {"type": "ACCOUNT_OPENED", "account": f"{sys.argv[3]}-{i}",
                       "starting_balance_cents": i}, at_ms=0)
        print(seq, flush=True)
""")


def test_killed_writer_loses_no_acknowledged_event(tmp_path):
    path = tmp_path / "paper.jsonl"
    proc = subprocess.Popen([sys.executable, "-c", WRITER, str(ROOT), str(path), "k", "100000"],
                            stdout=subprocess.PIPE, text=True)
    acknowledged = [int(proc.stdout.readline()) for _ in range(200)]           # each printed only after fsync
    os.kill(proc.pid, signal.SIGKILL)
    proc.wait()
    acknowledged += [int(x) for x in proc.stdout.read().split()]
    journal = Journal(path)
    try:
        rows = journal.rows()
    except JournalTornTail:
        journal.quarantine_torn_tail()                                          # explicit recovery, then verify
        rows = journal.rows()
    assert max(acknowledged) <= len(rows)                                      # every acknowledged event survived
    assert [r["seq"] for r in rows] == list(range(1, len(rows) + 1))


def test_concurrent_writers_keep_one_chain(tmp_path):
    path = tmp_path / "paper.jsonl"
    procs = [subprocess.Popen([sys.executable, "-c", WRITER, str(ROOT), str(path), f"w{w}", "30"],
                              stdout=subprocess.DEVNULL) for w in range(3)]
    assert all(p.wait(timeout=120) == 0 for p in procs)
    rows = Journal(path).rows()                                                 # raises if the chain forked
    assert len(rows) == 90 and len({r["event_id"] for r in rows}) == 90
