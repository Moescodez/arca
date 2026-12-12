"""The Dow joins the index family. Owner 2026-12-03: "seal the Dow with the index family".

Every check uses dates only, and no bars are read.
"""
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from src.data_acquisition import protected as P

ROOT = Path(__file__).resolve().parents[1]
SEALED_DAY = date(2026, 3, 2)          # inside the sealed index validation window 2026-01-03..06-30
QQQ_2026 = "QQQ-2026-PATTERN-EXPLORATION-v1"
# Written out in full, so that dropping a symbol from DOW_COMPLEX fails this file
DOW = frozenset({"YM", "MYM", "DJI", "DJIA", "DIA", "UDOW", "DDM", "DOG", "DXD", "SDOW", "DJX", "DJXW"})
# The first and last day of every index window, and the first protected day of 2026-H2
WINDOW_EDGES = [date(2022, 11, 1), date(2023, 10, 31), date(2023, 11, 1), date(2024, 10, 31), date(2026, 1, 3),
                date(2026, 6, 30), date(2026, 7, 1)]


def test_the_dow_list_is_pinned():
    assert len(P.DOW_COMPLEX) == len(set(P.DOW_COMPLEX)) == len(DOW) == 12
    assert set(P.DOW_COMPLEX) == DOW
    assert not DOW & {s for group in P.INDEX_TRACKERS.values() for s in group}


@pytest.mark.parametrize("sym", sorted(DOW) + ["dia", "ym"])
def test_the_dow_takes_every_index_window(sym):
    assert P.family(sym) == "index"
    for d in WINDOW_EDGES:
        with pytest.raises(P.ProtectedWindow):
            P.assert_permitted(sym, d, d)
    P.assert_permitted(sym, date(2024, 11, 1), date(2026, 1, 2))     # the span between the index windows stays open
    P.assert_permitted(sym, date(2010, 1, 4), date(2022, 10, 31))    # and so does the history before them


@pytest.mark.parametrize("sym", ["DD", "DOW", "NDOW", "DJD", "EDOW", "DYLG", "DOGG"])
def test_namesakes_and_other_dow_funds_stay_context(sym):
    # DD is DuPont, DOW is Dow Inc. and NDOW is an unrelated ETF; the rest do not track the index day by day
    assert P.family(sym) == "context"
    P.assert_permitted(sym, SEALED_DAY, SEALED_DAY)


def test_each_refuses_the_dow_inside_a_snapshot_and_passes_its_namesakes():
    with pytest.raises(P.ProtectedWindow) as exc:
        P.assert_permitted_each(["AAPL", "DIA", "DOW", "UDOW1"], SEALED_DAY, SEALED_DAY)
    msg = str(exc.value)
    assert msg.startswith("2 of 4 instruments refused: ")
    refused = msg.split("instruments refused: ", 1)[1].split(" | ")
    assert [r.split(" ", 1)[0] for r in refused] == ["DIA", "UDOW1"]
    assert refused[1].startswith("UDOW1 (adjusted root of UDOW): ")
    assert P.assert_permitted_each(["DD", "DOW", "AAPL"], SEALED_DAY, SEALED_DAY) == {
        "AAPL": "context", "DD": "context", "DOW": "context"}


def test_qqq_releases_do_not_extend_to_the_dow():
    for sym in ("DIA", "YM", "UDOW", "DJX"):
        with pytest.raises(P.ProtectedWindow):
            P.assert_permitted(sym, SEALED_DAY, SEALED_DAY, release=QQQ_2026)


def test_every_tradingview_index_future_is_index_family():
    # configs/tradingview_research_v1.json listed YM and MYM as index futures while the guard had them as context
    cfg = json.loads((ROOT / "configs/tradingview_research_v1.json").read_text())
    assert {"YM", "MYM"} <= set(cfg["index_futures"])
    assert [s for s in cfg["index_futures"] if P.family(s) != "index"] == []


def test_the_proposal_checker_seals_the_dow_and_not_dow_inc():
    sys.path.insert(0, str(ROOT / "scripts/research"))
    import check_proposal
    notes = check_proposal.sealed_notes({"YM", "dia"})
    assert any(n.startswith("Sealed: YM 2022-11-01..2023-10-31") for n in notes)
    assert any(n.startswith("Sealed: DIA 2022-11-01..2023-10-31") for n in notes)
    assert any(n.startswith("Exposed, not released: INDEX-FAMILY-DOW-SEALED-1 (2026-01-03..2026-06-30). Not clean for "
                            "any daily-horizon Dow rule.") for n in notes)
    assert check_proposal.sealed_notes({"DOW", "DD"}) == []
