"""Synthetic evidence of existing defects; never opens research partitions.

Strict xfails document desired behavior without silently changing frozen code.
"""

import pytest

from src.backtest.funded_account_compliance import ComplianceTracker, EquityRange
from src.risk.portfolio_simulator import run_portfolio_simulation


@pytest.mark.xfail(strict=True, reason='AUD-01: frozen v2 accepts non-finite equity; fixed in opt-in compliance v3 (test_funded_account_compliance_v3.py)')
def test_compliance_must_reject_nan():
    tracker = ComplianceTracker()
    with pytest.raises(ValueError):
        tracker.observe(EquityRange('2026-01-01T10:00:00Z', '2026-01-01', float('nan'), float('nan')))


# AUD-02 is fixed by src/research/_registry_guard.py. Its thread-barrier reproduction cannot pass under any
# correct lock (the barrier forces two simultaneous reads), so it is replaced by the process-race tests
# in tests/test_registry_guard.py.


@pytest.mark.xfail(strict=True, reason='AUD-03: portfolio shocks multiply largest weight by name count')
def test_uniform_market_shock_uses_total_invested_weight():
    result = run_portfolio_simulation(['A', 'B'], weights={'A': .9, 'B': .1})
    assert result['scenario_results']['market_down_5pct'] == -5.0


@pytest.mark.xfail(strict=True, reason='AUD-04: frozen v2 labels an empty path SURVIVED; fixed in opt-in compliance v3 (test_funded_account_compliance_v3.py)')
def test_empty_equity_path_cannot_establish_survival():
    from src.backtest.funded_account_compliance import replay_account_risk
    assert replay_account_risk([])['status'] != 'SURVIVED'
