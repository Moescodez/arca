"""Packets must check the Pine source, show Arca's own figures, and record only what the owner types."""
import pytest

from src.research import experiment_registry as registry
from src.research import tradingview_packet as packets

PACKET = "mnq_c1_native_dev_v1"
needs_results = pytest.mark.skipif(not (packets.ROOT / "reports/futures/trade_first/micro_extension_v1/results/MNQ/C1/slip1/trades.csv").exists(),
                                   reason="saved C1 results not on this machine")


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    monkeypatch.setattr(packets, "RESULTS", tmp_path / "packets")
    return tmp_path


def test_port_passes_every_source_check():
    assert all(check["ok"] for check in packets.lint(packets.pine_source(PACKET)))


@pytest.mark.parametrize("bad", ['x = request.security(syminfo.tickerid, "5", close, lookahead = barmerge.lookahead_on)', "varip int n = 0",
                                 "strategy(\"x\", calc_on_order_fills = true)"])
def test_lookahead_and_realtime_constructs_fail(bad):
    source = packets.pine_source(PACKET).replace("calc_on_order_fills = false", "calc_on_order_fills = true") if "calc_on_order_fills" in bad else packets.pine_source(PACKET) + "\n" + bad
    assert not all(check["ok"] for check in packets.lint(source))


def test_unknown_or_unsafe_ids_are_refused():
    for bad in ("../x", "", "UPPER", "a" * 80):
        with pytest.raises(packets.PacketError):
            packets.packet(bad)


@needs_results
def test_reference_matches_saved_c1_by_contract():
    ref = packets.packet(PACKET)["reference"]
    assert [(r["trades"], r["net"]) for r in ref["base"]] == [(28, 1289.5), (40, 1514.84), (45, 114.26), (2, 668.46)]
    assert sum(r["net"] for r in ref["stress"]) == pytest.approx(2888.28, abs=.01)
    assert (ref["base"][2]["start_pnl"], ref["base"][2]["start_high"]) == (2804.34, 2976.0)


@needs_results
def test_recording_needs_registration_and_the_unchanged_source(isolated):
    ref = packets.packet(PACKET)["reference"]["base"][0]
    entry = {"scenario": "base", "segment": 0, "trades": 28, "net_profit": 1289.5, "entry_fingerprint": ref["entry_fingerprint"],
             "exit_fingerprint": ref["exit_fingerprint"], "targets": ref["targets"], "stops": ref["stops"], "flats": ref["flats"],
             "ioc_deviations": 0, "entry_minute_targets": 1, "incomplete_sessions": 0, "slippage_seen": 1, "source_unchanged": True}
    with pytest.raises(packets.PacketError, match="Register"):
        packets.record(PACKET, entry)
    assert packets.register(PACKET) is True
    assert packets.register(PACKET) is False
    with pytest.raises(packets.PacketError):
        packets.record(PACKET, {**entry, "source_unchanged": False})
    with pytest.raises(packets.PacketError):
        packets.record(PACKET, {**entry, "trades": "many"})
    packets.record(PACKET, entry)
    row = next(r for r in packets.results(PACKET)["comparison"] if r["scenario"] == "base" and r["segment"] == 0)
    assert row["status"] == "SAME_TRADES" and row["net_difference"] == 0
    assert "Not computed, exported or verified by Arca" in row["native"]["provenance"]


@needs_results
def test_pine_presets_match_arcas_segments_and_account_states():
    import re
    source = packets.pine_source(PACKET)
    built = packets.packet(PACKET)
    def table(name):
        lines = source.split(f"{name} = switch")[1].splitlines()[1:]
        block = "\n".join(line for line in iter(lambda: lines.pop(0) if lines and lines[0].startswith("    ") else None, None))
        return dict(re.findall(r'"([A-Za-z0-9 ]+)" => ([0-9.]+)', block))
    starts, ends, pnl, high = table("segStart"), table("segEnd"), table("startPnl"), table("startHigh")
    for scenario, rows in built["reference"].items():
        for segment, ref in zip(built["spec"]["segments"], rows):
            contract = segment["symbol"].split(":")[1]
            assert int(starts.get(contract, 20251216)) == segment["start"] and int(ends.get(contract, 20260102)) == segment["end"]
            assert float(pnl.get(ref["run"], 0)) == ref["start_pnl"] and float(high.get(ref["run"], 0)) == ref["start_high"]
            assert ref["run"] in source


def test_status_orders_signals_before_execution():
    ref = {"trades": 3, "net": 10.0, "entry_fingerprint": 5, "exit_fingerprint": 7}
    native = {"lookahead_banner": False, "slippage_seen": 1, "incomplete_sessions": 0, "trades": 3, "net_profit": 10.0, "entry_fingerprint": 5, "exit_fingerprint": 7}
    assert packets.status(native, ref, 1) == "SAME_TRADES"
    assert packets.status({**native, "exit_fingerprint": 8}, ref, 1) == "SAME_ENTRIES_EXITS_DIFFER"
    assert packets.status({**native, "entry_fingerprint": 6, "exit_fingerprint": 8}, ref, 1) == "SIGNALS_OR_ENTRIES_DIFFER"
    assert packets.status({**native, "slippage_seen": 3}, ref, 1) == "WRONG_SLIPPAGE_SETTING"
    assert packets.status({**native, "lookahead_banner": True}, ref, 1) == "LOOK_AHEAD_WARNING"


def test_fingerprint_matches_the_pine_formula():
    trades = [{"entry_time": "2025-06-20T10:05:00-04:00", "exit_time": "2025-06-20T10:30:00-04:00", "direction": "-1", "quantity": "3", "exit_reason": "STOP"}]
    em, xm = 1750428300 // 60, 1750429800 // 60
    assert packets.fingerprints(trades) == {"entry_fingerprint": (em * 2) % 1000003, "exit_fingerprint": (xm * 3) % 1000003, "targets": 0, "flats": 0, "stops": 1}


def test_deep_backtesting_runs_compare_count_and_net_without_fingerprints():
    ref = {"trades": 28, "net": 1289.5, "entry_fingerprint": 24112, "exit_fingerprint": 437119}
    native = {"lookahead_banner": False, "slippage_seen": None, "incomplete_sessions": None, "trades": 28, "net_profit": 1289.5,
              "entry_fingerprint": None, "exit_fingerprint": None}
    assert packets.status(native, ref, 1) == "AGGREGATE_RECONCILED"
    assert packets.status({**native, "net_profit": 1200.0}, ref, 1) == "SAME_COUNT_PNL_DIFFERS"


@needs_results
def test_registration_after_seeing_results_says_so(isolated):
    assert packets.register(PACKET, results_seen=True) is True
    row = [r for r in registry.read_registry() if r["event_type"] == "experiment_registration"][-1]
    assert row["historical_status"] == "REGISTERED_AFTER_RESULTS_SEEN_DIAGNOSTIC" and row["parameters"]["results_seen_before_registration"] is True
    recorded = packets.record(PACKET, {"scenario": "base", "segment": 0, "trades": 28, "net_profit": 1289.5, "source_unchanged": True, "trades_inspected": "1-3, 26-28"})
    assert recorded["trades_inspected_count"] == 6
    with pytest.raises(packets.PacketError):
        packets.record(PACKET, {"scenario": "base", "segment": 0, "trades": 28, "net_profit": 1289.5, "source_unchanged": True, "trades_inspected": "all of them"})


@needs_results
def test_receipt_reconciles_every_entry_and_all_but_the_last_exit():
    rows = packets.packet(PACKET)["_rows"]["base"][0]
    before, every = packets.fingerprints(rows[:-1]), packets.fingerprints(rows)
    net_before = round(sum(float(t["net_pnl"]) for t in rows[:-1]), 2)
    good = packets.parse_receipt(f"C1 S|n=28|fe={every['entry_fingerprint']}|fx={before['exit_fingerprint']}|net={net_before:.2f}")
    assert packets.receipt_check(good, rows, 1289.5)["status"] == "TRADE_LEVEL_RECONCILED"
    assert packets.receipt_check({**good, "fe": good["fe"] + 1}, rows, 1289.5)["status"] == "SIGNALS_OR_ENTRIES_DIFFER"
    assert packets.receipt_check({**good, "fx_before_last": 1}, rows, 1289.5)["status"] == "ENTRIES_AND_NET_MATCH_N1_EXIT_TIMING"
    assert packets.receipt_check({**good, "fx_before_last": 1, "net_before_last": 0.0}, rows, 1289.5)["status"] == "SAME_ENTRIES_EXITS_DIFFER"
    assert packets.receipt_check(good, rows, 1290.0)["status"] == "SAME_TRADES_PNL_DIFFERS"
    assert packets.receipt_check({**good, "n": 27}, rows, 1289.5)["status"] == "SIGNALS_OR_ENTRIES_DIFFER"
    with pytest.raises(packets.PacketError):
        packets.parse_receipt("C1 short")


def test_pine_receipt_uses_the_same_formulas_as_arca():
    source = packets.pine_source(PACKET)
    assert "feRun := (feRun * 31 + int(time_close / 60000) * (d == 1 ? 1 : 2)) % 1000003" in source
    assert "fxRun := (fxRun * 31 + int(strategy.closedtrades.exit_time(k) / 60000) * int(math.abs(strategy.closedtrades.size(k)))) % 1000003" in source
    assert '"|n=" + str.tostring(strategy.closedtrades + 1)' in source


def _export(rows, change=None):
    """A Strategy Tester List of trades CSV built from Arca's own ledger, in TradingView's column layout."""
    head = "Trade number,Type,Date and time,Signal,Price USD,Size (qty),Size (value),Net PnL USD,Return %,Commission USD,Cumulative PnL USD"
    lines, total = [head], 0.0
    for i, t in enumerate(rows, 1):
        side = "long" if t["direction"] == "1" else "short"
        total += float(t["net_pnl"])
        exit_time = t["exit_time"][:16].replace("T", " ")
        entry_time = t["entry_time"][:16].replace("T", " ")
        if change and change[0] == i:
            exit_time, entry_time = change[1].get("exit_time", exit_time), change[1].get("entry_time", entry_time)
        lines.append(f"{i},Exit {side},{exit_time},{t['exit_reason']},{t['exit']},{t['quantity']},0,{float(t['net_pnl']):.2f},0,{float(t['fees']):.2f},{total:.2f}")
        lines.append(f"{i},Entry {side},{entry_time},C1 x,{t['entry']},{t['quantity']},0,{float(t['net_pnl']):.2f},0,{float(t['fees']):.2f},{total:.2f}")
    return "﻿" + "\n".join(lines)


NAME = "C1_native_v1_CME_MINI_MNQM2025_2026-11-02_238ea.csv"


@needs_results
def test_import_reconciles_trade_by_trade_and_detects_the_scenario(isolated):
    packets.register(PACKET, results_seen=True)
    rows = packets.packet(PACKET)["_rows"]["stress"][0]
    row = packets.import_trade_list(PACKET, _export(rows), NAME)
    assert row["scenario"] == "stress" and row["trade_comparison"]["status"] == "TRADE_LEVEL_RECONCILED"
    n1 = next(i for i, t in enumerate(rows, 1) if t["exit_reason"] == "TARGET_2R" and t["exit_time"] == t["entry_time"])
    later = (packets.datetime.fromisoformat(rows[n1 - 1]["exit_time"]) + packets.timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M")
    assert packets.import_trade_list(PACKET, _export(rows, (n1, {"exit_time": later})), NAME, "stress")["trade_comparison"]["status"] == "RECONCILED_EXCEPT_KNOWN_N1"
    shifted = packets.import_trade_list(PACKET, _export(rows, (1, {"entry_time": "2025-04-24 10:45"})), NAME, "stress")
    assert shifted["trade_comparison"]["status"] == "SIGNAL_OR_ENTRY"


@needs_results
def test_import_refuses_other_files(isolated):
    packets.register(PACKET, results_seen=True)
    rows = packets.packet(PACKET)["_rows"]["base"][0]
    with pytest.raises(packets.PacketError):
        packets.import_trade_list(PACKET, _export(rows), "prices.csv")
    with pytest.raises(packets.PacketError):
        packets.import_trade_list(PACKET, "time,open,high,low,close\n1,2,3,4,5", NAME)
    with pytest.raises(packets.PacketError):
        packets.import_trade_list(PACKET, _export(rows), "C1_native_v1_CME_MINI_ESZ2025_2026-11-02_aa.csv")


def test_n1_that_turns_a_target_into_a_stop_is_still_n1():
    arca = [{"direction": "-1", "entry_time": "2025-09-12T10:00:00-04:00", "exit_time": "2025-09-12T10:00:00-04:00", "entry": "24044.5",
             "exit": "24033.5", "quantity": "10", "exit_reason": "TARGET_2R", "net_pnl": "207.8", "fees": "12.2"}]
    native = [{"side": "short", "entry_time": "2025-09-12 10:00", "exit_time": "2025-09-12 10:03", "entry": 24044.5, "exit": 24050.25,
               "quantity": 10, "reason": "STOP", "net": -127.2, "fees": 12.2}]
    result = packets.compare_trades(native, arca)
    assert result["status"] == "RECONCILED_EXCEPT_KNOWN_N1" and result["differences"][0]["fields"]["net"] == [207.8, -127.2]


@needs_results
def test_unobserved_lookahead_is_unknown_and_corrections_append(isolated):
    packets.register(PACKET, results_seen=True)
    rows = packets.packet(PACKET)["_rows"]["base"][0]
    row = packets.import_trade_list(PACKET, _export(rows), NAME)
    assert row["lookahead_banner"] is None and row["lookahead_warning"] == "UNKNOWN"
    path = packets.RESULTS / PACKET / "native_results.jsonl"
    before = path.read_text().count("\n")
    assert packets.correct_lookahead(PACKET, {("base", 0): "NOT_SEEN_IN_SCREENSHOTS"}) == 1
    assert path.read_text().count("\n") == before + 1
    entry = next(c for c in packets.results(PACKET)["comparison"] if c["scenario"] == "base" and c["segment"] == 0)
    assert entry["lookahead_warning"] == "NOT_SEEN_IN_SCREENSHOTS"
    assert packets.correct_lookahead(PACKET, {("base", 0): "NOT_SEEN_IN_SCREENSHOTS"}) == 0
