"""The owner's live Desk risk config (not the pinned test copy)."""
import json
from pathlib import Path

from src.desk import risk

LIVE = Path(__file__).resolve().parents[1] / "configs/desk_risk_v1.json"


def test_owner_live_limit_is_400_and_valid():
    c = risk.load_config(LIVE)
    assert c["live_risk_limit_usd"] == 400 and c["technical_ceiling_usd"] == 400 and c["technical_budget_usd"] == 400
    assert "2026-11-29" in c["approval"] and "$400 risk per trade" in c["approval"]
    assert c["daily_loss_cap_usd"] is None and c["max_trades_per_day"] is None and c["account_size_usd"] == 1000
    d = risk.daily_check(5000.0, 12, config=c)
    assert d["verdict"] == "OK" and "no daily loss cap set" in d["notes"] and "no trades-per-day cap set" in d["notes"]


def test_live_limit_400_sizes_and_rejects_by_premium():
    c = risk.load_config(LIVE)
    ok = risk.risk_check("long_call", premium=2.50, config=c)          # $250 + fees: within $400
    assert ok["limit_usd"] == 400.0 and ok["verdict"] == "WITHIN_BUDGET"
    over = risk.risk_check("long_call", premium=4.10, config=c)        # $410 + fees: over
    assert over["verdict"] == "REJECTED_OVER_BUDGET"


def test_pinned_test_copy_is_unchanged():
    pinned = json.loads((Path(__file__).resolve().parent / "fixtures/desk_risk_pinned_for_tests.json").read_text())
    assert pinned["live_risk_limit_usd"] == 5 and pinned["technical_ceiling_usd"] == 50
