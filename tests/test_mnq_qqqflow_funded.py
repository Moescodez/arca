import hashlib
from pathlib import Path

import pytest

from src.paper_execution import account_sim as sim
from src.research import mnq_qqqflow_funded as funded

ROOT = Path(__file__).resolve().parents[1]
RULES = sim.load_rules(ROOT / "configs/tradeify/select_rules_2026-11-30.json")
# MNQ-C1 v2 forward protocol pin (reports/paper/forward/TF-PAPER-MNQ-C1-v2/FORWARD_CONFIG.json).
C1_PINNED_ACCOUNT_SIM = "fde09741fba4a956535d8bdc0ba1e8c6d08fb78e628b78be16e21ef9bd1596b5"


def _sequence():
    sessions = [f"2016-03-{d:02d}" for d in range(1, 29)]
    trades = [sim.TradeUnit(signal_id=str(i), session=s, side=-1, stop_ticks=8 + (i % 5),
                            gross_ticks=16 if i % 3 else -10, adverse_ticks=6 if i % 3 else 12, quantity=1,
                            liquidity_cap=None, tick_value_cents=50)
              for i, s in enumerate(sessions)]
    return sessions, trades


def test_account_sim_keeps_the_c1_protocol_pin():
    digest = hashlib.sha256((ROOT / "src/paper_execution/account_sim.py").read_bytes()).hexdigest()
    assert digest == C1_PINNED_ACCOUNT_SIM, "account_sim.py is pinned by MNQ-C1 v2; extend it from outside"


@pytest.mark.parametrize("size_label", ["100K", "300K"])
@pytest.mark.parametrize("policy", ["FLEX", "DAILY"])
@pytest.mark.parametrize("mode", ["fixed", "scaled"])
def test_default_denominator_equals_pinned_lifecycle(size_label, policy, mode):
    sessions, trades = _sequence()
    ours = funded.lifecycle(sessions, trades, RULES, size_label=size_label, policy=policy, mode=mode)
    pinned = sim.lifecycle(sessions, trades, RULES, size_label=size_label, policy=policy, mode=mode)
    assert ours.pop("risk_fraction_den") == 8
    assert ours == pinned


def test_denominator_reaches_sizing():
    sessions, trades = _sequence()
    runs = {den: funded.lifecycle(sessions, trades, RULES, size_label="300K", policy="FLEX", mode="scaled",
                                  risk_fraction_den=den) for den in (16, 12, 8)}
    assert [r["risk_fraction_den"] for r in runs.values()] == [16, 12, 8]
    assert len({r["max_drawdown_utilisation"] for r in runs.values()}) > 1
