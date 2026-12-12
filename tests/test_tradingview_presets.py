"""Preset registry and the G1 parity preset (engineering verification)."""
import dataclasses
import json
import pytest
from src.research import tradingview_presets as tp
from src.research import pine_lookahead as la
from src.research import g1_parity as gp


def test_every_registered_preset_verifies():
    for pid in tp.PRESETS:
        assert tp.get(pid).id == pid


def test_unregistered_changed_or_out_of_partition_presets_are_refused(monkeypatch):
    with pytest.raises(tp.PresetRefused):
        tp.get("TV-NOT-REGISTERED")
    g1 = tp.PRESETS["TV-MGC-G1-PARITY-v1"]
    monkeypatch.setitem(tp.PRESETS, "x", dataclasses.replace(g1, date_to="2026-01-02"))
    with pytest.raises(tp.PresetRefused, match="validation"):
        tp.get("x")
    monkeypatch.setitem(tp.PRESETS, "y", dataclasses.replace(g1, source_sha256="0" * 64))
    with pytest.raises(tp.PresetRefused, match="source changed"):
        tp.get("y")


def test_g1_pine_is_statically_clean_and_built_from_arca_evidence():
    g1 = tp.get("TV-MGC-G1-PARITY-v1")
    assert la.static_check(g1.source.read_text())["clean"]
    ref = gp.reference()
    assert ref["not_a_trial"] and ref["g1_verdict_unchanged"] == "CLOSED_NO_TIMING_EDGE"
    assert len(ref["eligible_sessions"]) == 238 and len(ref["signals"]) == 99 and ref["pine_sha256"] == g1.source_sha256
    assert ref["arca_decisions"] == {"LIQUIDITY_CAP_REJECTED": 3, "FILLED": 83, "FILTER_WIDE_ASIA": 99, "NO_SIGNAL": 40,
                                     "GAP_RULE": 6, "RISK_OR_LIQUIDITY_CAP": 13}
    assert g1.date_to == "2025-12-31" and g1.kind == "engineering_verification"


def test_export_tags_round_trip_into_the_parity_comparison():
    ref = gp.reference()
    a = ref["signals"][0]
    import pandas as pd
    se = int(pd.Timestamp(a["signal_end"]).value // 10**6)
    tag = f"G1 d={a['direction']} se={se} hi={a['asia_high']} lo={a['asia_low']} st={a['plan_stop']} pe={a['plan_entry']} atr=12.3 ct=MGCG2025"
    rows = [{"Type": "Entry short" if a["direction"] < 0 else "Entry long", "Signal": tag, "Price USD": str(a["plan_entry"]),
             "Date and time": "x"}]
    sig = gp.signals_from_export(rows)
    assert sig[0]["session"] == a["session"]
    r = gp.compare(sig)
    assert r["exact"] == 1 and len(r["missing"]) == 98 and r["verdict"] == "PARITY_DIFFERENCES"


def test_xauusd_crosscheck_preset_reference_and_rule():
    from src.research import g1_xauusd_crosscheck as xc
    p = tp.get("TV-XAUUSD-G1-CROSSCHECK-v1")
    assert p.kind == "research_trial" and p.session == "ANY" and p.symbol == "OANDA:XAUUSD" and p.date_to == "2025-12-31"
    assert la.static_check(p.source.read_text())["clean"]
    ref = xc.reference()
    assert ref["pine_sha256"] == p.source_sha256 and len(ref["eligible_sessions"]) == 242 and len(ref["signals"]) == 98
    assert not ref["causal_problems"] and all(s["session"] <= "2025-12-31" for s in ref["signals"])
    import pandas as pd
    def tv(sig, shift=0, flip=False):
        return {"session": sig["session"], "direction": -sig["direction"] if flip else sig["direction"],
                "signal_end_ms": int(pd.Timestamp(sig["signal_end"]).value // 10**6) + shift,
                "asia_high": sig["asia_high"] + 0.05, "asia_low": sig["asia_low"], "plan_stop": sig["plan_stop"], "plan_entry": sig["plan_entry"]}
    all_tv = [tv(s) for s in ref["signals"]]
    assert xc.compare(all_tv)["verdict"] == "CROSSCHECK_CONSISTENT"
    partial = [tv(s, flip=i < 20) for i, s in enumerate(ref["signals"])]          # 78/98 = 0.80
    assert xc.compare(partial)["verdict"] == "CROSSCHECK_PARTIAL"
    assert xc.compare(all_tv[:50])["verdict"] == "CROSSCHECK_INCONSISTENT"      # 50/98
