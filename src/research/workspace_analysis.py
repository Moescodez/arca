"""Transparent daily-bar experiment and public Form 4 import helpers."""
from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

from src.app.trading_workspace import number, symbol


def parse_form4(xml: str, source_url: str) -> dict:
    parsed = urlparse(source_url)
    if parsed.scheme != "https" or parsed.netloc != "www.sec.gov" or not parsed.path.startswith("/Archives/edgar/data/"):
        raise ValueError("Provide the original https://www.sec.gov/Archives/edgar/data/ filing URL")
    if len(xml) > 500_000 or "<!DOCTYPE" in xml.upper() or "<!ENTITY" in xml.upper():
        raise ValueError("XML is too large or contains unsupported declarations")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise ValueError("Invalid Form 4 XML") from exc
    # SEC ownership XML may carry a namespace.
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    if root.tag != "ownershipDocument" or root.findtext("documentType") not in ("4", "4/A"):
        raise ValueError("Expected an SEC Form 4 or 4/A ownership document")
    ticker = symbol(root.findtext("issuer/issuerTradingSymbol") or "")
    codes = {"P": "Open-market or private purchase", "S": "Open-market or private sale", "A": "Grant or award", "M": "Exercise or conversion", "F": "Tax/exercise payment by withholding securities", "G": "Gift"}
    transactions = []
    for kind in ("nonDerivative", "derivative"):
        for row in root.findall(f"{kind}Table/{kind}Transaction"):
            code = row.findtext("transactionCoding/transactionCode")
            transactions.append({"security": row.findtext("securityTitle/value"), "date": row.findtext("transactionDate/value"),
                "code": code, "description": codes.get(code, "Other; review filing"), "kind": kind,
                "shares": number(row.findtext("transactionAmounts/transactionShares/value")),
                "price": number(row.findtext("transactionAmounts/transactionPricePerShare/value")),
                "direction": row.findtext("transactionAmounts/transactionAcquiredDisposedCode/value"),
                "ownership": row.findtext("ownershipNature/directOrIndirectOwnership/value")})
    return {"ticker": ticker, "document_type": root.findtext("documentType"), "period_of_report": root.findtext("periodOfReport"),
            "owners": [x.findtext("reportingOwnerId/rptOwnerName") for x in root.findall("reportingOwner")],
            "transactions": transactions, "footnotes": ["".join(n.itertext()) for n in root.findall("footnotes/footnote")],
            "source_url": source_url, "sha256": hashlib.sha256(xml.encode()).hexdigest(),
            "verification": "Manual XML import; source URL and contents have not been independently matched. Amendments are separate records; do not sum blindly.",
            "limitation": "Disclosed ownership changes do not establish motive or predict returns. Volume cannot identify insiders."}


def daily_breakout_experiment(bars: list, *, stop_pct=0.05, reward_risk=2.0, cost_bps=10.0) -> dict:
    """Prior 20-session high breakout + RVOL >=1.5. Next-open fills.

    Long only, one position, 100% notional for comparison. Both touched: stop
    first. Gap stops fill at open. Costs/slippage charged on each side.
    Mark-to-market drawdown uses daily closes, not intrabar equity.
    """
    if len(bars) < 22:
        return {"status": "insufficient_data", "trades": [], "required_bars": 22}
    fee = cost_bps / 10000
    equity = 1.0
    peak = 1.0
    drawdown = 0.0
    position = None
    trades = []
    pending = False
    for i, bar in enumerate(bars):
        if pending and not position:
            entry = bar["open"] * (1 + fee)
            position = {"entry": entry, "entry_date": bar["date"], "stop": entry * (1-stop_pct), "target": entry * (1+stop_pct*reward_risk)}
        pending = False
        if position:
            exit_price = None
            reason = ""
            if bar["open"] <= position["stop"]:
                exit_price, reason = bar["open"], "gap_stop"
            elif bar["open"] >= position["target"]:
                exit_price, reason = position["target"], "target_conservative_gap"
            elif bar["low"] <= position["stop"]:
                exit_price, reason = position["stop"], "stop"
            elif bar["high"] >= position["target"]:
                exit_price, reason = position["target"], "target"
            elif i == len(bars)-1:
                exit_price, reason = bar["close"], "end_of_sample"
            if exit_price is not None:
                net = exit_price * (1-fee) / position["entry"] - 1
                trades.append({**position, "exit_date": bar["date"], "exit": exit_price * (1-fee), "return_pct": net*100, "reason": reason})
                equity *= 1+net
                position = None
        marked = equity * (bar["close"]*(1-fee)/position["entry"] if position else 1)
        peak = max(peak, marked)
        drawdown = min(drawdown, marked/peak-1)
        if i >= 20 and i < len(bars)-1 and not position:
            previous = bars[i-20:i]
            avg = sum(x["volume"] for x in previous)/20
            pending = bool(avg and bar["close"] > max(x["high"] for x in previous) and bar["volume"]/avg >= 1.5)
    return {"status": "research_experiment", "trades": trades, "total_return_pct": (equity-1)*100,
            "drawdown_pct": drawdown*100, "win_rate": sum(t["return_pct"] > 0 for t in trades)/len(trades) if trades else None,
            "assumptions": {"stop_pct": stop_pct, "reward_risk": reward_risk, "cost_bps_per_side": cost_bps,
                "signal": "Close above previous 20 daily highs with volume >=1.5x previous 20-session mean",
                "entry": "Next session open plus costs", "same_bar_conflict": "Stop first", "allocation": "100% notional, one position, long only",
                "drawdown": "Daily close mark-to-market"},
            "limitations": "Single-symbol exploratory test, not out-of-sample validation. No taxes, borrowing, liquidity limits, or delisted-universe correction. No options simulation. Daily bars cannot resolve intraday execution order."}
