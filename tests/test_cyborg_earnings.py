"""Step 3 of CYBORG-LEADER-v1: earnings tags from made-up filings. No network."""
import json
from datetime import date, datetime, timezone

import pytest

from src.cyborg import earnings as E, rules

CFG = rules.load()


def block(rows, prefix="0001"):
    """rows: (form, items, acceptance text, filing date)."""
    return {"form": [r[0] for r in rows], "items": [r[1] for r in rows], "acceptanceDateTime": [r[2] for r in rows],
            "filingDate": [r[3] for r in rows], "accessionNumber": [f"{prefix}-{i:04d}" for i in range(len(rows))]}


QUARTERS = block([("8-K", "2.02,9.01", "2026-11-18T21:20:05.000Z", "2026-11-18"),      # 16:20 ET, after the close
                  ("8-K", "5.02", "2026-10-01T12:00:00.000Z", "2026-10-01"),
                  ("8-K/A", "2.02", "2026-09-01T12:00:00.000Z", "2026-09-01"),
                  ("10-Q", "", "2026-08-27T20:00:00.000Z", "2026-08-27"),
                  ("8-K", "2.02, 9.01", "2026-08-26T20:21:00.000Z", "2026-08-26"),
                  ("8-K", "2.02", "2026-05-27T20:21:00.000Z", "2026-05-27"),
                  ("8-K", "2.02", "2026-02-25T21:21:00.000Z", "2026-02-25"),
                  ("8-K", "2.02", "2025-11-19T21:21:00.000Z", "2025-11-19")])


def test_only_8k_item_202_filings_count_and_times_are_read_as_utc():
    acc = E.item202_acceptances([QUARTERS])
    assert [a.date().isoformat() for a in acc] == ["2025-11-19", "2026-02-25", "2026-05-27", "2026-08-26", "2026-11-18"]
    assert (acc[-1].hour, acc[-1].minute) == (16, 20)
    odd = block([("8-K", "2.02", "", "2026-11-18"), ("8-K", "2.02", "not a time", ""), ("8-K", "2.02", "2026-11-18T21:20:05.000Z", "2026-11-18")])
    odd["accessionNumber"] = ["a", "b", "a"]
    got = E.item202_acceptances([odd])
    assert len(got) == 1 and (got[0].hour, got[0].minute) == (17, 30)      # no time: 17:30 ET on the filing date


@pytest.mark.parametrize("when,want", [("2026-11-18T16:20:00-05:00", date(2026, 11, 19)),     # after the close: next session
                                       ("2026-11-18T07:00:00-05:00", date(2026, 11, 18)),     # before the open: same session
                                       ("2026-11-18T15:59:00-05:00", date(2026, 11, 18)),
                                       ("2026-11-27T13:05:00-05:00", date(2026, 11, 30)),     # early close at 13:00
                                       ("2026-11-26T10:00:00-05:00", date(2026, 11, 27)),     # holiday
                                       ("2026-12-05T10:00:00-05:00", date(2026, 12, 7))])     # Saturday
def test_reaction_session(when, want):
    assert E.reaction_session(datetime.fromisoformat(when), CFG) == want


def test_post_earnings_tag_covers_sessions_one_to_fifteen_after_the_reaction_day():
    acc = E.item202_acceptances([QUARTERS])               # reaction day 2026-11-19
    by = {d: E.tags(acc, d, CFG) for d in rules.sessions(date(2026, 11, 18), date(2026, 12, 14), CFG)}
    assert by[date(2026, 11, 18)]["last_release"] == "2026-08-26" and not by[date(2026, 11, 18)]["post_earnings"]
    assert by[date(2026, 11, 19)]["reaction_day"] and not by[date(2026, 11, 19)]["post_earnings"]
    assert by[date(2026, 11, 20)]["post_earnings"] and by[date(2026, 11, 20)]["sessions_since_reaction"] == 1
    assert by[date(2026, 12, 11)]["post_earnings"] and by[date(2026, 12, 11)]["sessions_since_reaction"] == 15
    assert not by[date(2026, 12, 14)]["post_earnings"] and by[date(2026, 12, 14)]["sessions_since_reaction"] == 16


def test_expected_date_is_last_years_release_plus_364_days_and_fails_closed():
    acc = E.item202_acceptances([QUARTERS])
    t = E.tags(acc, date(2026, 12, 7), CFG)
    assert (t["expected_next"], t["expected_status"]) == ("2027-02-24", "OK")
    before = E.tags(acc, date(2026, 11, 16), CFG)         # the November release is not filed yet
    assert (before["expected_next"], before["expected_status"]) == ("2026-11-18", "OK")
    none = E.tags([], date(2026, 12, 7), CFG)
    assert none["expected_status"] == "UNKNOWN" and none["last_release"] is None
    short = E.tags(acc[-2:], date(2026, 12, 7), CFG)      # no release from a year ago in the history
    assert (short["expected_next"], short["expected_status"]) == ("2027-08-25", "UNCERTAIN")
    gap = E.tags([a for a in acc if a.date() != date(2026, 2, 25)], date(2026, 12, 7), CFG)   # a quarter is missing
    assert (gap["expected_next"], gap["expected_status"]) == ("2027-05-26", "UNCERTAIN")
    late = E.tags(acc[:-1], date(2026, 12, 7), CFG)       # 2026-11-18 expected, nothing filed by 12-07
    assert (late["expected_next"], late["expected_status"]) == ("2026-11-18", "OVERDUE")


def test_two_filings_close_together_are_one_release():
    pre = block([("8-K", "2.02", "2025-11-05T21:00:00.000Z", "2025-11-05"), ("8-K", "2.02", "2025-11-19T21:21:00.000Z", "2025-11-19"),
                 ("8-K", "2.02", "2026-02-25T21:21:00.000Z", "2026-02-25"), ("8-K", "2.02", "2026-05-27T20:21:00.000Z", "2026-05-27"),
                 ("8-K", "2.02", "2026-08-26T20:21:00.000Z", "2026-08-26"), ("8-K", "2.02", "2026-11-18T21:20:05.000Z", "2026-11-18")])
    assert E.tags(E.item202_acceptances([pre]), date(2026, 12, 7), CFG)["expected_next"] == "2027-02-24"


def test_pre_earnings_warning_is_on_unless_a_known_date_is_clearly_after_the_expiry():
    tag = E.tags(E.item202_acceptances([QUARTERS]), date(2026, 12, 7), CFG)          # expected 2027-02-24
    assert E.expiry_warning(tag, date(2027, 1, 15), CFG)["warning"] is False
    assert E.expiry_warning(tag, date(2027, 2, 16), CFG)["warning"] is False
    assert E.expiry_warning(tag, date(2027, 2, 17), CFG)["warning"] is True              # inside the 7-day tolerance
    assert E.expiry_warning(tag, date(2027, 3, 19), CFG)["warning"] is True
    early = E.expiry_warning(tag, date(2027, 1, 15), CFG, cross_check=date(2027, 1, 12), for_session=date(2026, 12, 7))
    assert early["warning"] is True and early["sources_disagree"] is True and "earlier of" in early["reason"]
    stale = E.expiry_warning(tag, date(2027, 1, 15), CFG, cross_check=date(2026, 11, 18), for_session=date(2026, 12, 7))
    assert stale["warning"] is False and stale["cross_check"] is None
    unknown = {"expected_status": "UNKNOWN", "expected_next": None}
    assert E.expiry_warning(unknown, date(2027, 1, 15), CFG)["warning"] is True
    only = E.expiry_warning(unknown, date(2027, 1, 15), CFG, cross_check=date(2027, 2, 20), for_session=date(2026, 12, 7))
    assert only["warning"] is False and "Finnhub only" in only["reason"]
    assert E.expiry_warning({"expected_status": "OVERDUE", "expected_next": "2026-11-18"}, date(2027, 1, 15), CFG)["warning"] is True


def test_watchlist_note_names_the_expiries_that_carry_the_warning():
    acc = E.item202_acceptances([QUARTERS])
    assert E.dte_window_note(E.tags(acc, date(2026, 12, 7), CFG), date(2026, 12, 7), CFG).startswith("no warning inside 21-45 DTE")
    assert E.dte_window_note(E.tags(acc, date(2027, 1, 19), CFG), date(2027, 1, 19), CFG).startswith("WARNING on expiries from 2027-02-17")
    assert E.dte_window_note(E.tags(acc, date(2027, 2, 1), CFG), date(2027, 2, 1), CFG).startswith("WARNING on every 21-45 DTE expiry")
    assert E.dte_window_note(E.tags([], date(2026, 12, 7), CFG), date(2026, 12, 7), CFG).startswith("WARNING on every 21-45 DTE expiry")


def test_fetch_caches_reads_older_files_when_needed_and_never_echoes_the_request(tmp_path):
    now = datetime(2026, 12, 5, 14, 0, tzinfo=timezone.utc)
    calls = []
    recent = block([("8-K", "2.02", "2026-11-18T21:20:05.000Z", "2026-11-18"), ("424B2", "", "2026-06-01T12:00:00.000Z", "2026-06-01")])
    older = block([("8-K", "2.02", "2026-02-25T21:21:00.000Z", "2026-02-25"), ("8-K", "2.02", "2025-11-19T21:21:00.000Z", "2025-11-19")], prefix="0002")

    def http(url, ua):
        calls.append(url)
        assert ua == "Test Person t@example.com"
        if url.endswith("CIK0000000042.json"):
            return {"filings": {"recent": recent, "files": [{"name": "CIK0000000042-submissions-001.json", "filingFrom": "2015-01-01", "filingTo": "2026-05-31"},
                                                            {"name": "CIK0000000042-submissions-002.json", "filingFrom": "2001-01-01", "filingTo": "2014-12-31"}]}}
        if url.endswith("submissions-001.json"):
            return older
        raise RuntimeError("secret request text")
    ref = {"BANK": {"cik": "42"}, "BAD": {"cik": "77"}, "NONE": {}}
    kw = dict(cache=tmp_path, now=now, http=http, ua="Test Person t@example.com", sleep=lambda s: None)
    out = E.fetch(["BANK", "BAD", "NONE"], ref, CFG, **kw)
    assert [a[:10] for a in out["BANK"]["acceptances"]] == ["2025-11-19", "2026-02-25", "2026-11-18"]
    assert out["BANK"]["coverage_from"] == "2025-11-19" and len([c for c in calls if "0000000042" in c]) == 2
    assert out["BAD"]["status"] == "ERROR: RuntimeError" and "secret" not in json.dumps(out)
    assert out["NONE"]["status"] == "NO_CIK"
    n = len(calls)
    again = E.fetch(["BANK"], ref, CFG, **kw)
    assert again["BANK"]["acceptances"] == out["BANK"]["acceptances"] and len(calls) == n          # served from the cache
    assert "t@example.com" not in (tmp_path / "BANK.json").read_text()
    kw["ua"] = None
    import src.desk.sec_events as SE
    orig, SE.user_agent = SE.user_agent, lambda: None
    try:
        assert E.fetch(["NEW"], {"NEW": {"cik": "5"}}, CFG, **kw)["NEW"]["status"] == "NOT_CONFIGURED" and len(calls) == n
    finally:
        SE.user_agent = orig


def test_a_dropped_or_truncated_sec_response_is_asked_for_again_a_few_times_and_no_more(tmp_path):
    from http.client import IncompleteRead, RemoteDisconnected
    from urllib.error import HTTPError
    now = datetime(2026, 12, 7, 6, 0, tzinfo=timezone.utc)
    recent = block([("8-K", "2.02", "2026-11-18T21:20:05.000Z", "2026-11-18"), ("8-K", "2.02", "2025-11-19T21:21:00.000Z", "2025-11-19")])
    fail = {"0000000001": [IncompleteRead(b"half"), RemoteDisconnected("closed")], "0000000002": [IncompleteRead(b"half")] * 3,
            "0000000003": [HTTPError("u", 404, "not found", None, None)]}
    calls, waits = [], []

    def http(url, ua):
        key = url.rsplit("CIK", 1)[1][:10]
        calls.append(key)
        if fail[key]:
            raise fail[key].pop(0)
        return {"filings": {"recent": recent, "files": []}}
    out = E.fetch(["ONE", "TWO", "GONE"], {"ONE": {"cik": "1"}, "TWO": {"cik": "2"}, "GONE": {"cik": "3"}}, CFG, cache=tmp_path, now=now,
                  http=http, ua="Test Person t@example.com", sleep=waits.append)
    assert out["ONE"]["status"] == "OK" and calls.count("0000000001") == 3 and len(out["ONE"]["acceptances"]) == 2
    assert out["TWO"]["status"] == "ERROR: IncompleteRead" and calls.count("0000000002") == E.RETRIES and not (tmp_path / "TWO.json").exists()
    assert out["GONE"]["status"] == "ERROR: HTTPError" and calls.count("0000000003") == 1          # the server answered: not asked again
    assert waits.count(1.0) == 2 and waits.count(2.0) == 2 and "t@example.com" not in json.dumps(out)


def test_finnhub_cross_check_returns_the_next_date_or_nothing():
    get = lambda url, params: {"earningsCalendar": [{"symbol": "NVDA", "date": "2027-02-24"}, {"symbol": "NVDA", "date": "2026-11-18"},
                                                    {"symbol": "OTHER", "date": "2026-12-10"}]}
    assert E.finnhub_next("NVDA", date(2026, 12, 7), key="k", get=get) == date(2027, 2, 24)
    assert E.finnhub_next("NVDA", date(2026, 12, 7), key="", get=get) is None
    def boom(url, params):
        raise RuntimeError("token=secret")
    assert E.finnhub_next("NVDA", date(2026, 12, 7), key="k", get=boom) is None
