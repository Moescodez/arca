"""Synthetic checks of the ALPHA-SCAN v2 power-count helpers (no market data is read)."""
import importlib.util
import math
from datetime import date
from pathlib import Path

import numpy as np

from src.research import pre_earn_drift as pe

ROOT = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("alpha_scan_power_counts",
                                               ROOT / "scripts" / "research" / "alpha_scan_power_counts.py")
apc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(apc)


def test_filing_maps_to_session_with_1550_cutoff_and_early_close():
    days = [date(2025, 11, 26), date(2025, 11, 28), date(2025, 12, 1)]          # 11-28 closes at 13:00
    close = np.array([pe.et_ms(days[0], 16, 0), pe.et_ms(days[1], 13, 0), pe.et_ms(days[2], 16, 0)], np.int64)
    acc = np.array([pe.et_ms(days[0], 15, 49), pe.et_ms(days[0], 15, 50), pe.et_ms(date(2025, 11, 27), 9, 0),
                    pe.et_ms(days[1], 12, 49), pe.et_ms(days[1], 12, 50)], np.int64)
    assert apc.map_sessions(acc, close, apc.EVENT_CUTOFF_MS).tolist() == [0, 1, 1, 1, 2]


def test_effective_cluster_size_weights_large_blocks():
    assert apc.effective_cluster_size([10, 10, 10]) == 10
    assert math.isclose(apc.effective_cluster_size([1, 19]), (1 + 361) / 20)
    assert apc.effective_cluster_size([0, 0]) == 0.0


def test_mde_grows_with_rho_and_shrinks_with_n():
    blocks = [50] * 17
    low, high = apc.event_mde(850, blocks, 1310.0, 0.01), apc.event_mde(850, blocks, 1310.0, 0.10)
    assert low["MDE_bps"] < high["MDE_bps"]
    assert apc.event_mde(1700, [100] * 17, 1310.0, 0.0)["MDE_bps"] < low["MDE_bps"]
    assert low["G"] == 17 and math.isclose(low["DEFF"], 1 + 49 * 0.01, rel_tol=1e-6)


def test_multiplier_is_bh_first_step_plus_power():
    k = apc.multiplier(10_000)
    assert math.isclose(k, 1.834 + 0.8416, abs_tol=0.01)


def test_sharpe_mde_uses_non_overlapping_periods():
    out = apc.sharpe_mde(362)
    assert out["P"] == 72
    assert math.isclose(out["MDE_sharpe_annual"], out["k"] / math.sqrt(72) * math.sqrt(252 / 5), rel_tol=1e-3)


def test_blocks_and_verdict():
    assert apc.blocks_of(np.array([23, 42, 43, 62]), 23, 70) == [2, 2, 0]   # blocks 23-42, 43-62, 63-70
    assert apc.verdict(59, 17, 10.0, 150.0, 10).startswith("DROP (n")
    assert apc.verdict(500, 9, 10.0, 150.0, 10).startswith("DROP (clusters")
    assert apc.verdict(500, 17, 301.0, 150.0, 10).startswith("DROP (MDE")
    assert apc.verdict(500, 17, 300.0, 150.0, 10) == "SURVIVES"


def test_block_hac_adds_adjacent_block_overlap():
    # within: 2 blocks x 10*9 pairs at rho; adjacent: 2 x 10*10 pairs at rho/4; n = 20
    assert math.isclose(apc.deff_hac([10, 10], 0.1), 1 + (2 * 90 * 0.1 + 2 * 100 * 0.025) / 20)
    assert apc.deff_hac([10, 0, 10], 0.1) == 1 + (2 * 90 * 0.1) / 20       # non-adjacent blocks add nothing
    out = apc.event_mde(850, [50] * 17, 1310.0, 0.046)
    assert out["uses"] == "DEFF_HAC" and out["DEFF_HAC"] > out["DEFF"]
