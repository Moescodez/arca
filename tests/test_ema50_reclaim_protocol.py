"""Synthetic checks for the preregistered follow-up; no market prices loaded."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from src.research.experiment_registry import read_registry
from src.research.nq_market_discovery import (
    _add_causal_volatility_regime, _control_candidates, _detailed_outcome,
)

OUT = Path(__file__).resolve().parents[1] / "reports/futures/ema50_failed_breakout_reclaim/v1"


def fixture_frame(market):
    base = {"instrument": market, "session_end_date": "2024-11-05",
            "clock_bin_30m": 2, "volume_state": "NORMAL",
            "causal_volatility_regime": "NORMAL", "15m_trend_state": "UP"}
    rows = [dict(base) for _ in range(9)]
    rows[0]["session_end_date"] = "2024-11-04"
    rows[2]["session_end_date"] = "2024-11-04"  # Same session rejected.
    rows[3]["clock_bin_30m"] = 3
    rows[4]["volume_state"] = "UNKNOWN"
    rows[5]["causal_volatility_regime"] = "HIGH"
    rows[6]["15m_trend_state"] = "DOWN"
    rows[7]["volume_state"] = "HIGH"  # Availability, not volume magnitude, matched.
    return pd.DataFrame(rows)


@pytest.mark.parametrize("market", ["ES", "NQ", "RTY"])
def test_same_matching_acceptance_and_rejections(market):
    frame = fixture_frame(market)
    result = _control_candidates(frame, {"evidence": {"bar_index": 0}}, "level", {0, 8})
    # Independently enumerated expected rows: 8 is otherwise valid but occupied.
    assert result.index.tolist() == [1, 7]


def test_matching_ignores_future_labels():
    frame = fixture_frame("ES")
    event = {"evidence": {"bar_index": 0}}
    before = _control_candidates(frame, event, "level", {0, 8}).index.tolist()
    frame["future_success"] = [True, False, True, False, True, False, True, False, True]
    frame["mfe_atr"] = np.arange(len(frame)) * 100
    assert _control_candidates(frame, event, "level", {0, 8}).index.tolist() == before


def test_volatility_uses_only_prior_contract_history():
    frame = pd.DataFrame({"atr14": [2.] * 70 + [4.] * 65,
                          "selected_contract": ["A"] * 70 + ["B"] * 65})
    original = _add_causal_volatility_regime(frame)
    assert original.loc[62, "causal_volatility_regime"] == "UNKNOWN"
    assert original.loc[63, "causal_volatility_ratio"] == 1
    assert original.loc[70:132, "causal_volatility_regime"].eq("UNKNOWN").all()
    assert original.loc[133, "causal_volatility_ratio"] == 1
    altered = frame.copy()
    altered.loc[64:, "atr14"] = 999.
    pd.testing.assert_frame_equal(
        original.loc[:63], _add_causal_volatility_regime(altered).loc[:63]
    )


@pytest.mark.parametrize("boundary", ["none", "session", "contract"])
def test_full_horizon_barriers_and_boundaries(boundary):
    frame = pd.DataFrame({"close": [100.] * 13, "high": [100.] * 13,
                          "low": [100.] * 13, "atr14": [1.] * 13,
                          "session_end_date": ["2024-11-04"] * 13,
                          "selected_contract": ["ESZ4"] * 13})
    frame.loc[1, "high"] = 101.1
    frame.loc[2, "low"] = 98.8
    if boundary == "session":
        frame.loc[12, "session_end_date"] = "2024-11-05"
    if boundary == "contract":
        frame.loc[12, "selected_contract"] = "ESH5"
    outcome = _detailed_outcome(frame, 0, "BULLISH", 12)
    if boundary == "none":
        assert outcome["state"] == "CONTINUATION"
        assert outcome["mfe_atr"] == 1.1
        assert outcome["mae_atr"] == 1.2
        assert outcome["time_to_continuation_bars"] == 1
        assert outcome["time_to_reversal_bars"] == 2
    else:
        assert outcome["state"] == "CENSORED"
        assert outcome["horizon_observed"] == 11


def test_three_registrations_bound_without_outcomes():
    raw = (OUT / "protocol.json").read_bytes()
    protocol = json.loads(raw)
    receipt = json.loads((OUT / "registration_receipt.json").read_text())
    inventory = json.loads((OUT / "data_inventory.json").read_text())
    digest = hashlib.sha256(raw).hexdigest()
    assert digest == receipt["protocol_file_sha256"]
    assert protocol["status"] == "PREREGISTERED_AWAITING_DATA_ADMISSION"
    assert protocol["data"]["admitted_at_registration"] is False
    assert inventory["additional_common_admitted_development_sessions"] == []
    assert inventory["markets"]["ES"]["outside_completed_cycles"] == ["2026-01-05"]
    assert inventory["markets"]["NQ"]["outside_completed_cycles"] == []
    assert inventory["markets"]["RTY"]["outside_completed_cycles"] == []
    # The immutable registration receipt predates outcomes. Later authorized
    # execution may append outcomes without changing these three registrations.
    rows = [x for x in read_registry() if x.get("spec_sha256") == digest
            and x["event_type"] == "experiment_registration"]
    assert len(rows) == 3
    assert {x["instrument"] for x in rows} == {"ES", "NQ", "RTY"}
    assert all(x["event_type"] == "experiment_registration" and x["outcome"] is None for x in rows)
    root = OUT.parents[3]
    for path, expected in protocol["source_bindings"].items():
        assert hashlib.sha256((root / path).read_bytes()).hexdigest() == expected
