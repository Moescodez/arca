"""ARCA OPTIONS operations: calendar-timed marks, grades, exit/outcome rules, rules v2 90-day minimum, weekly scan gate."""
from datetime import datetime, timezone

import pytest

from src.research import arca_options_ops as O
from src.research import arca_options_scan as S
from tests.test_arca_options_scan import OPEN, chain_for, contract, scan, series

UTC = timezone.utc


def et(y, m, d, hh, mm):
    return datetime(y, m, d, hh, mm, tzinfo=O.ET).astimezone(UTC)


@pytest.fixture(scope="module")
def cal():
    if not O.CALENDAR.exists():
        pytest.skip("C1 forward CALENDAR.json not present (reports/ is gitignored)")
    return O.load_calendar()


def test_bound_calendar_mark_times_including_thanksgiving_early_close(cal):
    assert O.mark_time_et(datetime(2026, 11, 24).date(), cal).strftime("%H:%M") == "15:30"
    assert O.mark_time_et(datetime(2026, 11, 26).date(), cal) is None                    # Thanksgiving: closed
    assert O.close_et(datetime(2026, 11, 27).date(), cal).strftime("%H:%M") == "13:00"    # early close (12:00 CT)
    assert O.mark_time_et(datetime(2026, 11, 27).date(), cal).strftime("%H:%M") == "12:30"
    assert O.mark_due(et(2026, 11, 27, 12, 35), cal)["due"] and O.mark_due(et(2026, 11, 27, 12, 35), cal)["early_close"]
    assert not O.mark_due(et(2026, 11, 27, 15, 30), cal)["due"]                          # 15:30 is after that day's close
    assert not O.mark_due(et(2026, 11, 24, 15, 0), cal)["due"] and O.mark_due(et(2026, 11, 24, 15, 31), cal)["due"]
    assert not O.mark_due(et(2026, 11, 24, 16, 0), cal)["due"]
    assert not O.mark_due(et(2026, 11, 28, 12, 30), cal)["due"]                          # Saturday


def test_rules_v2_drops_tactical_and_refuses_short_expiries(tmp_path):
    spy, up = series(500, 0.0002), series(100, 0.0015)
    result = S.run_scan(["SPY", "UP"], now=OPEN, history_fn=lambda t: {"SPY": spy, "UP": up}[t], rate_fn=lambda: (0.04, "t"),
                        earnings_fn=lambda t: None, chain_fn=lambda t, **k: chain_for(float(up.iloc[-1])),
                        horizons=S.HORIZONS_V2, rules_version=S.RULES_VERSION_V2)
    assert set(result["tickers"]["UP"]["ideas"]) == {"swing", "long_term"} and result["rules_version"] == S.RULES_VERSION_V2
    for row in result["tickers"].values():
        for i in row["ideas"].values():
            if i.get("pricing", {}).get("status") == "PRICED":
                i["verdict"] = "CONDITIONAL"
    written = S.journal_qualified(result, path=tmp_path / "ideas.jsonl")
    assert written and all(w["idea"]["days_to_expiration"] >= 90 and w["rules_version"] == S.RULES_VERSION_V2 for w in written)
    result["tickers"]["UP"]["ideas"]["swing"]["days_to_expiration"] = 45
    with pytest.raises(ValueError, match="90"):
        S.journal_qualified(result, path=tmp_path / "other.jsonl")


def _legacy_idea(tmp_path):
    """A v1 CONDITIONAL idea like the 2026-11-16 tactical rows: expiry 2026-12-18 (time exit on 11-27)."""
    spy, up = series(500, 0.0002), series(100, 0.0015)
    now = datetime(2026, 11, 16, 16, 7, tzinfo=UTC)
    spot = float(up.iloc[-1])
    rows = [contract(k, "call", 32, round(max(spot - k, 0) + 2, 2), round(max(spot - k, 0) + 2.1, 2), now=now)
            for k in range(int(spot * 0.8) // 5 * 5, int(spot * 1.25), 5)]
    result = scan({"SPY": spy, "UP": up}, chain={"provider_status": "OK", "contracts": rows}, now=now)
    idea = result["tickers"]["UP"]["ideas"]["tactical"]
    idea["verdict"] = "CONDITIONAL"
    for h in ("swing", "long_term"):
        result["tickers"]["UP"]["ideas"][h]["verdict"] = "NO_CONTRACTS"
    path = tmp_path / "ideas.jsonl"
    S.journal_published({"ticker": "NVDA", "published_at": "2026-11-13T21:32:07+00:00", "verdict": "NO_TRADE", "reason": "t"}, path=path)
    (row,) = S.journal_qualified(result, path=path)
    return row, path, up, rows


def test_marks_legacy_idea_provisional_and_exits_on_early_close(tmp_path, cal):
    row, ideas, up, rows = _legacy_idea(tmp_path)
    assert row["idea"]["expiration"] == "2026-12-18" and row["rules_version"] == S.RULES_VERSION
    marks = tmp_path / "marks.jsonl"
    hist = lambda t: up                                     # noqa: E731
    chain = lambda t, **k: {"provider_status": "OK", "contracts": rows}  # noqa: E731
    day1 = O.mark_ideas(et(2026, 11, 24, 15, 31), cal=cal, chain_fn=chain, history_fn=hist, ideas_path=ideas, marks_path=marks)
    (m,) = day1
    assert m["event"] == "MARK" and m["grade"] == "PROVISIONAL_YAHOO" and m["decision"]["status"] == "HOLD"
    assert {"bid", "ask", "fetched_at", "quote_time", "gate"} <= set(m["legs"]["long"]) and m["legs"]["long"]["quote_time"] is None
    assert m["underlying_last_final_close"]["date"] < "2026-11-24"
    with pytest.raises(ValueError, match="already marked"):
        O.mark_ideas(et(2026, 11, 24, 15, 40), cal=cal, chain_fn=chain, history_fn=hist, ideas_path=ideas, marks_path=marks)
    with pytest.raises(ValueError, match="not mark time"):
        O.mark_ideas(et(2026, 11, 27, 15, 30), cal=cal, chain_fn=chain, history_fn=hist, ideas_path=ideas, marks_path=marks)
    day2 = O.mark_ideas(et(2026, 11, 27, 12, 31), cal=cal, chain_fn=chain, history_fn=hist, ideas_path=ideas, marks_path=marks)
    mark, out = day2
    assert mark["decision"] == {"rule": "time", "status": "EXIT"} and mark["early_close"]
    assert out["event"] == "OUTCOME" and out["grade"] == "PROVISIONAL_YAHOO" and out["counts_as_verified_prediction"] is False
    assert out["r_multiple"] == S.outcome(row, mark["exit_value_long_bid_minus_short_ask"])["r_multiple"]
    assert O.open_ideas(ideas, marks) == [] and S.verify_journal(marks)["status"] == "ok"
    st = O.status(et(2026, 11, 27, 12, 40), cal, ideas, marks)
    assert st["outcomes"] == 1 and st["verified_outcomes"] == 0 and st["provisional_outcomes"] == 1


def test_exit_without_gated_quote_waits_for_next_session(tmp_path, cal):
    row, ideas, up, rows = _legacy_idea(tmp_path)
    marks = tmp_path / "marks.jsonl"
    broken = [dict(r, bid=None) for r in rows]
    O.mark_ideas(et(2026, 11, 27, 12, 31), cal=cal, chain_fn=lambda t, **k: {"contracts": broken}, history_fn=lambda t: up,
                 ideas_path=ideas, marks_path=marks)
    assert O._rows(marks)[-1]["decision"]["status"] == "EXIT_PENDING_QUOTE"
    m, out = O.mark_ideas(et(2026, 11, 30, 15, 31), cal=cal, chain_fn=lambda t, **k: {"contracts": rows}, history_fn=lambda t: up,
                          ideas_path=ideas, marks_path=marks)
    assert m["decision"]["status"] == "EXIT" and out["exit_rule"] == "time"


def test_weekly_scan_gate(tmp_path, cal):
    ideas = tmp_path / "ideas.jsonl"
    assert O.scan_due(et(2026, 11, 23, 10, 31), cal, ideas)["due"]          # Monday after 10:30 ET
    assert not O.scan_due(et(2026, 11, 23, 10, 0), cal, ideas)["due"]
    assert not O.scan_due(et(2026, 11, 24, 11, 0), cal, ideas)["due"]       # Tuesday
    S._append({"rules_version": S.RULES_VERSION_V2, "published_at": "2026-11-23T15:31:00+00:00", "kind": "CONDITIONAL"}, ideas)
    assert "already journaled" in O.scan_due(et(2026, 11, 23, 11, 0), cal, ideas)["reason"]
