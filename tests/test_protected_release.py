"""Owner release QQQ-2026-PATTERN-EXPLORATION-v1: scoped to QQQ, its window and callers that name it."""
from datetime import date

import pytest

from src.data_acquisition import protected as P

R = "QQQ-2026-PATTERN-EXPLORATION-v1"


def test_default_behaviour_unchanged():
    for inst in ("QQQ", "NQ", "MNQ", "SPY"):
        with pytest.raises(P.ProtectedWindow):
            P.assert_permitted(inst, date(2026, 3, 1), date(2026, 3, 31))
    P.assert_permitted("QQQ", date(2024, 11, 1), date(2026, 1, 2))


def test_release_is_scoped():
    P.assert_permitted("QQQ", date(2024, 11, 1), date(2026, 11, 26), release=R)         # 2 years, 12 and 6 months
    P.assert_permitted("qqq", date(2026, 5, 27), date(2026, 11, 26), release=R)
    for inst in ("NQ", "MNQ", "SPY", "ES"):
        with pytest.raises(P.ProtectedWindow):
            P.assert_permitted(inst, date(2026, 3, 1), date(2026, 3, 31), release=R)
    with pytest.raises(P.ProtectedWindow):                                                  # A1 window stays reserved
        P.assert_permitted("QQQ", date(2023, 11, 27), date(2026, 11, 26), release=R)
    with pytest.raises(P.ProtectedWindow):                                                  # nothing after the window
        P.assert_permitted("QQQ", date(2026, 11, 1), date(2026, 12, 31), release=R)
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted("QQQ", date(2026, 3, 1), date(2026, 3, 31), release="made-up")


def test_vix_release_is_scoped():
    V = "VIX-2026-H2-FOR-QQQ-SUPPORT-BREAK-v1"
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted("VIX", date(2026, 7, 1), date(2026, 11, 26))
    P.assert_permitted("VIX", date(2026, 7, 1), date(2026, 11, 26), release=V)
    # VIX takes the index windows since 2026-12-09 (owner: "Map the VIX complex to the index family"); the release covers
    # 2026-H2 only, so the study's original 2023-09-01..2026-11-26 read is refused now.
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted("VIX", date(2023, 9, 1), date(2026, 11, 26), release=V)
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted("VIX", date(2026, 7, 1), date(2026, 12, 5), release=V)
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted("QQQ", date(2026, 3, 1), date(2026, 3, 2), release=V)


def test_levels_only_release_is_scoped():
    L = "QQQ-2022-2024-LEVELS-ONLY-v1"
    P.assert_permitted("QQQ", date(1999, 3, 10), date(2024, 11, 1), release=L)
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted("QQQ", date(2023, 1, 1), date(2023, 2, 1))
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted("NQ", date(2023, 1, 1), date(2023, 2, 1), release=L)
    with pytest.raises(P.ProtectedWindow):
        P.assert_permitted("QQQ", date(2024, 11, 1), date(2026, 3, 1), release=L)   # 2026 needs its own release
