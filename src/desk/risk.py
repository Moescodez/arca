"""Desk risk engine: maximum possible loss per structure, contract count from the configured limit, rejections.

Rules (configs/desk_risk_v1.json, owner 2026-11-23):
- Two limits, both from the config only (no caller can pass a number): LIVE uses `live_risk_limit_usd` ($5, binding);
  PAPER uses `technical_budget_usd` ($50, a technical value for paper and what-if checks). The default mode is LIVE.
- Supported structures are listed in `instruments.enabled_structures` (v1: long call, long put). Debit verticals are
  implemented and tested but DISABLED until the owner enables them, because their short leg carries assignment and pin
  risk. Short options, credit spreads and anything with undefined risk are never supported.
- Long call or put: maximum loss = full premium x 100 x quantity + fees to open + fees to close at a worst-case $0.01.
  A stop never lowers the rejection test (options gap); a stop-based loss is shown for information only.
- No entry with fewer than `min_days_to_expiry` days left: every position must be closed before expiration day, so no
  automatic exercise or assignment can occur. Exercise and assignment are not modelled.
- Contracts = the largest quantity within the limit. Never rounded up. 0 means REJECTED_OVER_BUDGET. A proposed
  quantity above the limit is rejected, not reduced.
Fees are Robinhood's published stock and ETF option fees, pinned in the config.
"""
from __future__ import annotations

import json
import os
import math
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Dict, Optional

ROOT = Path(__file__).resolve().parents[2]
# The owner's live config. The test suite pins its own frozen copy through ARCA_DESK_RISK_CONFIG (tests/conftest.py)
# so behavioural tests do not change when the owner changes a limit.
CONFIG = Path(os.environ.get("ARCA_DESK_RISK_CONFIG") or (ROOT / "configs/desk_risk_v1.json"))
MULTIPLIER = 100
WORST_CLOSE_PRICE = 0.01
SINGLE = ("long_call", "long_put")
VERTICAL = ("debit_call_vertical", "debit_put_vertical")
MODES = {"live": "live_risk_limit_usd", "paper": "technical_budget_usd"}
MAX_SEARCH = 10_000
EXPOSURE = {
    "single": {"assignment": "none: the holder of a long option is never assigned",
               "expiration": "an in-the-money long option held through expiration may be exercised automatically into 100 shares "
                             "per contract, which the maximum-loss figure does not cover; the Desk requires closing before expiration day"},
    "vertical": {"assignment": "the short leg is American style and can be assigned early, creating a 100-share stock position per "
                               "contract before the long leg is exercised or sold",
                 "expiration": "pin risk: if the underlying finishes between the strikes, the short leg can be assigned while the "
                               "long leg expires worthless; the debit-plus-fees maximum loss holds only if the spread is closed "
                               "before expiration"},
}


def load_config(path: Path = CONFIG) -> Dict[str, Any]:
    config = json.loads(Path(path).read_text())
    for key in MODES.values():
        value = config.get(key)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not value > 0:
            raise ValueError(f"{key} must be a positive number in the config")
    ceiling = config.get("technical_ceiling_usd")
    if ceiling is not None and config["live_risk_limit_usd"] > ceiling:
        raise ValueError("live_risk_limit_usd may never exceed technical_ceiling_usd")
    if not config.get("instruments", {}).get("enabled_structures"):
        raise ValueError("instruments.enabled_structures must list at least one structure")
    return config


def _cents(value: Decimal, rounding) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=rounding)


def order_fees(contracts: int, side: str, premium: float, fees: Dict[str, Any]) -> Dict[str, float]:
    """Fees for one order leg of `contracts` contracts at `premium` per share. side is 'buy' or 'sell'."""
    if side not in ("buy", "sell"):
        raise ValueError("side must be buy or sell")
    q = Decimal(contracts)
    out = {"commission": _cents(q * Decimal(str(fees["commission_per_contract_usd"])), ROUND_HALF_UP),
           "regulatory_and_clearing": _cents(q * Decimal(str(fees["regulatory_and_clearing_per_contract_usd"])), ROUND_HALF_UP)}
    cat = q * Decimal(str(fees["cat_per_contract_usd"]))
    out["cat"] = Decimal("0.00") if cat < Decimal("0.01") else _cents(cat, ROUND_HALF_UP)
    out["finra_taf"] = Decimal("0.00")
    out["sec_fee"] = Decimal("0.00")
    if side == "sell" and contracts > 0:
        taf = _cents(q * Decimal(str(fees["finra_taf_per_contract_sell_usd"])), ROUND_HALF_UP)
        out["finra_taf"] = min(taf, Decimal("9.79"))
        principal = Decimal(str(premium)) * MULTIPLIER * q
        sec = principal * Decimal(str(fees["sec_fee_per_million_sell_principal_usd"])) / Decimal(1_000_000)
        out["sec_fee"] = _cents(sec, ROUND_CEILING) if principal > 0 else Decimal("0.00")
    total = sum(out.values(), Decimal("0"))
    return {k: float(v) for k, v in {**out, "total": total}.items()}


def _finite_positive(*values: Any) -> bool:
    return all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0 for v in values)


def max_loss(structure: str, contracts: int, *, premium: Optional[float] = None, long_premium: Optional[float] = None,
             short_premium: Optional[float] = None, fees: Dict[str, Any]) -> Dict[str, Any]:
    """Maximum possible loss in dollars for `contracts` contracts: premium or debit, plus fees to open and to close."""
    if structure in SINGLE:
        if not _finite_positive(premium):
            raise ValueError("premium must be a positive number")
        debit = Decimal(str(premium)) * MULTIPLIER * contracts
        open_legs = [order_fees(contracts, "buy", premium, fees)]
        close_legs = [order_fees(contracts, "sell", WORST_CLOSE_PRICE, fees)]
    elif structure in VERTICAL:
        if not _finite_positive(long_premium, short_premium):
            raise ValueError("long_premium and short_premium must be positive numbers")
        if not long_premium > short_premium:
            raise ValueError("a debit vertical pays more for the long leg than it receives for the short leg")
        debit = (Decimal(str(long_premium)) - Decimal(str(short_premium))) * MULTIPLIER * contracts
        open_legs = [order_fees(contracts, "buy", long_premium, fees), order_fees(contracts, "sell", short_premium, fees)]
        close_legs = [order_fees(contracts, "sell", WORST_CLOSE_PRICE, fees), order_fees(contracts, "buy", WORST_CLOSE_PRICE, fees)]
    else:
        raise ValueError(f"unsupported structure: {structure}")
    open_fees = sum(Decimal(str(leg["total"])) for leg in open_legs)
    close_fees = sum(Decimal(str(leg["total"])) for leg in close_legs)
    return {"premium_usd": float(debit), "open_fees_usd": float(open_fees), "close_fees_usd": float(close_fees),
            "fees_usd": float(open_fees + close_fees), "max_loss_usd": float(debit + open_fees + close_fees)}


def risk_check(structure: str, *, premium: Optional[float] = None, long_premium: Optional[float] = None,
               short_premium: Optional[float] = None, proposed_contracts: Optional[int] = None,
               stop_premium: Optional[float] = None, days_to_expiry: Optional[float] = None, mode: str = "live",
               config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Evaluate one proposed position against the mode's configured limit. Never sizes above it, never rounds up."""
    config = config or load_config()
    base = {"structure": structure, "mode": mode, "account_size_usd": config.get("account_size_usd"),
            "fee_source": config["fees"].get("status"), "label": "RISK CHECK: not a recommendation; manual execution only"}
    if mode not in MODES:
        return {**base, "verdict": "REJECTED_INVALID_INPUT", "max_contracts": 0, "reason": "mode must be live or paper"}
    budget = Decimal(str(config[MODES[mode]]))
    base["limit_usd"] = float(budget)
    base["limit_source"] = MODES[mode]
    enabled = config["instruments"]["enabled_structures"]
    if structure not in SINGLE + VERTICAL:
        return {**base, "verdict": "REJECTED_UNDEFINED_OR_UNSUPPORTED_RISK", "max_contracts": 0,
                "reason": "only long calls and long puts (and debit verticals, if enabled) have a defined maximum loss here"}
    base["exposure"] = EXPOSURE["single" if structure in SINGLE else "vertical"]
    if structure not in enabled:
        return {**base, "verdict": "REJECTED_NOT_ENABLED", "max_contracts": 0,
                "reason": f"{structure} is disabled: {config['instruments'].get('disabled_structures', {}).get(structure, 'not enabled')}"}
    minimum = config.get("sizing", {}).get("min_days_to_expiry", 1)
    if days_to_expiry is not None and (not isinstance(days_to_expiry, (int, float)) or days_to_expiry < minimum):
        return {**base, "verdict": "REJECTED_EXPIRY_TOO_CLOSE", "max_contracts": 0,
                "reason": f"at least {minimum} day(s) to expiration required; positions must be closed before expiration day"}
    kwargs = {"premium": premium, "long_premium": long_premium, "short_premium": short_premium, "fees": config["fees"]}
    try:
        one = max_loss(structure, 1, **kwargs)
    except ValueError as exc:
        return {**base, "verdict": "REJECTED_INVALID_INPUT", "max_contracts": 0, "reason": str(exc)}
    allowed = 0
    while allowed < MAX_SEARCH and Decimal(str(max_loss(structure, allowed + 1, **kwargs)["max_loss_usd"])) <= budget:
        allowed += 1
    out = {**base, "max_loss_per_contract_usd": one["max_loss_usd"], "max_contracts": allowed}
    if allowed == 0:
        out.update(verdict="REJECTED_OVER_BUDGET",
                   reason=f"one contract can lose ${one['max_loss_usd']:.2f}, above the ${float(budget):.2f} {mode} limit")
    else:
        out.update(verdict="WITHIN_BUDGET", position_max_loss_usd=max_loss(structure, allowed, **kwargs)["max_loss_usd"])
    if proposed_contracts is not None:
        if not isinstance(proposed_contracts, int) or isinstance(proposed_contracts, bool) or proposed_contracts < 1:
            out.update(verdict="REJECTED_INVALID_INPUT", reason="proposed_contracts must be a whole number of at least 1")
        else:
            loss = max_loss(structure, proposed_contracts, **kwargs)
            out["proposed_contracts"] = proposed_contracts
            out["proposed_max_loss_usd"] = loss["max_loss_usd"]
            if Decimal(str(loss["max_loss_usd"])) > budget:
                out.update(verdict="REJECTED_OVER_BUDGET",
                           reason=f"{proposed_contracts} contracts can lose ${loss['max_loss_usd']:.2f}, above the ${float(budget):.2f} {mode} limit; not reduced automatically")
    if stop_premium is not None and structure in SINGLE and _finite_positive(stop_premium) and stop_premium < premium:
        q = proposed_contracts if isinstance(proposed_contracts, int) and proposed_contracts > 0 else max(allowed, 1)
        stop_loss = (premium - stop_premium) * MULTIPLIER * q + max_loss(structure, q, **kwargs)["fees_usd"]
        out["stop_based_loss_usd_information_only"] = round(stop_loss, 2)
        out["stop_note"] = "information only: options can gap through a stop, so the rejection test uses the full premium"
    return out


def daily_check(realised_loss_today_usd: float, trades_today: int, config: Optional[Dict[str, Any]] = None,
                mode: str = "live") -> Dict[str, Any]:
    """Daily caps from the config, LIVE only (PAPER is uncapped). null caps are reported as not set, never as permission."""
    config = config or load_config()
    if mode == "paper":
        return {"mode": "paper", "daily_loss_cap_usd": None, "max_trades_per_day": None, "verdict": "OK",
                "notes": ["paper is uncapped"]}
    if mode != "live":
        return {"mode": mode, "verdict": "REJECTED_INVALID_INPUT", "notes": ["mode must be live or paper"]}
    cap, max_trades = config.get("daily_loss_cap_usd"), config.get("max_trades_per_day")
    out = {"mode": "live", "daily_loss_cap_usd": cap, "max_trades_per_day": max_trades, "verdict": "OK", "notes": [],
           "realised_loss_today_usd": round(realised_loss_today_usd, 2), "trades_today": trades_today}
    if cap is None:
        out["notes"].append("no daily loss cap set")
    elif realised_loss_today_usd >= cap:
        out["verdict"] = "STOP_FOR_THE_DAY"
        out["notes"].append(f"realised loss ${realised_loss_today_usd:.2f} reached the ${cap:.2f} daily cap")
    if max_trades is None:
        out["notes"].append("no trades-per-day cap set")
    elif trades_today >= max_trades:
        out["verdict"] = "STOP_FOR_THE_DAY"
        out["notes"].append(f"{trades_today} trades reached the {max_trades}-trade daily cap")
    return out
