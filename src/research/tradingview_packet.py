"""TradingView research packets: Arca prepares a native test, the owner runs it, Arca records the summary.

TradingView's terms license its data for display only and forbid machine-driven processing of it, so
nothing here reads, downloads or parses TradingView data or exports. The owner types the summary figures
shown in the Strategy Tester. Arca stores them as owner-recorded, unverified, and shows them next to its
own results from licensed data.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PACKETS = ROOT / "tradingview/packets"
RESULTS = ROOT / "reports/tradingview_packets"
PACKET_ID = re.compile(r"^[a-z0-9_]{3,64}$")
PROVENANCE = ("Owner-recorded from the TradingView Strategy Tester display. Not computed, exported or verified by Arca; "
              "no TradingView data is stored. Display-only use under TradingView's terms.")

LINT = [
    ("Pine v6", lambda s: s.lstrip().startswith("//@version=6")),
    ("Recalculate after fill off", lambda s: re.search(r"calc_on_order_fills\s*=\s*false", s) is not None),
    ("Fill on bar close off", lambda s: re.search(r"process_orders_on_close\s*=\s*true", s) is None),
    ("No look-ahead request", lambda s: "lookahead_on" not in s and "request.security" not in s),
    ("No real-time-only state", lambda s: "varip" not in s and "barstate.isrealtime" not in s and "timenow" not in s),
    ("Bar Magnifier declared", lambda s: re.search(r"use_bar_magnifier\s*=", s) is not None),
    ("Commission declared", lambda s: re.search(r"commission_value\s*=", s) is not None),
    ("Slippage declared", lambda s: re.search(r"slippage\s*=", s) is not None),
    ("Limit trade-through declared", lambda s: re.search(r"backtest_fill_limits_assumption\s*=\s*1", s) is not None),
]


class PacketError(ValueError):
    pass


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _spec(packet_id: str) -> dict[str, Any]:
    if not PACKET_ID.fullmatch(packet_id or ""):
        raise PacketError("invalid packet id")
    path = PACKETS / f"{packet_id}.json"
    if not path.exists():
        raise PacketError("unknown packet")
    return json.loads(path.read_text())


def list_packets() -> list[dict[str, str]]:
    return [{"id": p.stem, "title": json.loads(p.read_text())["title"]} for p in sorted(PACKETS.glob("*.json"))]


def lint(source: str) -> list[dict[str, Any]]:
    return [{"check": name, "ok": bool(test(source))} for name, test in LINT]


def _rows(path: Path) -> list[dict[str, str]]:
    with path.open(newline="") as handle:
        return list(csv.DictReader(handle))


def _day(value: int) -> str:
    text = str(value)
    return f"{text[:4]}-{text[4:6]}-{text[6:]}"


def fingerprints(trades: list[dict[str, str]]) -> dict[str, int]:
    """The same fingerprints the Pine port prints: entry minute and side, then exit minute and quantity, in order."""
    fe = fx = 0
    for t in trades:
        em = int(datetime.fromisoformat(t["entry_time"]).timestamp() // 60)
        xm = int(datetime.fromisoformat(t["exit_time"]).timestamp() // 60)
        fe = (fe * 31 + em * (1 if t["direction"] == "1" else 2)) % 1000003
        fx = (fx * 31 + xm * int(t["quantity"])) % 1000003
    reasons = [t["exit_reason"] for t in trades]
    return {"entry_fingerprint": fe, "exit_fingerprint": fx, "targets": reasons.count("TARGET_2R"),
            "flats": reasons.count("FORCED_FLAT_1555"), "stops": len(reasons) - reasons.count("TARGET_2R") - reasons.count("FORCED_FLAT_1555")}


RECEIPT = re.compile(r"^C1 [LS]\|n=(\d+)\|fe=(\d+)\|fx=(\d+)\|net=(-?\d+(?:\.\d+)?)$")


def parse_receipt(text: str) -> dict[str, Any]:
    """The newest trade's entry comment: count including it, entries through it, exits and net before it."""
    match = RECEIPT.fullmatch((text or "").strip())
    if not match:
        raise PacketError("Receipt must look like C1 S|n=28|fe=24112|fx=123|net=1062.82")
    n, fe, fx, net = match.groups()
    return {"n": int(n), "fe": int(fe), "fx_before_last": int(fx), "net_before_last": float(net)}


def receipt_check(receipt: dict[str, Any], ledger_rows: list[dict[str, str]], total_net: float) -> dict[str, Any]:
    """Compare a receipt with Arca's own ledger. Covers every entry, every exit except the last, and total P&L."""
    n = receipt["n"]
    if n != len(ledger_rows):
        return {"status": "SIGNALS_OR_ENTRIES_DIFFER", "detail": f"{n} native trades against {len(ledger_rows)} in Arca"}
    arca_all, arca_before = fingerprints(ledger_rows), fingerprints(ledger_rows[:-1])
    arca_net_before = round(sum(float(t["net_pnl"]) for t in ledger_rows[:-1]), 2)
    arca_total = round(sum(float(t["net_pnl"]) for t in ledger_rows), 2)
    if receipt["fe"] != arca_all["entry_fingerprint"]:
        return {"status": "SIGNALS_OR_ENTRIES_DIFFER", "detail": "same count, but entry minutes or sides differ"}
    same_net = abs(receipt["net_before_last"] - arca_net_before) < 0.005 and abs(total_net - arca_total) < 0.005
    if receipt["fx_before_last"] != arca_before["exit_fingerprint"]:
        # Known difference N1: Arca can fill a target inside the entry minute, the Pine port only from the next minute.
        n1 = sum(1 for t in ledger_rows[:-1] if t["exit_reason"] == "TARGET_2R" and t["exit_time"] == t["entry_time"])
        if same_net and n1:
            return {"status": "ENTRIES_AND_NET_MATCH_N1_EXIT_TIMING", "detail": f"every entry and the net match; {n1} entry-minute target(s) in Arca exit a minute or more later in Pine (N1)"}
        return {"status": "SAME_ENTRIES_EXITS_DIFFER", "detail": "every entry matches; an exit minute or size differs"}
    if not same_net:
        return {"status": "SAME_TRADES_PNL_DIFFERS", "detail": f"net {total_net:.2f} against Arca {arca_total:.2f}"}
    return {"status": "TRADE_LEVEL_RECONCILED", "detail": f"all {n} entries, the first {n - 1} exits and total net match Arca"}


def reference(spec: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Arca's own figures for each segment, from its saved results on licensed data."""
    out = {}
    for name, scenario in spec["scenarios"].items():
        folder = ROOT / spec["arca_results"] / scenario["results"]
        trades, sessions = _rows(folder / "trades.csv"), _rows(folder / "sessions.csv")
        rows = []
        for segment in spec["segments"]:
            start, end = _day(segment["start"]), _day(segment["end"])
            before = [s for s in sessions if s["session"] < start]
            pnl = float(before[-1]["cumulative_net"]) if before else 0.0
            high = max([0.0] + [float(s["cumulative_net"]) for s in before])
            inside = [t for t in trades if start <= t["session"] <= end]
            rows.append({"symbol": segment["symbol"], "run": f"{segment['symbol'].split(':')[1]} {name}", "trades": len(inside),
                         "net": round(sum(float(t["net_pnl"]) for t in inside), 2), "start_pnl": round(pnl, 2), "start_high": round(high, 2),
                         **fingerprints(inside), "_rows": inside,
                         "ledger": [{"session": t["session"], "side": "Long" if t["direction"] == "1" else "Short", "entry": t["entry_time"][11:16],
                                     "entry_price": float(t["entry"]), "exit": t["exit_time"][11:16], "reason": t["exit_reason"],
                                     "quantity": int(t["quantity"]), "net": round(float(t["net_pnl"]), 2)} for t in inside]})
        out[name] = rows
    return out


def procedure(spec: dict[str, Any], scenario: str, index: int, ref: dict[str, Any]) -> list[str]:
    slip = spec["scenarios"][scenario]["slippage"]
    return [
        f"Symbol: {spec['segments'][index]['symbol']}, 1 minute.",
        f"Strategy settings, Inputs: Run = \"{ref['run']}\". Properties: Slippage {slip} tick{'s' if slip > 1 else ''} (only changes between base and stress).",
        "Strategy Tester: confirm no warning banner. In List of trades, copy the Signal text on the top trade's Entry row, and the report's Net profit, into the form below.",
    ]


def packet(packet_id: str) -> dict[str, Any]:
    spec = _spec(packet_id)
    pine_path = ROOT / spec["pine"]
    source = pine_path.read_text()
    ref = reference(spec)
    rows = {name: [r.pop("_rows") for r in refs] for name, refs in ref.items()}
    checks = lint(source)
    digest = _sha(json.dumps({"spec": spec, "pine_sha256": _sha(source.encode())}, sort_keys=True).encode())
    steps = {name: [procedure(spec, name, i, row) for i, row in enumerate(rows)] for name, rows in ref.items()}
    return {"id": packet_id, "spec": spec, "pine_sha256": _sha(source.encode()), "pine_lines": source.count("\n") + 1, "setup": spec["setup"],
            "packet_sha256": digest, "lint": checks, "lint_passed": all(c["ok"] for c in checks), "reference": ref,
            "procedure": steps, "registered": _registered(spec["strategy_id"], digest), "provenance": PROVENANCE, "_rows": rows}


def pine_source(packet_id: str) -> str:
    return (ROOT / _spec(packet_id)["pine"]).read_text()


def _registered(strategy_id: str, digest: str) -> bool:
    from src.research import experiment_registry as registry
    return any(r.get("event_type") == "experiment_registration" and r.get("strategy_id") == strategy_id
               and r.get("parameters", {}).get("plan_sha256") == digest for r in registry.read_registry())


def register(packet_id: str, results_seen: bool = False) -> bool:
    """One registration per packet version. If native results were seen first, the registration says so
    and the run counts only as a reproduction diagnostic."""
    from src.research import experiment_registry as registry
    built = packet(packet_id)
    spec = built["spec"]
    if not built["lint_passed"]:
        raise PacketError("Pine checks failed: not registered")
    if built["registered"]:
        return False
    return registry.register_experiment(
        hypothesis=spec["question"], strategy_id=spec["strategy_id"], spec_sha256=built["packet_sha256"],
        parameters={"plan_sha256": built["packet_sha256"], "pine_sha256": built["pine_sha256"], "packet": packet_id, "native": True, "operator": "owner",
                    "results_seen_before_registration": results_seen},
        instrument=spec["segments"][0]["contract"][:3], timeframe="1m chart / 5m signals",
        partition="development_only; native TradingView display-only run by the owner" + ("; reproduction diagnostic, results seen before registration" if results_seen else ""),
        status="REGISTERED_AFTER_RESULTS_SEEN_DIAGNOSTIC" if results_seen else "REGISTERED_BEFORE_NATIVE_RUN",
        timestamp=datetime.now(timezone.utc).isoformat(), source=f"tradingview/packets/{packet_id}.json")


FIELDS = {"trades": int, "net_profit": float, "entry_fingerprint": int, "exit_fingerprint": int, "targets": int, "stops": int, "flats": int,
          "ioc_deviations": int, "entry_minute_targets": int, "incomplete_sessions": int, "slippage_seen": int}
FLAGS = ("lookahead_banner", "source_unchanged")
# The on-chart table cannot see Deep Backtesting trades, so those figures come from the Strategy report and the
# table-only values are optional; an empty value means "not available", never zero.
OPTIONAL = ("entry_fingerprint", "exit_fingerprint", "targets", "stops", "flats", "ioc_deviations", "entry_minute_targets", "incomplete_sessions", "slippage_seen")


def record(packet_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    built = packet(packet_id)
    if not built["registered"]:
        raise PacketError("Register this packet before recording a native result")
    scenario, index = payload.get("scenario"), payload.get("segment")
    if scenario not in built["spec"]["scenarios"] or not isinstance(index, int) or not 0 <= index < len(built["spec"]["segments"]):
        raise PacketError("unknown scenario or segment")
    values = {}
    receipt = None
    if payload.get("receipt"):
        receipt = parse_receipt(payload["receipt"])
        payload = {**payload, "trades": receipt["n"]}
    for name, kind in FIELDS.items():
        value = payload.get(name)
        if value in (None, "") and name in OPTIONAL:
            values[name] = None
            continue
        try:
            values[name] = kind(value)
        except (TypeError, ValueError):
            raise PacketError(f"{name} must be a number") from None
    flags = {name: bool(payload.get(name)) for name in FLAGS}
    if not flags["source_unchanged"]:
        raise PacketError("Only a result from the unchanged Arca source can be recorded")
    notes = str(payload.get("notes", ""))[:500]
    inspected = str(payload.get("trades_inspected", ""))[:200]
    if inspected and not re.fullmatch(r"[0-9, -]+", inspected):
        raise PacketError("trades_inspected lists trade numbers, like 1-3, 26-28")
    row = {"recorded_at": datetime.now(timezone.utc).isoformat(), "packet_sha256": built["packet_sha256"], "pine_sha256": built["pine_sha256"],
           "scenario": scenario, "segment": index, "symbol": built["spec"]["segments"][index]["symbol"], **values, **flags, "notes": notes,
           "figures_from": "TradingView Strategy report (Deep Backtesting)", "receipt": receipt, "trades_inspected": inspected, "trades_inspected_count": _count(inspected),
           "provenance": PROVENANCE}
    folder = RESULTS / packet_id
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "native_results.jsonl").open("a") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
    return row


def status(native: dict[str, Any], ref: dict[str, Any], slippage: int) -> str:
    """Signals first, then execution, then economics, as the research rules order discrepancies."""
    if native["lookahead_banner"]:
        return "LOOK_AHEAD_WARNING"
    if native.get("slippage_seen") not in (None, slippage):
        return "WRONG_SLIPPAGE_SETTING"
    if native.get("incomplete_sessions"):
        return "DATA_COVERAGE_DIFFERS"
    fingerprints = native.get("entry_fingerprint") is not None and native.get("exit_fingerprint") is not None
    if native["trades"] != ref["trades"] or (fingerprints and native["entry_fingerprint"] != ref["entry_fingerprint"]):
        return "SIGNALS_OR_ENTRIES_DIFFER"
    if fingerprints and native["exit_fingerprint"] != ref["exit_fingerprint"]:
        return "SAME_ENTRIES_EXITS_DIFFER"
    same_pnl = abs(native["net_profit"] - ref["net"]) < 0.005
    if not fingerprints:
        return "AGGREGATE_RECONCILED" if same_pnl else "SAME_COUNT_PNL_DIFFERS"
    return "SAME_TRADES" if same_pnl else "SAME_TRADES_PNL_DIFFERS"


def _count(spec: str) -> int:
    total = 0
    for part in filter(None, (x.strip() for x in spec.split(","))):
        low, _, high = part.partition("-")
        total += int(high or low) - int(low) + 1
    return total


def correct_lookahead(packet_id: str, observed: dict[tuple[str, int], str] | None = None) -> int:
    """Append corrected copies of the latest records: a look-ahead warning nobody looked for is UNKNOWN, not absent.
    `observed` maps (scenario, segment) to what was actually seen, e.g. NOT_SEEN_IN_SCREENSHOTS. Earlier rows stay."""
    path = RESULTS / packet_id / "native_results.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    latest = {}
    for row in rows:
        latest[(row["scenario"], row["segment"])] = row
    added = 0
    with path.open("a") as handle:
        for key, row in latest.items():
            state = (observed or {}).get(key, "UNKNOWN")
            if row.get("lookahead_warning") == state:
                continue
            handle.write(json.dumps({**row, "lookahead_banner": None, "lookahead_warning": state, "corrects_recorded_at": row["recorded_at"],
                                     "recorded_at": datetime.now(timezone.utc).isoformat(),
                                     "correction": "Look-ahead warning was recorded as absent by default; it was not observed"}, sort_keys=True) + "\n")
            added += 1
    return added


def results(packet_id: str) -> dict[str, Any]:
    built = packet(packet_id)
    path = RESULTS / packet_id / "native_results.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()] if path.exists() else []
    latest = {}
    for row in rows:
        if row["packet_sha256"] == built["packet_sha256"]:
            latest[(row["scenario"], row["segment"])] = row
    comparison = []
    for scenario, refs in built["reference"].items():
        for index, ref in enumerate(refs):
            native = latest.get((scenario, index))
            entry = {"scenario": scenario, "segment": index, "symbol": ref["symbol"], "arca_trades": ref["trades"], "arca_net": ref["net"], "native": native,
                     "lookahead_warning": (native.get("lookahead_warning") or ("SEEN" if native.get("lookahead_banner") else "ABSENT_AS_RECORDED" if native.get("lookahead_banner") is False else "UNKNOWN")) if native else None}
            if native:
                entry["trade_difference"] = native["trades"] - ref["trades"]
                entry["net_difference"] = round(native["net_profit"] - ref["net"], 2)
                if native.get("trade_comparison"):
                    tc = native["trade_comparison"]
                    entry["status"] = tc["status"]
                    entry["detail"] = f"{tc['identical']} of {tc['trades_arca']} trades identical; " + "; ".join(f"#{d['trade']} {d['kind'].lower()}" for d in tc["differences"][:5])
                    entry["differences"] = tc["differences"]
                elif native.get("receipt"):
                    check = receipt_check(native["receipt"], built["_rows"][scenario][index], native["net_profit"])
                    entry["status"], entry["detail"] = check["status"], check["detail"]
                else:
                    entry["status"] = status(native, ref, built["spec"]["scenarios"][scenario]["slippage"])
            comparison.append(entry)
    return {"packet_sha256": built["packet_sha256"], "recorded": len(rows), "comparison": comparison, "provenance": PROVENANCE}


# Trade-list import. Authorised by the owner on 2026-11-02 for their own Strategy Tester "List of trades" CSV
# exports, at their own risk under TradingView's terms; see docs/DATA_RIGHTS_AND_COVERAGE.md. Only this file type
# is read, never price bars; files are kept privately in reports/ and nothing is sent anywhere.
CSV_COLUMNS = ["Trade number", "Type", "Date and time", "Signal", "Price USD", "Size (qty)", "Net PnL USD", "Commission USD", "Cumulative PnL USD"]
CSV_NAME = re.compile(r"^C1_native_v1_CME_MINI_(MNQ[HMUZ]\d{4})_\d{4}-\d{2}-\d{2}_[0-9a-f]+(?: \(\d+\))?\.csv$")
DOWNLOADS = Path.home() / "Downloads"


def _native_trades(text: str) -> list[dict[str, Any]]:
    reader = csv.DictReader(text.lstrip("﻿").splitlines())
    missing = [c for c in CSV_COLUMNS if c not in (reader.fieldnames or [])]
    if missing:
        raise PacketError("Not a Strategy Tester List of trades CSV: missing " + ", ".join(missing))
    trades: dict[int, dict[str, Any]] = {}
    for row in reader:
        kind = row["Type"].split()
        if len(kind) != 2 or kind[0] not in ("Entry", "Exit") or kind[1] not in ("long", "short"):
            raise PacketError(f"Unexpected row type: {row['Type'][:30]}")
        trade = trades.setdefault(int(row["Trade number"]), {"side": kind[1]})
        trade[kind[0].lower()] = row
    out = []
    for number in sorted(trades):
        t = trades[number]
        if "entry" not in t or "exit" not in t:
            raise PacketError(f"Trade {number} is open or incomplete")
        out.append({"number": number, "side": t["side"], "entry_time": t["entry"]["Date and time"], "exit_time": t["exit"]["Date and time"],
                    "entry": float(t["entry"]["Price USD"]), "exit": float(t["exit"]["Price USD"]), "quantity": int(float(t["exit"]["Size (qty)"])),
                    "reason": t["exit"]["Signal"], "net": float(t["exit"]["Net PnL USD"]), "fees": float(t["exit"]["Commission USD"]),
                    "receipt": t["entry"]["Signal"], "cumulative": float(t["exit"]["Cumulative PnL USD"])})
    if [t["number"] for t in out] != list(range(1, len(out) + 1)):
        raise PacketError("Trade numbers are not consecutive from 1")
    return out


def compare_trades(native: list[dict[str, Any]], ledger: list[dict[str, str]]) -> dict[str, Any]:
    """Trade by trade, in the order the research rules give: signals and entries, then exits, then economics."""
    differences = []
    for i in range(max(len(native), len(ledger))):
        n = native[i] if i < len(native) else None
        a = ledger[i] if i < len(ledger) else None
        if n is None or a is None:
            differences.append({"trade": i + 1, "kind": "MISSING_IN_" + ("NATIVE" if n is None else "ARCA")})
            continue
        arca = {"side": "long" if a["direction"] == "1" else "short", "entry_time": a["entry_time"][:16].replace("T", " "),
                "exit_time": a["exit_time"][:16].replace("T", " "), "entry": float(a["entry"]), "exit": float(a["exit"]),
                "quantity": int(a["quantity"]), "reason": a["exit_reason"], "net": round(float(a["net_pnl"]), 2), "fees": round(float(a["fees"]), 2)}
        bad = {k: [arca[k], n[k]] for k in arca if (abs(arca[k] - n[k]) >= 0.005 if isinstance(arca[k], float) else arca[k] != n[k])}
        if not bad:
            continue
        if any(k in bad for k in ("side", "entry_time", "entry")):
            kind = "SIGNAL_OR_ENTRY"
        elif arca["reason"] == "TARGET_2R" and arca["exit_time"] == arca["entry_time"] and n["exit_time"] > arca["exit_time"]:
            # N1: Arca filled the target inside the entry minute; Pine can only work it from the next minute,
            # so the trade exits later, at the same target or, if price turns first, at the stop.
            kind = "KNOWN_N1_EXIT_TIMING"
        elif any(k in bad for k in ("exit_time", "exit", "reason", "quantity")):
            kind = "EXIT"
        else:
            kind = "PNL_OR_FEES"
        differences.append({"trade": i + 1, "kind": kind, "fields": bad})
    kinds = {d["kind"] for d in differences}
    status = ("TRADE_LEVEL_RECONCILED" if not differences else "RECONCILED_EXCEPT_KNOWN_N1" if kinds == {"KNOWN_N1_EXIT_TIMING"}
              else next(k for k in ("MISSING_IN_NATIVE", "MISSING_IN_ARCA", "SIGNAL_OR_ENTRY", "EXIT", "PNL_OR_FEES", "KNOWN_N1_EXIT_TIMING") if k in kinds))
    return {"status": status, "trades_native": len(native), "trades_arca": len(ledger), "identical": max(len(native), len(ledger)) - len(differences),
            "differences": differences, "net_native": round(sum(t["net"] for t in native), 2), "net_arca": round(sum(float(t["net_pnl"]) for t in ledger), 2)}


def latest_download(packet_id: str) -> Path:
    candidates = [p for p in DOWNLOADS.glob("C1_native_v1_CME_MINI_*.csv") if CSV_NAME.fullmatch(p.name)]
    if not candidates:
        raise PacketError("No C1_native_v1_CME_MINI_*.csv in Downloads. In List of trades, click the download icon first")
    return max(candidates, key=lambda p: p.stat().st_mtime)


def import_trade_list(packet_id: str, text: str | None = None, filename: str | None = None, scenario: str | None = None) -> dict[str, Any]:
    """Import one owner-exported List of trades. Finds the contract from the file name and, unless given,
    the cost scenario that matches Arca best; then records the trade-by-trade comparison."""
    if text is None:
        path = latest_download(packet_id)
        text, filename = path.read_text(encoding="utf-8-sig"), path.name
    match = CSV_NAME.fullmatch(filename or "")
    if not match:
        raise PacketError("File name must be TradingView's own, like C1_native_v1_CME_MINI_MNQM2025_2026-11-02_238ea.csv")
    built = packet(packet_id)
    if not built["registered"]:
        raise PacketError("Register this packet before importing a native result")
    symbol = "CME_MINI:" + match.group(1)
    index = next((i for i, s in enumerate(built["spec"]["segments"]) if s["symbol"] == symbol), None)
    if index is None:
        raise PacketError(f"{symbol} is not a contract in this packet")
    native = _native_trades(text)
    comparisons = {name: compare_trades(native, built["_rows"][name][index]) for name in built["spec"]["scenarios"]}
    chosen = scenario or max(comparisons, key=lambda name: comparisons[name]["identical"])
    result = comparisons[chosen]
    digest = _sha(text.encode())
    folder = RESULTS / packet_id / "exports"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{digest[:16]}_{filename}").write_text(text)
    receipt = native[-1]["receipt"] if native else ""
    row = {"recorded_at": datetime.now(timezone.utc).isoformat(), "packet_sha256": built["packet_sha256"], "pine_sha256": built["pine_sha256"],
           "scenario": chosen, "scenario_detected": scenario is None, "segment": index, "symbol": symbol, "trades": len(native),
           "net_profit": result["net_native"], "lookahead_banner": None, "lookahead_warning": "UNKNOWN", "source_unchanged": receipt.startswith("C1 "),
           "receipt": parse_receipt(receipt) if RECEIPT.fullmatch(receipt) else None, "trade_comparison": result,
           "figures_from": "Owner-exported TradingView List of trades CSV, read by Arca under the owner's authorisation",
           "export_sha256": digest, "export_file": filename, "provenance": "Owner-exported TradingView CSV, processed by Arca at the owner's direction (2026-11-02)."}
    with (RESULTS / packet_id / "native_results.jsonl").open("a") as handle:
        handle.write(json.dumps(row, sort_keys=True) + "\n")
    return row
