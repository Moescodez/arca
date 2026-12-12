"""Synthetic regressions for the new bounded ES research driver."""
import pandas as pd

from src.research.es_market_discovery import precursor_outcome
from src.research.nq_market_discovery import _detailed_outcome, _session_levels, _add_causal_volatility_regime


def frame():
    return pd.DataFrame({
        "session_end_date": ["2026-01-02"]*13, "selected_contract": ["ESH6"]*13,
        "bar_end_utc": pd.date_range("2026-01-02T15:00Z",periods=13,freq="5min"),
        "close": [100.]*13, "high": [100.5]*13, "low": [99.5]*13, "atr14": [1.]*13,
    })


def test_precursor_includes_sideways_losses_and_ambiguity():
    f=frame()
    assert precursor_outcome(f,0,"BULLISH")["state"] == "NEITHER"
    f.loc[1,"low"]=98.9
    f.loc[2,"high"]=102.1
    result=precursor_outcome(f,0,"BULLISH")
    assert result["state"] == "ADVERSE" and result["success"]==0
    f.loc[1,"high"]=102.1
    result=precursor_outcome(f,0,"BULLISH")
    assert result["state"] == "AMBIGUOUS" and result["success"]==0
    f.loc[1,"low"]=99.5
    assert precursor_outcome(f,0,"BULLISH")["success"]==1


def test_precursor_session_boundary_and_zero_baseline():
    f=frame()
    f.loc[1:,"high"]=99.9
    f.loc[1:,"low"]=99.8
    assert precursor_outcome(f,0,"BULLISH")["mfe_atr"]==0
    assert _detailed_outcome(f,0,"BULLISH",12)["mfe_atr"]==0
    f.loc[12,"session_end_date"]="2026-01-05"
    assert precursor_outcome(f,0,"BULLISH")["state"]=="CENSORED"


def test_volatility_reference_is_strictly_prior_and_roll_reset():
    f=pd.DataFrame({"selected_contract":["ESH5"]*65+["ESM5"]*2,"atr14":[1.]*63+[2.,1.,2.,2.]})
    out=_add_causal_volatility_regime(f)
    assert out.loc[63,"causal_volatility_ratio"]==2.
    assert out.loc[63,"causal_volatility_regime"]=="HIGH"
    assert out.loc[65:,"causal_volatility_regime"].eq("UNKNOWN").all()


def test_prior_levels_do_not_bridge_contract_roll():
    f=pd.DataFrame({"session_end_date":["2025-03-17","2025-03-18","2025-03-19"],
                    "selected_contract":["ESH5","ESH5","ESM5"],"high":[1.,2.,3.],"low":[0.,1.,2.],
                    "bar_start_et":pd.to_datetime(["2025-03-17 09:30","2025-03-18 09:30","2025-03-19 09:30"]).tz_localize("America/New_York")})
    levels=_session_levels(f)
    assert levels.loc[1,"previous_session_high"]==1.
    assert pd.isna(levels.loc[2,"previous_session_high"])
