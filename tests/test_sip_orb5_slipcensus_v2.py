"""Synthetic checks of the SIP-ORB5-SLIPCENSUS-v2 merged book (no market data)."""
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/research"))
sys.path.insert(0, str(ROOT))

import sip_orb5_slipcensus_v2_run as V2  # noqa: E402

N = float("nan")


def r(ts, v, fi, bid, ask, bsz, asz, action="A", price=N, size=N):
    return (ts, v, fi, action, price, size, bid, ask, bsz, asz)


def test_merged_buy_takes_cheapest_venue_first_and_deducts_per_venue():
    recs = [r(0, 0, 0, 9.99, 10.01, 100, 100), r(1, 1, 0, 9.99, 10.00, 100, 50),
            r(5, 1, 1, 9.99, 10.00, 100, 50)]                     # same ITCH level re-printed: not reused
    b = V2.Book(recs, [])
    xt = [0, 0]
    got, vwap, over, _ = b.buy(2, 10, 10.01, 120, False, xt)
    assert got == 120
    assert math.isclose(vwap, (50 * 10.00 + 70 * 10.01) / 120)
    assert over is True


def test_crossed_state_is_skipped_and_counted():
    recs = [r(0, 0, 0, 10.05, 10.06, 100, 100), r(0, 1, 0, 9.98, 10.00, 100, 100),   # PILLAR bid 10.05 > ITCH ask 10.00
            r(10, 0, 1, 9.99, 10.01, 100, 100)]
    b = V2.Book(recs, [])
    xt = [0, 0]
    got, vwap, _o, _l = b.buy(1, 20, 10.02, 100, False, xt)
    assert got == 100 and math.isclose(vwap, 10.00)               # fills only after the cross clears, at the ITCH ask
    assert xt[1] > 0


def test_halt_blocks_fills():
    recs = [r(0, 0, 0, 9.99, 10.00, 100, 100), r(5, 0, 1, 9.99, 10.00, 100, 100)]
    b = V2.Book(recs, [(0, 100)])
    got, vwap, _o, _l = b.buy(1, 20, 10.02, 100, False, [0, 0])
    assert got == 0 and vwap is None


def test_round_lot_trade_set():
    recs = [r(0, 0, 0, 9.99, 10.00, 100, 100, "T", 10.0, 50), r(1, 1, 0, 9.99, 10.00, 100, 100, "T", 10.0, 100)]
    b = V2.Book(recs, [])
    assert b.trades == [(1, 10.0, 100)]
