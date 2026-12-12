"""The owner's ruling of 2026-12-03 (research_decision INDEX-2026H1-DAILY-EXPOSURE-1, registry row 2330) and the
protected.py change the owner approved the same day.

Index trackers take the index windows. Multi-instrument readers guard each bare symbol. Recorded exposures are shown,
but they unlock nothing. Every check uses dates only, and no bars are read.
"""
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from src.data_acquisition import protected as P

ROOT = Path(__file__).resolve().parents[1]
SEALED_DAY = date(2026, 3, 2)          # inside the sealed index validation window 2026-01-03..06-30
OPEN_DAY = date(2025, 3, 3)            # between the index windows; context is guarded only from 2026-07-01
QQQ_2026 = "QQQ-2026-PATTERN-EXPLORATION-v1"
# The approved list written out in full, so that dropping a symbol from INDEX_TRACKERS fails this file
APPROVED = frozenset({
    "QQQM", "QLD", "QID", "PSQ", "TQQQ", "SQQQ", "MQQQ", "QQQP", "SMQ", "NDXP", "XND", "NQX",
    "VOO", "IVV", "SPLG", "SPYM", "SSO", "SDS", "SH", "SPDN", "SPUU", "UPRO", "SPXU", "SPXL", "SPXS", "SPYQ", "SPXW", "XSP",
    "NANOS",
    "VTWO", "UWM", "TWM", "RWM", "TNA", "TZA", "URTY", "SRTY", "RUTW", "MRUT",
})
ORIGINAL_INDEX = {"NQ", "MNQ", "ES", "MES", "RTY", "M2K", "NDX", "SPX", "RUT", "NASDAQ100", "SP500", "QQQ", "SPY", "IWM",
                  "COT-NQ", "COT-MNQ"}
ORIGINAL_GOLD = {"GC", "MGC", "XAUUSD", "COT-GC", "COT-MGC"}
DOW_SEALED = {"YM", "MYM", "DJI", "DJIA", "DIA", "UDOW", "DDM", "DOG", "DXD", "SDOW", "DJX", "DJXW"}   # tests/test_protected_dow.py
VIX_SEALED = {"VIX", "VIX1D", "VIX9D", "VXST", "VIX3M", "VXV", "VIX6M", "VXMT", "VVIX", "VX", "VXM", "VIXW", "VXX", "VXXB",
              "VIXY", "VIXM", "VXZ", "VIIX", "UVXY", "SVXY", "SVIX", "UVIX", "ZIV", "XIV", "TVIX", "SVOL", "VYLD"}  # tests/test_protected_vix.py
OTHER_VOL_SEALED = {"VXN", "VOLQ", "RVX", "VXD"}                                                       # tests/test_protected_vix.py


def test_the_tracker_list_is_the_approved_one():
    flat = [s for group in P.INDEX_TRACKERS.values() for s in group]
    assert len(flat) == len(set(flat)) == len(APPROVED) == 39
    assert set(flat) == APPROVED
    assert not APPROVED & (ORIGINAL_INDEX | ORIGINAL_GOLD)


def test_earlier_mappings_are_unchanged():
    assert all(P.family(s) == "index" for s in ORIGINAL_INDEX)
    assert all(P.family(s) == "gold" for s in ORIGINAL_GOLD)
    assert set(P.INSTRUMENT_FAMILY) == ORIGINAL_INDEX | ORIGINAL_GOLD | APPROVED | DOW_SEALED | VIX_SEALED | OTHER_VOL_SEALED


@pytest.mark.parametrize("sym", sorted(APPROVED) + ["tqqq", "spxw"])
def test_trackers_take_the_index_windows(sym):
    assert P.family(sym) == "index"
    for a, b in [(date(2022, 11, 1), date(2022, 11, 1)), (date(2024, 10, 31), date(2024, 10, 31)),
                 (date(2026, 1, 3), date(2026, 1, 3)), (date(2026, 6, 30), date(2026, 6, 30))]:
        with pytest.raises(P.ProtectedWindow):
            P.assert_permitted(sym, a, b)
    P.assert_permitted(sym, date(2024, 11, 4), date(2026, 1, 2))      # the span between the index windows stays open


@pytest.mark.parametrize("sym", ["SOXL", "SOXS", "SMH", "SPCX", "SMLL", "RSP", "QQQE", "IWN", "IWO", "AAPL", "ALL",
                                 "US-STOCKS"])
def test_other_instruments_stay_context(sym):
    assert P.family(sym) == "context"
    P.assert_permitted(sym, SEALED_DAY, SEALED_DAY)


def test_qqq_releases_do_not_extend_to_trackers():
    P.assert_permitted("QQQ", SEALED_DAY, SEALED_DAY, release=QQQ_2026)
    for sym in ("TQQQ", "QQQM", "SQQQ", "MQQQ"):
        with pytest.raises(P.ProtectedWindow):
            P.assert_permitted(sym, SEALED_DAY, SEALED_DAY, release=QQQ_2026)


def test_each_refuses_what_the_whole_file_label_let_through():
    # 1c stage 2 called assert_permitted("US-STOCKS", ...) once over SPY, TQQQ, SOXL and SPCX lots
    first, last = date(2026, 1, 6), date(2026, 6, 26)
    P.assert_permitted("US-STOCKS", first, last)          # assert_permitted itself still takes the label as context
    with pytest.raises(P.ProtectedWindow) as exc:
        P.assert_permitted_each(["SPY", "TQQQ", "SOXL", "SPCX", "AAPL"], first, last)
    msg = str(exc.value)
    assert msg.startswith("2 of 5 instruments refused") and "SPY " in msg and "TQQQ " in msg
    assert "SOXL" not in msg and "SPCX" not in msg and "AAPL" not in msg
    with pytest.raises(ValueError, match="not bare instrument symbols"):
        P.assert_permitted_each(["US-STOCKS"], first, last)


def test_each_accepts_bare_symbols_that_look_like_words():
    out = P.assert_permitted_each([" aapl", "MSFT", "msft", "ALL", "BRK.B", "NOTE1", "DGS10"], SEALED_DAY, SEALED_DAY)
    assert out == {"AAPL": "context", "ALL": "context", "BRK.B": "context", "DGS10": "context", "MSFT": "context",
                   "NOTE1": "context"}
    assert P.assert_permitted_each(iter(["AAPL"]), SEALED_DAY, SEALED_DAY) == {"AAPL": "context"}   # any iterable
    assert P.assert_permitted_each(["COT-NQ", "XAUUSD", "NASDAQ100"], OPEN_DAY, OPEN_DAY) == {
        "COT-NQ": "index", "NASDAQ100": "index", "XAUUSD": "gold"}                      # longer mapped keys
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted_each(["AAPL"], date(2026, 7, 1), date(2026, 7, 1))          # 2026-H2: every family


@pytest.mark.parametrize("names", [
    ["US-STOCKS"], ["us_stocks"], ["US STOCKS"], ["USSTOCKS"], ["UNIVERSE"], ["STOCKS"], ["*"], ["AAPL", "US-STOCKS"],
    ["AMEX:SPY"], ["NASDAQ:TQQQ"], ["I:SPX"], ["SPY.US"], ["^GSPC"], ["NQ1!"], ["ES=F"],
    ["O:SPY260320C00500000"], ["SPY   260320C00500000"], ["SPY260320C00500000"],
    ["ＳＰＹ"], ["SPY​"], [""], ["  "],
])
def test_each_refuses_anything_but_bare_symbols(names):
    with pytest.raises(ValueError, match="not bare instrument symbols"):
        P.assert_permitted_each(names, OPEN_DAY, OPEN_DAY)


def test_each_refuses_strings_tables_and_mappings():
    with pytest.raises(TypeError):
        P.assert_permitted_each("SPY", OPEN_DAY, OPEN_DAY)                     # a string would iterate as S, P, Y
    with pytest.raises(TypeError):
        P.assert_permitted_each(["SPY", None], OPEN_DAY, OPEN_DAY)
    with pytest.raises(TypeError):
        P.assert_permitted_each({"T": ["SPY"], "c": [1.0]}, OPEN_DAY, OPEN_DAY)  # a mapping iterates its column names
    pd = pytest.importorskip("pandas")
    frame = pd.DataFrame({"T": ["SPY", "AAPL"], "c": [1.0, 2.0]})
    with pytest.raises(TypeError):
        P.assert_permitted_each(frame, OPEN_DAY, OPEN_DAY)                     # a DataFrame iterates its column labels
    with pytest.raises(P.ProtectedWindow, match="SPY "):
        P.assert_permitted_each(frame["T"], SEALED_DAY, SEALED_DAY)            # its ticker column is the right input
    with pytest.raises(ValueError):
        P.assert_permitted_each([], OPEN_DAY, OPEN_DAY)
    with pytest.raises(ValueError):
        P.assert_permitted_each(["AAPL"], SEALED_DAY, date(2026, 3, 1))        # end before start


def test_each_guards_an_adjusted_option_root_as_its_base():
    with pytest.raises(P.ProtectedWindow, match=r"SQQQ1 \(adjusted root of SQQQ\)"):
        P.assert_permitted_each(["SQQQ1", "AAPL"], SEALED_DAY, SEALED_DAY)
    with pytest.raises(P.ProtectedWindow, match="SPY1"):
        P.assert_permitted_each(["SPY1"], SEALED_DAY, SEALED_DAY)
    assert P.assert_permitted_each(["SQQQ1", "SPXU1", "NOTE1"], OPEN_DAY, OPEN_DAY) == {
        "NOTE1": "context", "SPXU1": "index", "SQQQ1": "index"}


def test_each_honours_a_release_only_for_its_instrument():
    assert P.assert_permitted_each(["QQQ", "AAPL"], SEALED_DAY, SEALED_DAY, release=QQQ_2026) == {
        "AAPL": "context", "QQQ": "index"}
    with pytest.raises(P.ProtectedWindow, match="1 of 2"):
        P.assert_permitted_each(["QQQ", "SPY"], SEALED_DAY, SEALED_DAY, release=QQQ_2026)
    with pytest.raises(P.ProtectedWindow, match="unknown release"):
        P.assert_permitted_each(["AAPL"], SEALED_DAY, SEALED_DAY, release="made-up")


EXPOSURE_IDS = ["INDEX-2026H1-DAILY-EXPOSURE-1", "INDEX-2026H1-NASDAQ100-DAILY-EXPOSURE-1", "INDEX-2026H1-VIX-EXPOSURE-1",
                "INDEX-FAMILY-DOW-SEALED-1"]
# The CYBORG-LEADER-v1 daily store (owner, 2026-12-06: "add the three `protected.EXPOSURES` entries"; registry row 2343)
CYBORG_IDS = {f: f"CYBORG-LEADER-v1-{f.upper()}-2026H2-DAILY-EXPOSURE-1" for f in ("index", "gold", "context")}
H2 = ("2026-07-01", "9999-12-31")
# The Arca Desk v1.1 live cache (owner, 2026-12-11: "Record the live-desk `SPY` 2026 bar exposure ..."; registry row 2403)
DESK_IDS = {"index_h1": "ARCA-DESK-v1.1-INDEX-2026H1-DAILY-EXPOSURE-1", "index_h2": "ARCA-DESK-v1.1-INDEX-2026H2-DAILY-EXPOSURE-1",
            "context": "ARCA-DESK-v1.1-CONTEXT-2026H2-DAILY-EXPOSURE-1"}
# The saved VIX flags file outside 2026-H1 (owner, 2026-12-09: "Record those two remaining saved-file VIX flag exposures")
VIX_RESERVED, VIX_H2 = "INDEX-2024-RESERVED-VIX-EXPOSURE-1", "INDEX-2026H2-VIX-EXPOSURE-1"
RESERVED = ("2023-11-01", "2024-10-31")


def test_exposures_are_shown_and_unlock_nothing():
    found = P.exposures("index")
    assert [e["id"] for e in found] == ([VIX_RESERVED, DESK_IDS["index_h1"]] + EXPOSURE_IDS
                                        + [DESK_IDS["index_h2"], CYBORG_IDS["index"], VIX_H2])
    res, vix_h2 = found[0], found[-1]
    assert (res["from"], res["to"]) == ("2024-10-24", "2024-10-31") and "row 2386" in res["registry"] and "25e72ed01460" in res["registry"]
    assert (vix_h2["from"], vix_h2["to"]) == ("2026-11-27", "2026-11-27") and "row 2387" in vix_h2["registry"] and "38850a6db222" in vix_h2["registry"]
    assert res["owner"].startswith("2026-12-09") and vix_h2["owner"].startswith("2026-12-09")
    found = found[2:6]
    assert all((e["from"], e["to"]) == ("2026-01-03", "2026-06-30") for e in found)
    first, ndx, vix, dow = found
    assert all(e["owner"].startswith("2026-12-03") for e in (first, ndx, dow)) and vix["owner"].startswith("2026-12-09")
    assert "row 2385" in vix["registry"] and "6e1a07b50bb7" in vix["registry"] and "VIX" in vix["consequence"]
    assert "row 2330" in first["registry"] and "row 2329" in first["registry"]
    assert "row 2332" in ndx["registry"] and "b012db30698d" in ndx["registry"] and "Nasdaq-100" in ndx["consequence"]
    assert "row 2333" in dow["registry"] and "94841b8eac18" in dow["registry"] and "Dow" in dow["consequence"]
    with pytest.raises(KeyError):
        P.exposures("nope")
    reasons = {(a, b): why for a, b, why in P.windows("index")}
    assert reasons[("2026-01-03", "2026-06-30")] == (
        "sealed index validation (post-development partition); exposed, not released: " + ", ".join([DESK_IDS["index_h1"]] + EXPOSURE_IDS))
    assert reasons[RESERVED].endswith("; exposed, not released: " + VIX_RESERVED)
    assert all("exposed" not in why for (a, _), why in reasons.items() if a not in ("2023-11-01", "2026-01-03", "2026-07-01"))
    for sym in ("SPY", "IWM", "ES", "TQQQ", "QQQ", "NQ", "DIA", "YM", "VIX", "SVXY", "VXN"):   # the exposures release nothing
        for d in (SEALED_DAY, date(2024, 10, 28), date(2026, 11, 27)):
            with pytest.raises(P.ProtectedWindow):
                P.assert_permitted(sym, d, d)
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted("VIX", date(2026, 11, 27), date(2026, 11, 27), release="VIX-2026-H2-FOR-QQQ-SUPPORT-BREAK-v1")


def test_the_cyborg_store_is_named_on_the_2026_h2_window_of_each_family_and_unlocks_nothing():
    for fam, key in CYBORG_IDS.items():
        (e,) = [x for x in P.exposures(fam) if x["id"] == key]
        assert (e["from"], e["to"]) == ("2026-11-02", "2028-01-31") and "row 2343" in e["registry"] and "a4858a9e7666" in e["registry"]
        assert "2026-12-06" in e["owner"] and "Research use is not granted" in e["consequence"]
        reasons = {(a, b): why for a, b, why in P.windows(fam)}
        desk = [DESK_IDS["index_h2"]] if fam == "index" else [DESK_IDS["context"]] if fam == "context" else []
        assert reasons[H2] == f"{P.H2_2026[2]}; exposed, not released: " + ", ".join(desk + [key] + ([VIX_H2] if fam == "index" else []))
        assert all(key not in why for span, why in reasons.items() if span != H2)      # it starts after every sealed holdout
    assert [e["id"] for e in P.exposures("gold")] == [CYBORG_IDS["gold"]]
    assert [e["id"] for e in P.exposures("context")] == [DESK_IDS["context"], CYBORG_IDS["context"]]
    assert "exposed" not in dict(((a, b), why) for a, b, why in P.windows("gold"))[("2026-07-01", "2026-10-30")]   # the sealed MGC holdout
    for sym in ("AAPL", "NVDA", "NEM", "GOLD", "SPY", "QQQ", "MGC", "XAUUSD", "M2K"):   # a stored day stays refused for every family
        with pytest.raises(P.ProtectedWindow):
            P.assert_permitted(sym, date(2026, 11, 2), date(2026, 12, 4))
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted_each(["AAPL", "NVDA"], date(2026, 11, 2), date(2026, 11, 2))


def test_the_desk_live_cache_is_recorded_on_each_window_it_touches_and_unlocks_nothing():
    spans = {"index_h1": ("2026-01-03", "2026-06-30"), "index_h2": ("2026-07-01", "2028-01-31"), "context": ("2026-07-01", "2028-01-31")}
    for k, key in DESK_IDS.items():
        fam = "context" if k == "context" else "index"
        (e,) = [x for x in P.exposures(fam) if x["id"] == key]
        assert (e["from"], e["to"]) == spans[k] and "row 2403" in e["registry"] and "f46508696888" in e["registry"]
        assert e["owner"].startswith("2026-12-11") and "Research use is not granted" in e["consequence"]
        assert "data/desk/live_cache" in e["exposed"]
    assert DESK_IDS["index_h1"] in dict(((a, b), why) for a, b, why in P.windows("index"))[("2026-01-03", "2026-06-30")]
    assert not any(k.startswith("ARCA-DESK") for k in P.EXPOSURES if P.EXPOSURES[k]["family"] == "gold")
    for sym, d in (("SPY", date(2026, 3, 2)), ("QQQ", date(2026, 8, 3)), ("SPY", date(2026, 12, 10)), ("NVDA", date(2026, 8, 3))):
        with pytest.raises(P.ProtectedWindow):
            P.assert_permitted(sym, d, d)


def test_every_exposure_lies_inside_a_protected_window_of_its_family():
    for k, e in P.EXPOSURES.items():
        assert e["start"] <= e["end"], k
        assert any(a <= e["start"] and e["end"] <= b for a, b, _ in P.FAMILIES[e["family"]]), k


def test_window_dates_and_describe_are_unchanged():
    assert [(a, b) for a, b, _ in P.windows("index")] == [
        ("2022-11-01", "2023-10-31"), ("2023-11-01", "2024-10-31"), ("2026-01-03", "2026-06-30"), ("2026-07-01", "9999-12-31")]
    assert P.describe("index") == ("2022-11-01..2023-10-31, 2023-11-01..2024-10-31, 2026-01-03..2026-06-30, "
                                   "2026-07-01..onward")


def test_operator_holdouts_stay_pairs_and_exposures_sit_beside_them(tmp_path):
    from src.research import arca_operator_bridge as bridge
    spans = bridge.sealed_holdouts()
    assert spans and all(isinstance(s, list) and len(s) == 2 for s in spans)   # the operator refuses any other shape
    side = bridge.sealed_holdout_exposures()
    assert [x["id"] for x in side] == ([DESK_IDS["context"], CYBORG_IDS["context"], CYBORG_IDS["gold"], VIX_RESERVED,
                                        DESK_IDS["index_h1"]] + EXPOSURE_IDS + [DESK_IDS["index_h2"], CYBORG_IDS["index"], VIX_H2])
    assert [x["sealed_spans"] for x in side if x["id"] == VIX_RESERVED] == [[list(RESERVED)]]
    assert [x["sealed_spans"] for x in side if x["id"] == VIX_H2] == [[list(H2)]]
    assert all(x["sealed_spans"] == [["2026-01-03", "2026-06-30"]] for x in side if x["id"] in EXPOSURE_IDS)
    assert all(x["sealed_spans"] == [list(H2)] for x in side if x["id"] in CYBORG_IDS.values())      # 2026-H2 only, no sealed holdout
    path = bridge.write_sealed_holdouts(tmp_path)
    assert json.loads(path.read_text()) == spans
    assert json.loads((tmp_path / "sealed_holdout_exposures.json").read_text()) == side


def test_the_catalog_shows_the_exposure_with_unchanged_dates():
    from src.data_acquisition import catalog
    wins = catalog.build(rows=[], futures={"datasets": []})["protected_windows"]
    sealed = [w for w in wins if w["family"] == "index" and w["from"] == "2026-01-03"]
    assert len(sealed) == 1 and sealed[0]["to"] == "2026-06-30" and "INDEX-2026H1-DAILY-EXPOSURE-1" in sealed[0]["reason"]
    assert [(w["family"], w["from"], w["to"]) for w in wins] == [
        (f, str(a), None if b.year == 9999 else str(b)) for f, spans in P.FAMILIES.items() for a, b, _ in sorted(spans)]


def test_the_proposal_checker_notes_trackers_and_exposures():
    sys.path.insert(0, str(ROOT / "scripts/research"))
    import check_proposal
    notes = check_proposal.sealed_notes({"TQQQ", "AAPL", "GOLD", "mgc"})
    assert any(n.startswith("Sealed: TQQQ 2022-11-01..2023-10-31") for n in notes)
    assert any(n.startswith("Sealed: gold ") for n in notes) and any(n.startswith("Sealed: MGC ") for n in notes)
    assert not any("AAPL" in n for n in notes)
    for k in EXPOSURE_IDS + [VIX_RESERVED, VIX_H2]:       # each exposure of the index family is noted once
        assert sum(n.startswith(f"Exposed, not released: {k} ") for n in notes) == 1
    assert check_proposal.sealed_notes({"AAPL"}) == []
