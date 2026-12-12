import ast
import socket
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.desk import options_math as om

ROOT = Path(__file__).resolve().parents[1]


def test_bs_reference_values():
    # Hull reference: S=K=100, T=1y, r=5%, sigma=20%: call delta 0.6368, N(d2) 0.5596
    g = om.greeks(100, 100, 365, 0.20, "call", 0.05)
    assert g["delta"] == pytest.approx(0.6368, abs=1e-4) and g["label"].startswith("MODEL")
    assert om.greeks(100, 100, 365, 0.20, "put", 0.05)["delta"] == pytest.approx(-0.3632, abs=1e-4)
    assert om.risk_neutral_itm_probability(100, 100, 365, 0.20, "call", 0.05)["probability_itm_at_expiry"] == pytest.approx(0.5596, abs=1e-4)
    p = om.risk_neutral_itm_probability(100, 100, 365, 0.20, "put", 0.05)
    assert p["probability_itm_at_expiry"] == pytest.approx(0.4404, abs=1e-4) and "not a forecast" in p["label"]


def test_unusable_model_inputs_return_none():
    assert om.greeks(100, 100, 0, 0.2, "call", 0.05) is None
    assert om.risk_neutral_itm_probability(100, 100, 30, 9.0, "call", 0.05) is None
    assert om.long_option_profile(100, 100, 0, "call") is None


def test_breakeven_profile():
    c = om.long_option_profile(50.0, 52.0, 0.40, "call")
    assert c["breakeven_at_expiry"] == 52.4 and c["move_to_breakeven_pct"] == 4.8 and c["premium_at_risk_per_contract_usd"] == 40.0
    p = om.long_option_profile(50.0, 48.0, 0.40, "put")
    assert p["breakeven_at_expiry"] == 47.6 and p["move_to_breakeven_pct"] == -4.8


def test_spread_and_required_win_rate():
    assert om.spread_pct_of_mid(0.40, 0.44) == pytest.approx(9.52, abs=0.01)
    assert om.spread_pct_of_mid(0.44, 0.40) is None
    assert om.required_win_rate(100, 50) == pytest.approx(0.3333, abs=1e-4)


def test_quote_gate_reused_and_fails_closed():
    now = datetime(2026, 11, 23, 16, 0, tzinfo=timezone.utc)
    base = {"contract": "TQQQ X", "source": "MANUAL_OBSERVATION", "fetched_at": now.isoformat(), "open_interest": 500}
    assert om.quote_quality({**base, "bid": 0.45, "ask": 0.40}, now=now)["status"] == "REJECTED"   # crossed
    assert om.quote_quality({**base, "bid": 0.30, "ask": 0.40}, now=now)["status"] == "REJECTED"   # spread > 10%
    assert om.quote_quality(None, now=now)["status"] == "REJECTED"
    tv = om.quote_quality({**base, "source": "tradingview_mcp", "bid": 0.40, "ask": 0.42}, now=now)
    assert "not stored" in tv["storage"]


def test_debit_vertical_pricing_reused():
    out = om.debit_vertical({"strike": 50, "bid": 0.80, "ask": 0.84}, {"strike": 52, "bid": 0.40, "ask": 0.43}, "call")
    assert out["status"] == "PRICED" and out["natural_debit"] == pytest.approx(0.44) and out["max_loss_usd"] == pytest.approx(44.0)


def test_no_network_during_desk_calls(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network call attempted")
    monkeypatch.setattr(socket, "socket", refuse)
    from src.desk import risk
    risk.risk_check("long_call", premium=0.2)
    om.greeks(50, 50, 30, 0.6, "call", 0.04)


def test_desk_package_imports_no_frozen_or_automation_modules():
    banned = ("c1_", "paper_execution", "tradingview_workflow", "experiment_registry", "registry_closures")
    for path in (ROOT / "src/desk").glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
                assert not any(b in n for n in names for b in banned), f"{path.name} imports {names}"
    code = "import src.desk.risk, src.desk.options_math, sys; print(any(m for m in sys.modules if 'c1_' in m or 'tradingview_workflow' in m or 'experiment_registry' in m))"
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"
