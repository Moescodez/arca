"""M5 failure and recovery drills: no double order, no lost fill, every mismatch halts, recovery by identity."""
import errno
from datetime import datetime

import pytest

from src.paper_execution import drill
from src.paper_execution import journal as journal_module
from src.paper_execution import ledger
from src.paper_execution import topstep_rules as tr
from src.paper_execution.controller import AccountController, Signal
from src.paper_execution.fake_adapter import Bar, FakeVenue
from src.paper_execution.journal import Journal, JournalTornTail

CT = tr.CT
CAL = tr.Calendar("synthetic test calendar")


def at(hh, mm, d=2):
    return int(datetime(2026, 11, d, hh, mm, tzinfo=CT).timestamp() * 1000)


def bar(hh, mm, o, h, low, c):
    return Bar(at(hh, mm), o, h, low, c)


def sig(i="s1"):
    return Signal(i, "MGC", 1, 40000, 39990, 2)


@pytest.fixture
def rig(tmp_path):
    def build(journal=None, venue=None):
        journal = journal or Journal(tmp_path / "paper.jsonl")
        venue = venue or FakeVenue(slip_ticks=1)
        return AccountController("c50", tr.account("COMBINE", "50K"), journal, venue, CAL, [],
                                 kill_path=tmp_path / "KILL"), venue, journal
    return build


def fills(journal):
    return set(journal.state()["fills"])


def halted(journal):
    return journal.state()["accounts"]["c50"]["halt_reason"]


def test_lost_acknowledgement_never_creates_a_second_order(rig):
    ctl, venue, journal = rig()
    venue.lose_next_ack()
    assert ctl.propose(sig(), at_ms=at(10, 0)).reasons == ("SUBMIT_UNCONFIRMED",)
    again = ctl.propose(sig(), at_ms=at(10, 1))                        # the engine retries the same signal
    assert again.reasons == ("ALREADY_SUBMITTED",) and list(venue.brackets) == ["c50:s1"]


def test_crash_between_poll_and_journal_loses_nothing(rig):
    ctl, venue, journal = rig()
    ctl.propose(sig(), at_ms=at(10, 0))
    venue.on_bar(bar(10, 1, 40000, 40002, 39999, 40001))
    venue.poll()                                                       # delivered, then the engine dies before writing
    restarted, _, _ = rig(journal, venue)
    restarted.after_bar(bar(10, 1, 40000, 40002, 39999, 40001), "MGC")
    assert fills(journal) == {"c50:s1#fill"} and restarted.client.reconcile()[0]


def test_redelivery_is_idempotent_but_a_duplicate_fill_halts(rig):
    ctl, venue, journal = rig()
    ctl.propose(sig(), at_ms=at(10, 0))
    venue.on_bar(bar(10, 1, 40000, 40002, 39999, 40001))
    ctl.after_bar(bar(10, 1, 40000, 40002, 39999, 40001), "MGC")
    rows = len(journal.rows())
    assert venue.poll(after=0) and ctl.client.sync() == 0 and len(journal.rows()) == rows   # redelivery: no-op
    duplicate = next(e for _, e in venue.events if e["type"] == "FILL")
    venue.events.append((at(10, 2), dict(duplicate)))                  # same fill id under a new venue sequence
    assert "JOURNAL_REJECTED_VENUE_EVENT" in ctl.after_bar(bar(10, 2, 40001, 40002, 40000, 40001), "MGC")
    assert halted(journal) == "JOURNAL_REJECTED_VENUE_EVENT" and len(fills(journal)) == 1


def test_out_of_order_fill_halts(rig):
    ctl, venue, journal = rig()
    venue.events.append((at(10, 0), {"type": "FILL", "order_id": "c50:early", "fill_id": "early#fill", "quantity": 1,
                                     "price_ticks": 40000, "fee_cents": 96}))   # fill before its order exists
    assert "JOURNAL_REJECTED_VENUE_EVENT" in ctl.after_bar(bar(10, 0, 40000, 40001, 39999, 40000), "MGC")
    assert halted(journal) == "JOURNAL_REJECTED_VENUE_EVENT"


def test_cancel_fill_race_falls_back_to_flatten(rig, monkeypatch):
    ctl, venue, journal = rig()
    ctl.propose(Signal("s1", "MGC", 1, 40000, 39990, 2, eligible_bars=3), at_ms=at(15, 5))
    real_cancel = venue.cancel

    def racing_cancel(cid, *, at_ms):                                   # the entry fills just before our cancel lands
        venue.on_bar(bar(15, 7, 40000, 40002, 39999, 40001))
        return real_cancel(cid, at_ms=at_ms)

    monkeypatch.setattr(venue, "cancel", racing_cancel)
    assert "FLATTEN_DEADLINE" in ctl.after_bar(bar(15, 7, 40000, 40002, 39999, 40001), "MGC")
    assert venue.brackets["c50:s1"]["flatten"]                          # filled, so flattened instead of cancelled
    monkeypatch.setattr(venue, "cancel", real_cancel)
    venue.on_bar(bar(15, 8, 40001, 40002, 40000, 40001))
    ctl.after_bar(bar(15, 8, 40001, 40002, 40000, 40001), "MGC")
    assert ledger.position(journal.state(), "c50", "MGC") == 0 and ctl.client.reconcile()[0]


def test_restart_while_the_venue_kept_trading(rig):
    ctl, venue, journal = rig()
    ctl.propose(sig(), at_ms=at(10, 0))
    del ctl                                                             # the engine is down ...
    venue.on_bar(bar(10, 1, 40000, 40002, 39999, 40001))                # ... while the entry fills
    venue.on_bar(bar(10, 2, 40015, 40030, 40014, 40025))                # ... and the target trades through
    restarted, _, _ = rig(journal, venue)
    restarted.after_bar(bar(10, 3, 40025, 40026, 40024, 40025), "MGC")
    state = journal.state()
    assert restarted.client.reconcile()[0] and ledger.position(state, "c50", "MGC") == 0
    assert state["accounts"]["c50"]["realized_cents"] == (40020 - 40000) * 100 * 7


def test_torn_journal_fails_closed_and_the_torn_event_is_refetched(rig):
    ctl, venue, journal = rig()
    ctl.propose(sig(), at_ms=at(10, 0))
    venue.on_bar(bar(10, 1, 40000, 40002, 39999, 40001))
    with open(journal.path, "ab") as f:
        f.write(b'{"seq":99,"event_id":"venue-3","event":{"type":"FI')    # the fill's line, cut off by a crash
    with pytest.raises(JournalTornTail):
        ctl.after_bar(bar(10, 1, 40000, 40002, 39999, 40001), "MGC")
    Journal(journal.path).quarantine_torn_tail()
    recovered, _, recovered_journal = rig(Journal(journal.path), venue)
    recovered.after_bar(bar(10, 1, 40000, 40002, 39999, 40001), "MGC")
    assert fills(recovered_journal) == {"c50:s1#fill"} and recovered.client.reconcile()[0]


def test_disk_full_and_short_write_lose_nothing(rig, monkeypatch):
    ctl, venue, journal = rig()
    ctl.propose(sig(), at_ms=at(10, 0))
    venue.on_bar(bar(10, 1, 40000, 40002, 39999, 40001))
    before = journal.path.read_bytes()
    real_write = journal_module.os.write

    def full(fd, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(journal_module.os, "write", full)
    with pytest.raises(OSError):
        ctl.after_bar(bar(10, 1, 40000, 40002, 39999, 40001), "MGC")
    assert journal.path.read_bytes() == before                         # nothing half-written

    def short(fd, data):
        return real_write(fd, data[: len(data) // 2])

    monkeypatch.setattr(journal_module.os, "write", short)
    with pytest.raises(OSError, match="short write"):
        ctl.after_bar(bar(10, 1, 40000, 40002, 39999, 40001), "MGC")
    monkeypatch.setattr(journal_module.os, "write", real_write)        # space is back
    with pytest.raises(JournalTornTail):
        Journal(journal.path).rows()
    Journal(journal.path).quarantine_torn_tail()
    recovered, _, recovered_journal = rig(Journal(journal.path), venue)
    recovered.after_bar(bar(10, 1, 40000, 40002, 39999, 40001), "MGC")
    assert fills(recovered_journal) == {"c50:s1#fill"} and recovered.client.reconcile()[0]


def test_clock_skew_is_refused_without_writing(rig):
    ctl, venue, journal = rig()
    ctl.propose(sig(), at_ms=at(10, 5))
    rows = len(journal.rows())
    assert ctl.propose(sig("s2"), at_ms=at(10, 0)).reasons[0].startswith("CLOCK_SKEW")
    assert ctl.after_bar(bar(10, 1, 40000, 40002, 39999, 40001), "MGC") == ["CLOCK_SKEW"]
    assert len(journal.rows()) == rows


@pytest.mark.parametrize("seed", [11, 23, 37])
def test_sigkill_drill_keeps_the_gate(tmp_path, seed):
    venue, journal_path, kill_path, stats = drill.run(tmp_path, seed, days=1)   # about 15 s and 15 restarts each
    result = drill.verify(venue, journal_path, kill_path)
    assert stats["restarts"] > 0 and stats["killed_after_venue_before_reply"] > 0 and stats["killed_before_venue"] > 0
    assert result["reconciled"], result["detail"]
    assert result["lost_fills"] == [] and result["phantom_fills"] == []
    assert result["double_orders"] == 0 and result["client_id_conflicts"] == 0
    assert result["halt_reason"] not in ("RECONCILIATION_MISMATCH", "JOURNAL_REJECTED_VENUE_EVENT", "CLIENT_ID_CONFLICT")
    assert result["position"] == 0 and result["fills"] > 0
