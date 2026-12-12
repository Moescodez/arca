"""Independent arithmetic/fill audit for candidate trade ledgers.

This module deliberately does not import the production execution helpers.
It reconstructs each emitted fill and exit from raw admitted minute bars. It
also makes its limitation explicit: it audits emitted signals, but is not a
second exhaustive no-missed-signal scanner.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pandas as pd

from src.backtest.futures_acquisition import NORMALIZED_ROOT, ROOT
from src.backtest.futures_admission import REPORT_ROOT


TICK = 0.25
POINT_VALUE = {"ES": 50.0, "NQ": 20.0}


def verify_candidate_ledger(ledger_path: Path | None = None) -> dict[str, Any]:
    ledger_path = ledger_path or REPORT_ROOT / "futures_candidate_trades_development_validation.csv"
    ledger = pd.read_csv(ledger_path)
    mismatches: list[dict[str, Any]] = []
    cache: dict[str, pd.DataFrame] = {}
    reproduced: list[dict[str, Any]] = []
    for index, trade in ledger.iterrows():
        product = str(trade["product"])
        if product not in cache:
            raw = pd.read_csv(NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz")
            raw["timestamp_utc"] = pd.to_datetime(raw.timestamp_utc, utc=True)
            cache[product] = raw
        session = cache[product][cache[product].session_end_date.astype(str) == str(trade["session_end_date"])].copy()
        entry_time = pd.Timestamp(trade["entry_time"])
        exit_time = pd.Timestamp(trade["exit_time"])
        entry_row = session[session.timestamp_utc == entry_time]
        if len(entry_row) != 1:
            mismatches.append({"row": int(index), "field": "entry_time", "reason": "raw minute not unique"})
            continue
        sign = 1 if trade["direction"] == "long" else -1
        slippage = int(trade["slippage_ticks"])
        expected_entry = float(entry_row.iloc[0].open) + sign * TICK * slippage
        after = session[session.timestamp_utc >= entry_time]
        expected_exit = expected_exit_time = expected_reason = None
        stop, target = float(trade["stop_price"]), float(trade["target_price"])
        for row in after.itertuples():
            local = row.timestamp_utc.tz_convert("America/New_York")
            if local.time() >= pd.Timestamp("15:55").time():
                expected_exit = float(row.open) - sign * TICK * slippage
                expected_exit_time, expected_reason = row.timestamp_utc, "session_exit"
                break
            if sign == 1:
                if float(row.open) <= stop:
                    expected_exit, expected_reason = float(row.open) - TICK * slippage, "gap_stop"
                elif float(row.low) <= stop:
                    expected_exit, expected_reason = stop - TICK * slippage, "stop"
                elif float(row.high) >= target:
                    expected_exit, expected_reason = target - TICK * slippage, "target"
            else:
                if float(row.open) >= stop:
                    expected_exit, expected_reason = float(row.open) + TICK * slippage, "gap_stop"
                elif float(row.high) >= stop:
                    expected_exit, expected_reason = stop + TICK * slippage, "stop"
                elif float(row.low) <= target:
                    expected_exit, expected_reason = target + TICK * slippage, "target"
            if expected_exit is not None:
                expected_exit_time = row.timestamp_utc
                break
        gross = sign * (float(expected_exit) - expected_entry) * POINT_VALUE[product]
        net = gross - float(trade["commission_usd"])
        checks = {
            "entry_price": abs(expected_entry - float(trade["entry_price"])) < 1e-9,
            "exit_time": expected_exit_time == exit_time,
            "exit_price": abs(float(expected_exit) - float(trade["exit_price"])) < 1e-9,
            "exit_reason": expected_reason == trade["exit_reason"],
            "gross_pnl_usd": abs(gross - float(trade["gross_pnl_usd"])) < 1e-9,
            "net_pnl_usd": abs(net - float(trade["net_pnl_usd"])) < 1e-9,
        }
        for field, matches in checks.items():
            if not matches:
                mismatches.append({"row": int(index), "field": field, "candidate_id": trade["candidate_id"],
                                   "product": product, "session_end_date": trade["session_end_date"]})
        reproduced.append({"candidate_id": trade["candidate_id"], "product": product,
                           "session": trade["session_end_date"], "entry_time": trade["entry_time"],
                           "entry": expected_entry, "exit_time": str(expected_exit_time),
                           "exit": expected_exit, "fees": float(trade["commission_usd"]), "net": net})
    digest = hashlib.sha256(json.dumps(reproduced, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    exhaustive_path = REPORT_ROOT / "futures_exhaustive_signal_audit.json"
    exhaustive = json.loads(exhaustive_path.read_text(encoding="utf-8")) if exhaustive_path.is_file() else {}
    exhaustive_exact = bool(exhaustive.get("independent_implementation") and exhaustive.get("all_trade_ledgers_exact"))
    result = {
        "schema_version": "futures_candidate_reference_audit_v1",
        "ledger_rows": len(ledger), "reproduced_rows": len(reproduced),
        "fills_exits_fees_pnl_exact": not mismatches, "mismatches": mismatches,
        "reference_ledger_sha256": digest,
        "independent_signal_generation": exhaustive_exact,
        "exhaustive_signal_audit": str(exhaustive_path.relative_to(ROOT)) if exhaustive_path.is_file() else None,
        "limitation": None if exhaustive_exact else "Independent exhaustive missed-signal audit is unavailable or did not match.",
        "broker_execution_enabled": False,
    }
    path = REPORT_ROOT / "futures_candidate_reference_audit.json"
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    result["report_path"] = str(path.relative_to(ROOT))
    return result


if __name__ == "__main__":
    print(json.dumps(verify_candidate_ledger(), indent=2))
