"""The VIX complex joins the index family. Owner 2026-12-09: "Map the VIX complex to the index family in protected.py".

Every check uses dates only, and no bars are read.
"""
from datetime import date

import pytest

from src.data_acquisition import protected as P

# Written out in full, so that dropping a symbol from VIX_COMPLEX fails this file
VIX = frozenset({"VIX", "VIX1D", "VIX9D", "VXST", "VIX3M", "VXV", "VIX6M", "VXMT", "VVIX", "VX", "VXM", "VIXW",
                 "VXX", "VXXB", "VIXY", "VIXM", "VXZ", "VIIX", "UVXY", "SVXY", "SVIX", "UVIX", "ZIV", "XIV", "TVIX",
                 "SVOL", "VYLD"})
WINDOW_EDGES = [date(2022, 11, 1), date(2023, 10, 31), date(2023, 11, 1), date(2024, 10, 31), date(2026, 1, 3),
                date(2026, 6, 30), date(2026, 7, 1)]


def test_the_vix_list_is_pinned():
    assert len(P.VIX_COMPLEX) == len(set(P.VIX_COMPLEX)) == len(VIX) == 27
    assert set(P.VIX_COMPLEX) == VIX
    assert not VIX & set(P.DOW_COMPLEX)
    assert not VIX & {s for group in P.INDEX_TRACKERS.values() for s in group}


@pytest.mark.parametrize("sym", sorted(VIX) + ["vix", "svxy"])
def test_the_vix_complex_takes_every_index_window(sym):
    assert P.family(sym) == "index"
    for d in WINDOW_EDGES:
        with pytest.raises(P.ProtectedWindow):
            P.assert_permitted(sym, d, d)
    P.assert_permitted(sym, date(2024, 11, 1), date(2026, 1, 2))     # the span between the index windows stays open
    P.assert_permitted(sym, date(2010, 1, 4), date(2022, 10, 31))    # and so does the history before them


@pytest.mark.parametrize("sym", ["VXN", "VOLQ", "RVX", "VXD", "vxn"])
def test_other_volatility_indices_take_every_index_window(sym):   # owner 2026-12-09: "Map VXN, VOLQ, RVX, and VXD ... too"
    assert P.OTHER_VOL_INDICES == ("VXN", "VOLQ", "RVX", "VXD")
    assert P.family(sym) == "index"
    for d in WINDOW_EDGES:
        with pytest.raises(P.ProtectedWindow):
            P.assert_permitted(sym, d, d)
    P.assert_permitted(sym, date(2024, 11, 1), date(2026, 1, 2))
    P.assert_permitted(sym, date(2010, 1, 4), date(2022, 10, 31))


def test_assert_permitted_each_refuses_vix_in_a_mixed_list():
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted_each(["XLK", "SVXY"], date(2023, 1, 3), date(2023, 1, 6))
    P.assert_permitted_each(["XLK", "SVXY"], date(2021, 1, 4), date(2021, 1, 8))
