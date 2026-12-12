import copy
import inspect
import json

import pytest

from src.desk import risk

CFG = risk.load_config()
FEES = CFG["fees"]


def with_verticals(config=CFG):
    c = copy.deepcopy(config)
    c["instruments"]["enabled_structures"] = ["long_call", "long_put", "debit_call_vertical", "debit_put_vertical"]
    return c


def test_live_default_is_five_and_fifty_is_only_a_ceiling():
    assert CFG["live_risk_limit_usd"] == 5 and CFG["technical_ceiling_usd"] == 50 and CFG["technical_budget_usd"] == 50
    assert CFG["account_size_usd"] == 1000 and "pending my explicit approval" in CFG["approval"]


def test_live_limit_may_never_exceed_ceiling(tmp_path):
    bad = tmp_path / "c.json"
    bad.write_text(json.dumps({**CFG, "live_risk_limit_usd": 60}))
    with pytest.raises(ValueError, match="ceiling"):
        risk.load_config(bad)
    assert "risk_per_trade_usd" not in CFG


def test_default_mode_is_live():
    assert inspect.signature(risk.risk_check).parameters["mode"].default == "live"
    out = risk.risk_check("long_call", premium=0.04)
    assert out["mode"] == "live" and out["limit_usd"] == 5.0 and out["limit_source"] == "live_risk_limit_usd"


def test_no_caller_can_pass_a_limit():
    params = inspect.signature(risk.risk_check).parameters
    assert not {"budget", "limit", "risk_per_trade_usd", "live_risk_limit_usd"} & set(params)
    with pytest.raises(TypeError):
        risk.risk_check("long_call", premium=0.2, budget=500)
    assert risk.risk_check("long_call", premium=0.2, mode="aggressive")["verdict"] == "REJECTED_INVALID_INPUT"


def test_live_limit_five_dollars():
    assert risk.risk_check("long_call", premium=0.04, config=CFG)["max_contracts"] == 1        # $4.09
    over = risk.risk_check("long_call", premium=0.05, config=CFG)                              # $5.09
    assert over["verdict"] == "REJECTED_OVER_BUDGET" and over["max_contracts"] == 0
    assert risk.risk_check("long_put", premium=0.49, config=CFG)["verdict"] == "REJECTED_OVER_BUDGET"


def test_paper_mode_uses_technical_budget_and_never_rounds_up():
    ok = risk.risk_check("long_put", premium=0.49, mode="paper", config=CFG)
    assert ok["verdict"] == "WITHIN_BUDGET" and ok["max_contracts"] == 1 and ok["position_max_loss_usd"] <= 50
    assert risk.risk_check("long_put", premium=0.50, mode="paper", config=CFG)["verdict"] == "REJECTED_OVER_BUDGET"
    cheap = risk.risk_check("long_call", premium=0.10, mode="paper", config=CFG)
    assert cheap["max_contracts"] == 4 and risk.max_loss("long_call", 5, premium=0.10, fees=FEES)["max_loss_usd"] > 50


def test_buy_and_sell_fees_follow_published_rules():
    buy = risk.order_fees(1, "buy", 0.40, FEES)
    assert buy == {"commission": 0.0, "regulatory_and_clearing": 0.04, "cat": 0.0, "finra_taf": 0.0, "sec_fee": 0.0, "total": 0.04}
    sell = risk.order_fees(1, "sell", 0.01, FEES)
    assert sell["finra_taf"] == 0.0 and sell["sec_fee"] == 0.01 and sell["total"] == 0.05
    many = risk.order_fees(10_000, "sell", 1.0, FEES)
    assert many["finra_taf"] == 9.79 and many["cat"] == 3.0


def test_max_loss_includes_full_premium_and_closing_fees():
    loss = risk.max_loss("long_call", 1, premium=0.45, fees=FEES)
    assert loss["premium_usd"] == 45.0 and loss["open_fees_usd"] == 0.04 and loss["close_fees_usd"] == 0.05
    assert loss["max_loss_usd"] == pytest.approx(loss["premium_usd"] + loss["open_fees_usd"] + loss["close_fees_usd"])
    three = risk.max_loss("long_put", 3, premium=0.45, fees=FEES)
    assert three["close_fees_usd"] == pytest.approx(0.12 + 0.01 + 0.01)      # 3 x 0.04, TAF 0.00987 -> 0.01, SEC -> 0.01


def test_proposed_quantity_over_limit_is_rejected_not_reduced():
    out = risk.risk_check("long_call", premium=0.10, proposed_contracts=5, mode="paper", config=CFG)
    assert out["verdict"] == "REJECTED_OVER_BUDGET" and out["proposed_contracts"] == 5 and out["max_contracts"] == 4


def test_stop_never_lowers_the_rejection_test():
    out = risk.risk_check("long_call", premium=2.50, stop_premium=2.30, mode="paper", config=CFG)
    assert out["verdict"] == "REJECTED_OVER_BUDGET" and out["stop_based_loss_usd_information_only"] < 50


def test_long_options_have_no_assignment_exposure_but_must_close_before_expiry():
    out = risk.risk_check("long_call", premium=0.04, days_to_expiry=10, config=CFG)
    assert out["exposure"]["assignment"].startswith("none") and "closing before expiration day" in out["exposure"]["expiration"]
    for dte in (0, 0.5):
        assert risk.risk_check("long_call", premium=0.04, days_to_expiry=dte, config=CFG)["verdict"] == "REJECTED_EXPIRY_TOO_CLOSE"


@pytest.mark.parametrize("structure", ["debit_call_vertical", "debit_put_vertical"])
def test_debit_verticals_disabled_by_default(structure):
    out = risk.risk_check(structure, long_premium=0.80, short_premium=0.45, mode="paper", config=CFG)
    assert out["verdict"] == "REJECTED_NOT_ENABLED" and out["max_contracts"] == 0
    assert "assigned" in out["exposure"]["assignment"] and "pin risk" in out["exposure"]["expiration"]


def test_debit_vertical_math_when_enabled():
    cfg = with_verticals()
    loss = risk.max_loss("debit_call_vertical", 1, long_premium=0.80, short_premium=0.45, fees=FEES)
    # open: buy 0.04 + sell (0.04 + SEC 0.01); close: sell long at 0.01 (0.04 + SEC 0.01) + buy short back 0.04
    assert loss["premium_usd"] == 35.0 and loss["open_fees_usd"] == 0.09 and loss["close_fees_usd"] == 0.09
    paper = risk.risk_check("debit_call_vertical", long_premium=0.80, short_premium=0.45, mode="paper", config=cfg)
    assert paper["verdict"] == "WITHIN_BUDGET" and paper["max_contracts"] == 1
    assert risk.risk_check("debit_call_vertical", long_premium=0.80, short_premium=0.45, config=cfg)["verdict"] == "REJECTED_OVER_BUDGET"


@pytest.mark.parametrize("structure", ["short_put", "short_call", "credit_put_vertical", "naked_straddle", "stock"])
def test_undefined_or_unsupported_risk_rejected(structure):
    out = risk.risk_check(structure, premium=0.10, config=with_verticals())
    assert out["verdict"] == "REJECTED_UNDEFINED_OR_UNSUPPORTED_RISK" and out["max_contracts"] == 0


@pytest.mark.parametrize("premium", [0, -1, float("nan"), float("inf"), None, "0.2", True])
def test_invalid_premium_rejected(premium):
    assert risk.risk_check("long_call", premium=premium, config=CFG)["verdict"] == "REJECTED_INVALID_INPUT"


def test_inverted_vertical_rejected():
    out = risk.risk_check("debit_put_vertical", long_premium=0.30, short_premium=0.60, mode="paper", config=with_verticals())
    assert out["verdict"] == "REJECTED_INVALID_INPUT"


def test_live_daily_caps_are_150_dollars_and_three_trades():
    assert CFG["daily_loss_cap_usd"] == 150 and CFG["max_trades_per_day"] == 3
    assert risk.daily_check(149.99, 2, CFG)["verdict"] == "OK"
    assert risk.daily_check(150, 0, CFG)["verdict"] == "STOP_FOR_THE_DAY"
    assert risk.daily_check(0, 3, CFG)["verdict"] == "STOP_FOR_THE_DAY"
    assert risk.daily_check(500, 50, CFG, mode="paper")["verdict"] == "OK"          # paper uncapped
    assert risk.daily_check(0, 0, CFG, mode="demo")["verdict"] == "REJECTED_INVALID_INPUT"


def test_unset_caps_are_reported_not_permission():
    out = risk.daily_check(500, 20, {**CFG, "daily_loss_cap_usd": None, "max_trades_per_day": None})
    assert out["verdict"] == "OK" and "no daily loss cap set" in out["notes"] and "no trades-per-day cap set" in out["notes"]


@pytest.mark.parametrize("key,value", [("live_risk_limit_usd", 0), ("technical_budget_usd", -5), ("live_risk_limit_usd", True)])
def test_bad_config_limits_refused(tmp_path, key, value):
    bad = tmp_path / "c.json"
    bad.write_text(json.dumps({**CFG, key: value}))
    with pytest.raises(ValueError):
        risk.load_config(bad)
