import pytest
from src.risk.scenario_validation import weighted_scenario_return as impact


def test_unequal_weights_cash_and_name_specific_shocks():
    assert impact({'A': .9, 'B': .1}, {'A': -5, 'B': -5}) == -5
    assert impact({'A': .3, 'B': .2}, {'A': -5, 'B': -5}) == -2.5
    assert impact({'A': .9, 'B': .1}, {'A': 0, 'B': -12}) == pytest.approx(-1.2)


@pytest.mark.parametrize('weights, shocks', [({}, {}), ({'A': 1}, {'B': -5}),
    ({'A': float('nan')}, {'A': -5}), ({'A': -1}, {'A': -5}),
    ({'A': 2}, {'A': -5}), ({'A': True}, {'A': -5}),
    ({'A': 1}, {'A': float('inf')}), ({'A': 1}, {'A': -101})])
def test_invalid_inputs(weights, shocks):
    with pytest.raises(ValueError):
        impact(weights, shocks)
