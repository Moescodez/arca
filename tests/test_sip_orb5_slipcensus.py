"""Synthetic checks of the SIP-ORB5-SLIPCENSUS-v1 fill walks (no market data)."""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/research"))
sys.path.insert(0, str(ROOT))

import sip_orb5_slipcensus_run as S  # noqa: E402

N = float("nan")


def rec(ts, action="A", price=N, size=N, bid=N, ask=N, bsz=N, asz=N):
    return (ts, action, price, size, bid, ask, bsz, asz)


def test_buy_walk_deducts_own_fills_and_respects_limit_and_tif():
    recs = [rec(0, bid=9.99, ask=10.00, bsz=100, asz=100),
            rec(5, bid=9.99, ask=10.00, bsz=100, asz=100),      # same level re-printed: no double count
            rec(6, bid=10.00, ask=10.02, bsz=100, asz=300),     # above the limit: skipped
            rec(8, bid=10.00, ask=10.01, bsz=100, asz=50),
            rec(20, bid=10.00, ask=10.01, bsz=100, asz=500)]    # after the TIF: ignored
    got, vwap, over = S.buy_walk(recs, arrive=1, until=10, limit=10.01, q=200)
    assert got == 150
    assert math.isclose(vwap, (100 * 10.00 + 50 * 10.01) / 150)
    assert over is True


def test_buy_walk_jump_over_limit_is_a_miss():
    recs = [rec(0, bid=10.05, ask=10.06, bsz=100, asz=100), rec(3, bid=10.06, ask=10.07, bsz=100, asz=100)]
    got, vwap, _ = S.buy_walk(recs, arrive=1, until=3, limit=10.02, q=100)
    assert got == 0 and vwap is None


def test_sell_walk_values_unsold_at_last_bid():
    recs = [rec(0, bid=9.50, ask=9.52, bsz=40, asz=100), rec(2, bid=9.48, ask=9.50, bsz=30, asz=100)]
    v = S.sell_walk(recs, arrive=1, q=100)
    assert math.isclose(v, (40 * 9.50 + 30 * 9.48 + 30 * 9.48) / 100)


def test_clustered_upper_bound_is_above_mean():
    vals = [("a", 0.02), ("a", 0.04), ("b", 0.05), ("b", 0.03), ("c", 0.01), ("c", 0.06)]
    m, up, g = S.clustered_upper(vals)
    assert g == 3 and up > m and math.isclose(m, 0.035)
