"""The market matrix must grade on R as well as dollars, cluster by session, and correct for multiplicity."""
import sys
from pathlib import Path

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_market_intelligence as mi  # noqa: E402


def unit(**overrides):
    base = {"trades": 100, "net_usd": 1000.0, "expectancy_r": 0.1, "stress_net_usd": 500.0, "net_without_best_usd": 400.0, "positive_thirds": 3}
    return {**base, **overrides}


def test_grades_need_sample_positive_r_costs_and_stability():
    assert mi.grade(unit()) == "EXPLORATORY_CANDIDATE"
    assert mi.grade(unit(trades=29)) == "INSUFFICIENT_SAMPLE"
    assert mi.grade(unit(expectancy_r=-0.02)) == "NO_EDGE_OBSERVED"  # dollars positive, R negative: sizing flattered it
    assert mi.grade(unit(stress_net_usd=-1.0)) == "FAILS_COSTS"
    assert mi.grade(unit(net_without_best_usd=-1.0)) == "FRAGILE"
    assert mi.grade(unit(positive_thirds=1)) == "FRAGILE"


def test_same_session_trades_count_as_one_cluster():
    # Two identical wins on one day and two identical losses on another: two clusters, not four observations.
    mean, t = mi.clustered_t([1.0, 1.0, -1.0, -1.0], ["d1", "d1", "d2", "d2"])
    assert mean == 0 and t == 0
    # When trades on a day move together, treating them as independent overstates the evidence.
    values = [1.0, 1.0, 1.0, 1.0, -1.0, -1.0, 1.0, 1.0]
    _, t_independent = mi.clustered_t(values, ["a", "b", "c", "d", "e", "f", "g", "h"])
    _, t_clustered = mi.clustered_t(values, ["d1", "d1", "d2", "d2", "d3", "d3", "d4", "d4"])
    assert 0 < t_clustered < t_independent


def test_holm_is_monotone_and_capped():
    adjusted = mi.holm({"a": 0.01, "b": 0.02, "c": 0.5})
    assert adjusted == {"a": 0.03, "b": 0.04, "c": 0.5}
    assert max(mi.holm({"x": 0.9, "y": 0.8}).values()) <= 1.0


def test_drawdown_is_peak_to_trough_on_closed_trades():
    assert mi.drawdown([100, -50, -80, 200, -10]) == 130
