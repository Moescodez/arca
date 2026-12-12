"""Independent oracle checks deliberately avoid the study's calculations."""
import pandas as pd
import pytest

from src.research.es_market_discovery_verify import close, reference_holm, reference_outcome


def test_independent_barrier_oracle_preserves_ambiguity_and_sideways():
    frame=pd.DataFrame({"session_end_date":["2026-01-02"]*3,"selected_contract":["ESH6"]*3,
                        "close":[100.]*3,"high":[100.,102.,101.],"low":[100.,99.,99.5],"atr14":[1.]*3})
    assert reference_outcome(frame,0,"BULLISH",2,2,1)["state"]=="AMBIGUOUS"
    frame.loc[1,"low"]=99.5
    assert reference_outcome(frame,0,"BULLISH",2,2,1)["state"]=="CONTINUATION"
    frame.loc[1,"high"]=101.
    assert reference_outcome(frame,0,"BULLISH",2,2,1)["state"]=="NEITHER"
    frame.loc[2,"session_end_date"]="2026-01-05"
    assert reference_outcome(frame,0,"BULLISH",2,2,1)["state"]=="CENSORED"


def test_independent_holm_and_mismatch_rejection():
    assert reference_holm([.01,.03,.04])==[.03,.06,.06]
    with pytest.raises(AssertionError):
        close(.5,.6)
    with pytest.raises(AssertionError):
        close(None,.5)
