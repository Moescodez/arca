from src.backtest.futures_candidate_specs import build_futures_candidate_specs
from src.backtest.orb_fvg_spec import build_orb_fvg_spec


FROZEN_ORB_HASH = "c13673396cfa43a4178388dff6d847c9963d37c6fc24ee40bf0784ecd1aacf2a"


def test_three_candidates_are_preregistered_and_non_executable():
    specs = build_futures_candidate_specs()
    assert len(specs) == 3
    assert len({row["candidate_id"] for row in specs}) == 3
    assert all(row["status"] == "preregistered_unbacktested" for row in specs)
    assert all(row["broker_execution_enabled"] is False for row in specs)
    assert all(row["validation"]["optimization"] == "none" for row in specs)
    assert all(row["spec_sha256"] for row in specs)


def test_frozen_orb_fvg_hash_is_unchanged():
    assert build_orb_fvg_spec()["spec_sha256"] == FROZEN_ORB_HASH
