"""The CYBORG store on made-up responses: authorization before any request, and only allowed stocks on disk."""
import gzip
import json
from datetime import date, datetime, timezone

import pytest

from src.cyborg import data, rules, universe
from src.data_acquisition.forward_collection import AUTH_EVENT, ForwardCollectionRefused, _hash

CFG = rules.load()
TODAY = date(2026, 12, 5)


def auth_rows(first="2026-08-26", name=None, instrument=None):
    p = {"instrument": instrument or CFG["data"]["authorization_instrument"], "source": "massive", "partition": "forward",
         "first_session": first, "scope": "synthetic", "research_use": "NOT_GRANTED", "owner_statement": "synthetic",
         "authorized_on": "2026-12-05"}
    return [{"event_type": AUTH_EVENT, "name": name or CFG["data"]["collection_authorization"], "payload": p, "payload_sha256": _hash(p)}]


class Fake:
    def __init__(self, count=6000):
        self.calls, self.count = [], count

    def get(self, url, params=None):
        self.calls.append(url)
        if "reference/tickers" in url:
            rows = [{"ticker": "Z" + chr(65 + i // 676 % 26) + chr(65 + i // 26 % 26) + chr(65 + i % 26), "name": "Co", "type": "CS",
                     "locale": "us", "active": True} for i in range(2500)]
            rows += [{"ticker": "NVDA", "name": "Nvidia", "type": "CS", "locale": "us", "active": True, "cik": "0001045810"},
                     {"ticker": "SPY", "name": "SPDR S&P 500 ETF Trust", "type": "CS", "locale": "us", "active": True}]
            return {"status": "OK", "results": rows}
        if "reference/splits" in url:
            return {"status": "OK", "results": [{"ticker": "NVDA", "execution_date": "2026-10-01", "split_from": 1, "split_to": 2, "id": "x"}]}
        return {"status": "OK", "resultsCount": self.count, "results": [
            {"T": "NVDA", "o": 150, "h": 152, "l": 149, "c": 151, "v": 2e8, "vw": 150.5, "n": 9},
            {"T": "SPY", "o": 600, "h": 601, "l": 599, "c": 600, "v": 5e7}, {"T": "TQQQ", "o": 80, "h": 81, "l": 79, "c": 80, "v": 5e7},
            {"T": "SOXL", "o": 30, "h": 31, "l": 29, "c": 30, "v": 5e7}, {"T": "ZAAB", "o": 3, "h": 3, "l": 3, "c": 3, "v": 1e9},
            {"T": "ZAAC", "o": 50, "h": 51, "l": 49, "c": 50, "v": 1e3}, {"T": "ZAAD", "o": 50, "h": 51, "l": 49, "c": 50}]}


def no_request(*a, **k):
    raise AssertionError("a request was attempted")


@pytest.fixture(autouse=True)
def exposure_recorded(monkeypatch):
    """Most tests assume the owner-approved exposure entries exist; the two tests about them undo this."""
    monkeypatch.setattr(data, "exposures_missing", lambda *a: [])
    return monkeypatch


def test_nothing_is_requested_or_read_until_the_protected_record_names_the_store(tmp_path, exposure_recorded):
    from src.data_acquisition import protected
    exposure_recorded.undo()
    cl = Fake()
    cl.get = no_request
    first, day = date(2026, 11, 2), date(2026, 12, 4)
    assert data.exposures_missing(first, day) == []       # the real record: the owner approved the three entries on 2026-12-06
    without = {k: e for k, e in protected.EXPOSURES.items() if not k.startswith(data.EXPOSURE_PREFIX)}
    exposure_recorded.setattr(protected, "EXPOSURES", without)                     # as it stood before that approval
    assert data.exposures_missing(first, day) == ["index", "gold", "context"]
    with pytest.raises(ForwardCollectionRefused, match="index and gold and context families"):
        data.collect(cl, [day], CFG, root=tmp_path, today=TODAY, rows=auth_rows(first="2026-11-02"))
    with pytest.raises(ForwardCollectionRefused, match="before the first request"):
        data.load_panel([day], CFG, root=tmp_path, today=TODAY, rows=auth_rows(first="2026-11-02"))
    entry = {"start": first, "end": date(2028, 1, 31), "exposed": "x", "consequence": "x", "owner": "x", "registry": "x"}
    for n, fam in enumerate(("index", "gold", "context")):
        exposure_recorded.setattr(protected, "EXPOSURES", {**protected.EXPOSURES, f"CYBORG-LEADER-v1-{fam.upper()}-2026H2-DAILY-EXPOSURE-1": {**entry, "family": fam}})
        assert data.exposures_missing(first, day) == ["index", "gold", "context"][n + 1:]
    assert data.assert_authorized(day, day, CFG, today=TODAY, rows=auth_rows(first="2026-11-02"))["name"] == CFG["data"]["collection_authorization"]
    # the entries must cover the store from its first session: one written for a 2026-11-02 start does not cover an earlier store
    assert data.exposures_missing(date(2026, 8, 27), day) == ["index", "gold", "context"]
    with pytest.raises(ForwardCollectionRefused, match="from 2026-08-26 through 2026-12-04"):
        data.assert_authorized(day, day, CFG, today=TODAY, rows=auth_rows())
    assert data.exposures_missing(first, date(2028, 2, 1)) == ["index", "gold", "context"]      # nor a session after they end


def test_a_session_on_a_sealed_holdout_date_needs_the_owners_words_on_the_exposure_record(tmp_path):
    cl = Fake()
    cl.get = no_request
    record = {"event_type": "research_decision", "name": data.EXPOSURE_RECORD, "payload": {"owner_statement_on_sealed_dates": None}}
    for day in (date(2026, 8, 27), date(2026, 10, 23), date(2026, 10, 30)):       # inside the M2K and the MGC holdout dates
        for rows in (auth_rows(), auth_rows() + [record]):
            with pytest.raises(ForwardCollectionRefused, match="sealed holdout"):
                data.collect(cl, [day], CFG, root=tmp_path, today=TODAY, rows=rows)
            with pytest.raises(ForwardCollectionRefused, match="sealed holdout"):
                data.load_panel([day], CFG, root=tmp_path, today=TODAY, rows=rows)
    said = {**record, "payload": {"owner_statement_on_sealed_dates": "store the warm-up from 2026-08-27, sealed dates included"}}
    assert data.assert_authorized(date(2026, 8, 27), date(2026, 8, 27), CFG, today=TODAY, rows=auth_rows() + [said])
    assert data.assert_authorized(date(2026, 11, 2), date(2026, 11, 2), CFG, today=TODAY, rows=auth_rows())   # after both: no words needed
    assert not list(tmp_path.rglob("*.gz"))


def test_a_banned_symbol_found_in_the_store_is_refused_on_the_way_out(tmp_path):
    path = data.bars_path(date(2026, 12, 4), tmp_path)
    path.parent.mkdir(parents=True)
    with gzip.open(path, "wt") as fh:
        json.dump({"session": "2026-12-04", "rows": [{"T": "NVDA", "o": 150, "h": 152, "l": 149, "c": 151, "v": 2e8},
                                                      {"T": "QQQ", "o": 500, "h": 501, "l": 499, "c": 500, "v": 5e7}]}, fh)
    with pytest.raises(universe.UniverseError, match="QQQ"):
        data.load_panel([date(2026, 12, 4)], CFG, root=tmp_path, today=TODAY, rows=auth_rows())


def test_nothing_is_requested_without_the_owner_authorization(tmp_path):
    cl = Fake()
    cl.get = no_request
    for rows in ([], auth_rows(name="OTHER-AUTH"), auth_rows(instrument="QQQ"), auth_rows(first="2026-12-07")):
        with pytest.raises(ForwardCollectionRefused):
            data.collect(cl, [date(2026, 12, 4)], CFG, root=tmp_path, today=TODAY, rows=rows)
    with pytest.raises(ForwardCollectionRefused, match="future"):
        data.collect(cl, [date(2026, 12, 7)], CFG, root=tmp_path, today=TODAY, rows=auth_rows())
    with pytest.raises(ForwardCollectionRefused):                       # one unauthorized date stops the whole batch first
        data.collect(cl, [date(2026, 8, 25), date(2026, 12, 4)], CFG, root=tmp_path, today=TODAY, rows=auth_rows())
    with pytest.raises(ForwardCollectionRefused):
        data.load_panel([date(2026, 12, 4)], CFG, root=tmp_path, today=TODAY, rows=[])
    assert not list(tmp_path.rglob("*.gz"))


def test_only_allowed_liquid_common_stocks_reach_the_disk(tmp_path):
    cl = Fake()
    ref = data.fetch_reference(cl, CFG, root=tmp_path, sleep=lambda s: None)
    assert "NVDA" in ref and data.load_reference(tmp_path)[0]["NVDA"]["cik"] == "0001045810"
    out = data.collect(cl, [date(2026, 12, 3), date(2026, 12, 4)], CFG, root=tmp_path, today=TODAY, rows=auth_rows(), log=lambda s: None)
    assert out == {"requested": 2, "stored_sessions": 2}
    saved = json.load(gzip.open(data.bars_path(date(2026, 12, 4), tmp_path), "rt"))
    assert [r["T"] for r in saved["rows"]] == ["NVDA"] and set(saved["rows"][0]) == {"T", "o", "h", "l", "c", "v"}
    assert saved["counts"] == {"not an allowed common stock": 3, "below the storage floor": 2, "incomplete bar": 1, "stored": 1}
    text = gzip.open(data.bars_path(date(2026, 12, 4), tmp_path), "rt").read()
    assert "SPY" not in text and "TQQQ" not in text and "SOXL" not in text
    n = len(cl.calls)
    assert data.collect(cl, [date(2026, 12, 3), date(2026, 12, 4)], CFG, root=tmp_path, today=TODAY, rows=auth_rows())["requested"] == 0
    assert len(cl.calls) == n                                            # a stored session is never requested again
    p = data.load_panel([date(2026, 12, 3), date(2026, 12, 4)], CFG, root=tmp_path, today=TODAY, rows=auth_rows())
    assert p.tickers == ["NVDA"] and p.c[:, 0].tolist() == [151.0, 151.0]
    with pytest.raises(data.DataError, match="not in the store"):
        data.load_panel([date(2026, 12, 2), date(2026, 12, 4)], CFG, root=tmp_path, today=TODAY, rows=auth_rows())


def test_a_journaled_stock_keeps_its_bar_on_a_thin_day_but_a_banned_one_never_does():
    thin = [{"T": "ZAAC", "o": 50, "h": 51, "l": 49, "c": 50, "v": 1e3}, {"T": "SPY", "o": 600, "h": 601, "l": 599, "c": 600, "v": 5e7}]
    assert data.keep_rows(thin, {"ZAAC"}, CFG)[0] == []
    rows, counts = data.keep_rows(thin, {"ZAAC"}, CFG, always={"zaac", "SPY"})
    assert [r["T"] for r in rows] == ["ZAAC"] and counts["not an allowed common stock"] == 1


def test_a_banned_symbol_in_the_allow_list_still_cannot_be_stored():
    with pytest.raises(universe.UniverseError, match="TQQQ"):
        data.keep_rows([{"T": "TQQQ", "o": 80, "h": 81, "l": 79, "c": 80, "v": 5e7}], {"TQQQ"}, CFG)


def test_a_thin_response_is_not_saved_as_a_session(tmp_path):
    data.fetch_reference(Fake(), CFG, root=tmp_path, sleep=lambda s: None)
    with pytest.raises(data.DataError, match="not a full session"):
        data.collect(Fake(count=40), [date(2026, 12, 4)], CFG, root=tmp_path, today=TODAY, rows=auth_rows(), log=lambda s: None)
    assert data.stored_sessions(tmp_path) == []
    with pytest.raises(data.DataError, match="reference"):
        data.collect(Fake(), [date(2026, 12, 4)], CFG, root=tmp_path / "empty", today=TODAY, rows=auth_rows())


def test_a_delayed_daily_file_is_stored_only_for_a_session_before_today(tmp_path):
    """Owner, 2026-12-08: Massive labels the newest finished session DELAYED; accept it once its cut-off has passed."""
    class Delayed(Fake):
        def get(self, url, params=None):
            out = super().get(url, params)
            return {**out, "status": "DELAYED"} if "aggs/grouped" in url else out
    rows = auth_rows()
    data.fetch_reference(Fake(), CFG, root=tmp_path, sleep=lambda s: None)
    day = date(2026, 12, 4)
    with pytest.raises(data.DataError, match="status DELAYED"):                      # the session is today's: refused
        data.collect(Delayed(), [day], CFG, root=tmp_path, today=day, rows=rows, sleep=lambda s: None, log=lambda m: None)
    assert not data.bars_path(day, tmp_path).exists()
    data.collect(Delayed(), [day], CFG, root=tmp_path, today=TODAY, rows=rows, sleep=lambda s: None, log=lambda m: None)
    stored = json.load(gzip.open(data.bars_path(day, tmp_path), "rt"))
    assert stored["vendor_status"] == "DELAYED" and [r["T"] for r in stored["rows"]] == ["NVDA"]
    with pytest.raises(data.DataError, match="status DELAYED"):                      # only the daily file may be DELAYED
        data._get(Delayed(), f"{data.BASE}/v2/aggs/grouped/x", {}, lambda s: None)


def test_splits_keep_only_the_fields_the_screen_needs_and_rate_limits_are_retried(tmp_path):
    assert data.fetch_splits(Fake(), date(2026, 8, 1), root=tmp_path, now=datetime(2026, 12, 5, tzinfo=timezone.utc)) == [
        {"ticker": "NVDA", "execution_date": "2026-10-01", "split_from": 1, "split_to": 2}]
    assert data.load_splits(tmp_path)[0]["ticker"] == "NVDA" and data.load_splits(tmp_path / "none") == []

    class Later(Fake):                                                   # the window has moved on: the old split is no longer served
        def get(self, url, params=None):
            return {"status": "OK", "results": [{"ticker": "AMD", "execution_date": "2027-03-01", "split_from": 1, "split_to": 3}]}
    kept = data.fetch_splits(Later(), date(2027, 1, 4), root=tmp_path, now=datetime(2027, 4, 1, tzinfo=timezone.utc))
    assert [(s["ticker"], s["execution_date"]) for s in kept] == [("NVDA", "2026-10-01"), ("AMD", "2027-03-01")]   # never dropped
    assert data.fetch_splits(Later(), date(2027, 1, 4), root=tmp_path) == kept and data.load_splits(tmp_path) == kept   # nor doubled

    class Limited(Fake):
        def get(self, url, params=None):
            self.calls.append(url)
            if len(self.calls) < 3:
                raise RuntimeError("Massive rate limit reached; rerun to resume from preserved pages")
            return {"status": "OK", "results": []}
    waits = []
    assert data._get(Limited(), "u", {}, waits.append) == {"status": "OK", "results": []} and waits == [65, 65]


def test_the_forward_trial_reads_the_bars_only_on_the_owners_own_grant_row():
    name = CFG["data"]["collection_authorization"]

    def grant(**over):
        return {"event_type": "research_decision", "name": data.TRIAL_USE_RECORD,
                "payload": {"trial": "TRIAL-X", "authorization": name, "owner_statement": "the trial's baseline may read the bars", **over}}

    assert data.trial_use_granted("TRIAL-X", CFG, [grant()])
    scope_only = {"event_type": AUTH_EVENT, "name": name, "payload": {"scope": "screening, and the baseline leg of TRIAL-X"}}
    for rows in ([], [scope_only], [grant(trial="ANOTHER-TRIAL")], [grant(authorization="ANOTHER-AUTH")], [grant(owner_statement="ok")],
                 [{**grant(), "name": "SOME-OTHER-ROW"}], [{**grant(), "event_type": "note"}], [{**grant(), "payload": None}]):
        assert not data.trial_use_granted("TRIAL-X", CFG, rows)             # a mention in a scope text is not a grant
