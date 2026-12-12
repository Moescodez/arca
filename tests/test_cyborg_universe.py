"""Step 1 of CYBORG-LEADER-v1: the allow-list, the tracker ban and the session calendar. Synthetic; no network, no prices."""
from datetime import date, datetime, timezone

import pytest

from src.cyborg import rules, universe
from src.data_acquisition import protected

CFG = rules.load()
REF = {
    "NVDA": {"type": "CS", "locale": "us", "name": "Nvidia Corp", "active": True},
    "BRK.B": {"type": "CS", "locale": "us", "name": "Berkshire Hathaway Inc. Class B", "active": True},
    "DOW": {"type": "CS", "locale": "us", "name": "Dow Inc.", "active": True},
    "TSM": {"type": "ADRC", "locale": "us", "name": "Taiwan Semiconductor"},
    "SPY": {"type": "CS", "locale": "us", "name": "mislabelled on purpose"},
    "SOXL": {"type": "ETF", "locale": "us", "name": "Direxion Daily Semiconductor Bull 3X Shares"},
    "FAKE": {"type": "CS", "locale": "us", "name": "ProShares Something"},
    "OLD": {"type": "CS", "locale": "us", "name": "Delisted Co", "active": False},
    "JEPI": {"type": "ETF", "locale": "us", "name": "JPMorgan Equity Premium Income ETF"},
}


def test_every_guarded_instrument_and_named_tracker_is_banned_even_if_the_reference_calls_it_a_stock():
    ref = {s: {"type": "CS", "locale": "us", "name": "x"} for s in protected.INSTRUMENT_FAMILY}
    for s in protected.INSTRUMENT_FAMILY:
        if universe.BARE.fullmatch(s):
            assert "instrument or tracker" in universe.exclusion_reason(s, ref, CFG), s
        else:
            assert universe.exclusion_reason(s, ref, CFG) == "not a bare US stock symbol", s
    for s in ("SPY", "QQQ", "TQQQ", "SQQQ", "SPXW", "SPX", "XSP", "NDX", "IWM", "DIA", "UPRO", "UVXY"):   # UVXY: VIX complex, 2026-12-09
        assert universe.banned_reason(s, CFG["universe"]["extra_banned"])
    for s in ("SOXL", "SOXS", "SMH", "XLV", "NVDL", "TSLL"):
        assert universe.banned_reason(s, CFG["universe"]["extra_banned"]) == "ETF or tracker on the CYBORG ban list"


def test_allow_list_keeps_common_stocks_only_and_counts_each_reason():
    allowed, reasons = universe.allow_list(REF, CFG)
    assert allowed == {"NVDA", "BRK.B", "DOW"}          # DOW is Dow Inc., a common stock, not the index
    assert reasons["type ADRC, not common stock"] == 1 and reasons["type ETF, not common stock"] == 1
    assert reasons["index instrument or tracker"] == 1 and reasons["name reads like a fund"] == 1
    assert reasons["not an active US listing"] == 1 and reasons["ETF or tracker on the CYBORG ban list"] == 1
    assert universe.exclusion_reason("ZZZZ", REF, CFG) == "not in the common-stock reference list"
    for bad in ("", "nvda1", "AMEX:SPY", "NVDA 270115C00150000", "TOOLONG", None):
        assert universe.exclusion_reason(bad, REF, CFG)


def test_preferreds_notes_and_units_that_the_source_types_as_common_stock_are_excluded():
    """Names as the first real reference list (2026-12-07) carried them under type CS. Made-up tickers where it matters."""
    cs = lambda name: {"type": "CS", "locale": "us", "name": name, "active": True}
    out = {
        "GOOGM": "Alphabet Inc. Depositary Shares representing a 1/20th Interest in a Share of Series A Mandatory Convertible Preferred Stock",
        "ADAMZ": "Adamas Trust, Inc. 7.000% Series G Cumulative Redeemable Preferred Stock, $0.01 par value per share",
        "BHFAO": "Brighthouse Financial, Inc. Depositary Shares 6.75% Non-Cum Pfd Series B",
        "BPYPM": "Brookfield Property Partners L.P. 6.25% Class A Cumulative Redeemable Preferred Units, Series 1",
        "IMPPP": "Imperial Petroleum Inc. 8.75% Series A Cumulative Redeemable Perpetual Preferred Shares",
        "TMUSI": "T-Mobile US, Inc. 5.500% Senior Notes due June 2070",
        "GAING": "Gladstone Investment Corporation 7.125% Notes due 2031",
        "BHFAL": "Brighthouse Financial, Inc. 6.25% Junior Subordinated Debentures due 2058",
        "OBTC": "Osprey Bitcoin Trust Common Units of Beneficial Interest",
        "OIMAU": "OneIM Acquisition Corp. Units",
    }
    keep = {
        "PFBC": "Preferred Bank", "ET": "Energy Transfer LP Common Units", "NTRS": "Northern Trust Corp", "DLR": "Digital Realty Trust, Inc.",
        "SHOP": "Shopify Inc. Class A subordinate voting shares", "ABTC": "American Bitcoin Corp. Class A Common Stock",
        "STX": "Seagate Technology Holdings PLC Ordinary Shares (Ireland)", "U": "Unity Software Inc.", "BACC": "Blue Acquisition Corp. Class A Ordinary Shares",
    }
    ref = {t: cs(n) for t, n in {**out, **keep}.items()}
    for t in out:
        assert universe.exclusion_reason(t, ref, CFG) == "name reads like a preferred share, a note or a unit", t
    for t in keep:
        assert universe.exclusion_reason(t, ref, CFG) is None, t
    allowed, reasons = universe.allow_list(ref, CFG)
    assert allowed == set(keep) and reasons == {"name reads like a preferred share, a note or a unit": len(out)}


def test_guard_symbols_refuses_a_batch_that_holds_one_tracker():
    universe.guard_symbols(["NVDA", "AVGO", "BRK.B"], CFG)
    with pytest.raises(universe.UniverseError, match="TQQQ"):
        universe.guard_symbols(["NVDA", "TQQQ"], CFG)
    with pytest.raises(universe.UniverseError, match="SOXL"):
        universe.guard_symbols(["SOXL"], CFG)


def test_contracts_are_single_stock_calls_only():
    c = universe.parse_call("NVDA270115C00150000")
    assert c == {"root": "NVDA", "expiry": "2027-01-15", "strike": 150.0, "occ_symbol": "NVDA270115C00150000"}
    assert universe.occ_call("nvda", "2027-01-15", 150) == "NVDA270115C00150000"
    assert universe.occ_call("AVGO", "2027-01-15", 242.5) == "AVGO270115C00242500"
    for bad in ("NVDA270115P00150000", "NVDA1270115C00150000", "SPXW 270115C06000000X", "NVDA"):
        with pytest.raises(universe.UniverseError):
            universe.parse_call(bad)
    assert universe.banned_reason(universe.parse_call("SPXW270115C06000000")["root"])   # parses, then the ban refuses it


def test_calendar_skips_holidays_and_refuses_dates_it_does_not_cover():
    s = rules.sessions(date(2026, 11, 23), date(2026, 11, 30), CFG)
    assert s == [date(2026, 11, 23), date(2026, 11, 24), date(2026, 11, 25), date(2026, 11, 27), date(2026, 11, 30)]
    assert date(2026, 9, 7) not in rules.sessions(date(2026, 9, 1), date(2026, 9, 11), CFG)
    assert rules.next_session(date(2026, 12, 24), CFG) == date(2026, 12, 28)
    assert rules.session_on_or_before(date(2026, 12, 6), CFG) == date(2026, 12, 4)
    assert rules.close_time(date(2026, 11, 27), CFG).hour == 13 and rules.close_time(date(2026, 12, 4), CFG).hour == 16
    with pytest.raises(ValueError):
        rules.sessions(date(2026, 7, 1), date(2026, 8, 10), CFG)
    assert rules.sessions(date(2027, 12, 30), date(2028, 1, 4), CFG) == [date(2027, 12, 30), date(2027, 12, 31), date(2028, 1, 3), date(2028, 1, 4)]
    assert rules.next_session(date(2028, 1, 14), CFG) == date(2028, 1, 18)                # Martin Luther King Jr. Day 2028-01-17
    with pytest.raises(ValueError):
        rules.sessions(date(2028, 1, 28), date(2028, 2, 2), CFG)
    with pytest.raises(ValueError, match="no session after 2028-01-31"):                  # the calendar's end is said plainly
        rules.next_session(date(2028, 1, 31), CFG)


def test_last_completed_session_waits_for_the_end_of_day_bars():
    at = lambda h, m, day=4: datetime(2026, 12, day, h, m, tzinfo=rules.ET).astimezone(timezone.utc)
    assert rules.last_completed_session(at(17, 59), CFG) == date(2026, 12, 3)
    assert rules.last_completed_session(at(18, 0), CFG) == date(2026, 12, 4)
    assert rules.last_completed_session(at(9, 0, day=5), CFG) == date(2026, 12, 4)       # Saturday morning


def test_exit_by_is_the_last_session_with_seven_days_left():
    assert rules.exit_by(date(2027, 1, 15), CFG) == date(2027, 1, 8)
    assert rules.exit_by(date(2027, 1, 22), CFG) == date(2027, 1, 15)
    assert rules.exit_by(date(2027, 1, 4), CFG) == date(2026, 12, 28)                    # 12-28 Monday: 7 days left
