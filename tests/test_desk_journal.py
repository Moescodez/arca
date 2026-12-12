import json
import os
import socket
import stat
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.desk import journal as J

NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)          # 10:00 ET
CALL = {"occ_symbol": "TQQQ261204C00080000"}                          # expires 2026-12-04
PUT = {"occ_symbol": "SQQQ261204P00020000"}
REGISTRY = Path(__file__).resolve().parents[1] / "data/research/experiment_registry.jsonl"


def quote(bid=0.03, ask=0.04, **kw):
    return {"source": "MANUAL_OBSERVATION", "quote_time": NOW.isoformat(), "bid": bid, "ask": ask, **kw}


def plan(path, mode="LIVE", price=0.04, qty=1, contract=CALL, structure="long_call", underlying="TQQQ", **kw):
    return J.plan(mode=mode, underlying=underlying, structure=structure, contract=contract, quantity=qty, limit_price=price,
                  quote=kw.pop("q", quote(max(price - 0.01, 0.01), price)), thesis=kw.pop("thesis", "test"), now=NOW, path=path, **kw)


@pytest.fixture
def jpath(tmp_path):
    return tmp_path / "data/journal/desk_journal.jsonl"


def test_live_plan_checked_against_live_limit(jpath):
    ok = plan(jpath, price=0.04)
    assert ok["event_type"] == "PLAN" and ok["trade_id"] == "L-20261124-001" and ok["mode"] == "LIVE"
    assert ok["payload"]["risk"]["limit_usd"] == 5.0 and ok["payload"]["risk"]["verdict"] == "WITHIN_BUDGET"
    over = plan(jpath, price=0.10)
    assert over["event_type"] == "PLAN_REJECTED" and over["trade_id"] == "L-20261124-002"
    with pytest.raises(J.JournalError, match="rejected"):
        J.entry(over["trade_id"], quantity=1, avg_price=0.10, fill_time=NOW.isoformat(), source="BROKER_CONFIRMATION", path=jpath)


def test_paper_uses_technical_budget_and_separate_ids(jpath):
    p1 = plan(jpath, mode="PAPER", price=0.49)
    p2 = plan(jpath, mode="PAPER", price=0.20)
    assert (p1["event_type"], p1["trade_id"], p2["trade_id"]) == ("PLAN", "P-20261124-001", "P-20261124-002")
    assert p1["payload"]["risk"]["limit_usd"] == 50.0
    assert plan(jpath, price=0.49)["event_type"] == "PLAN_REJECTED"          # the same price is rejected LIVE at $5
    assert plan(jpath, mode="PAPER", price=0.50)["event_type"] == "PLAN_REJECTED"


@pytest.mark.parametrize("bad_quote,msg", [
    ({"source": "tradingview_mcp", "quote_time": NOW.isoformat(), "bid": 0.03, "ask": 0.04}, "MANUAL_OBSERVATION"),
    ({"source": "MANUAL_OBSERVATION", "bid": 0.03, "ask": 0.04}, "quote_time"),
    ({"source": "MANUAL_OBSERVATION", "quote_time": "2026-11-24T10:00:00", "bid": 0.03, "ask": 0.04}, "offset"),
    ({"source": "MANUAL_OBSERVATION", "quote_time": NOW.isoformat(), "bid": 0.05, "ask": 0.04}, "crossed"),
])
def test_bad_quotes_refused(jpath, bad_quote, msg):
    with pytest.raises(J.JournalError, match=msg):
        plan(jpath, q=bad_quote)
    assert not jpath.exists()


@pytest.mark.parametrize("text", ["email me at someone@example.com", "acct 123456789012", "my password is x",
                                  "api key abc", "routing 0210", "Account number 55"])
def test_sensitive_free_text_refused(jpath, text):
    with pytest.raises(J.JournalError, match="credentials or account"):
        plan(jpath, thesis=text)


@pytest.mark.parametrize("kw,msg", [
    ({"contract": {"occ_symbol": "QQQ261204C00080000"}}, "occ_symbol"),
    ({"contract": {"occ_symbol": "SQQQ261204C00080000"}}, "underlying"),
    ({"contract": {"occ_symbol": "TQQQ261204C00080000", "strike": 81}}, "strike"),
    ({"contract": PUT, "underlying": "SQQQ"}, "long_put"),
    ({"structure": "short_put"}, "structure"),
    ({"mode": "DEMO"}, "LIVE or PAPER"),
    ({"qty": 0}, "quantity"),
])
def test_invalid_plans_refused(jpath, kw, msg):
    with pytest.raises(J.JournalError, match=msg):
        plan(jpath, **kw)


def test_payload_is_allow_listed_and_has_no_account_fields(jpath):
    p = plan(jpath)["payload"]
    assert set(p) == {"underlying", "structure", "contract", "quantity", "limit_price", "quote", "exits", "exits_note",
                      "setup_tags", "thesis", "days_to_expiry", "risk", "conviction", "conviction_reason"}
    with pytest.raises(TypeError):
        J.plan(mode="LIVE", underlying="TQQQ", structure="long_call", contract=CALL, quantity=1, limit_price=0.04,
               quote=quote(), account_number="1", path=jpath)


def test_fill_sources_breaches_and_exits(jpath):
    live = plan(jpath, price=0.04)                       # $4.09 max loss: 1 contract allowed at the $5 live limit
    with pytest.raises(J.JournalError, match="BROKER_CONFIRMATION"):
        J.entry(live["trade_id"], quantity=1, avg_price=0.04, fill_time=NOW.isoformat(), source="PAPER_ASSUMED", path=jpath)
    e = J.entry(live["trade_id"], quantity=2, avg_price=0.05, fill_time=NOW.isoformat(), source="BROKER_CONFIRMATION", path=jpath)
    assert set(e["payload"]["breaches"]) == {"ENTRY_ABOVE_PLANNED_QUANTITY", "ENTRY_ABOVE_RISK_LIMIT", "FILL_ABOVE_LIMIT_PRICE"}
    with pytest.raises(J.JournalError, match="open quantity"):
        J.exit(live["trade_id"], quantity=3, avg_price=0.06, fill_time=NOW.isoformat(), source="BROKER_CONFIRMATION",
               reason="target", path=jpath)
    x = J.exit(live["trade_id"], quantity=2, avg_price=0.02, fill_time="2026-12-04T15:00:00Z", source="BROKER_CONFIRMATION",
               reason="time", path=jpath)
    assert x["payload"]["breaches"] == ["EXIT_ON_OR_AFTER_EXPIRATION_DAY"]
    paper = plan(jpath, mode="PAPER", price=0.30)
    pe = J.entry(paper["trade_id"], quantity=1, avg_price=0.30, fill_time=NOW.isoformat(), source="PAPER_ASSUMED",
                 fill_rule="filled at the ask", path=jpath)
    assert pe["mode"] == "PAPER" and pe["payload"]["breaches"] == [] and pe["payload"]["fill_rule"] == "filled at the ask"


def test_cancel_correction_and_note_rules(jpath):
    a = plan(jpath, mode="PAPER", price=0.30)
    J.cancel(a["trade_id"], reason="setup failed", path=jpath)
    with pytest.raises(J.JournalError, match="cancelled"):
        J.entry(a["trade_id"], quantity=1, avg_price=0.3, fill_time=NOW.isoformat(), source="PAPER_ASSUMED", path=jpath)
    b = plan(jpath, mode="PAPER", price=0.30)
    e = J.entry(b["trade_id"], quantity=1, avg_price=0.31, fill_time=NOW.isoformat(), source="PAPER_ASSUMED", path=jpath)
    with pytest.raises(J.JournalError, match="cannot be cancelled"):
        J.cancel(b["trade_id"], reason="x", path=jpath)
    c = J.correction(b["trade_id"], target_event_id=e["event_id"], field="avg_price", new_value=0.30, reason="typo", path=jpath)
    assert c["payload"]["old_value"] == 0.31 and c["payload"]["new_value"] == 0.30
    with pytest.raises(J.JournalError, match="cannot be corrected"):
        J.correction(b["trade_id"], target_event_id=b["event_id"], field="limit_price", new_value=1.0, reason="x", path=jpath)
    with pytest.raises(J.JournalError, match="not part of this trade"):
        J.correction(b["trade_id"], target_event_id=a["event_id"], field="avg_price", new_value=1.0, reason="x", path=jpath)
    with pytest.raises(J.JournalError, match="mode"):
        J.note(mode="LIVE", trade_id=b["trade_id"], text="x", path=jpath)
    assert J.note(mode="PAPER", text="market closed early", path=jpath)["trade_id"] is None


def test_append_only_prefix_and_permissions(jpath):
    plan(jpath)
    first = jpath.read_bytes()
    plan(jpath, mode="PAPER", price=0.2)
    assert jpath.read_bytes().startswith(first)
    assert stat.S_IMODE(os.stat(jpath).st_mode) == 0o600
    assert J.verify(jpath, backups=jpath.parent)["status"] == "VERIFIED"


def test_tampering_detected_and_append_refused(jpath):
    plan(jpath)
    plan(jpath, mode="PAPER", price=0.2)
    lines = jpath.read_text().splitlines()
    row = json.loads(lines[0])
    row["payload"]["limit_price"] = 0.01
    jpath.write_text("\n".join([json.dumps(row, sort_keys=True, separators=(",", ":"))] + lines[1:]) + "\n")
    assert J.verify(jpath, backups=jpath.parent)["status"] == "BROKEN"
    with pytest.raises(J.JournalError, match="hash mismatch"):
        plan(jpath)


def test_unknown_schema_makes_journal_read_only(jpath):
    plan(jpath)
    with open(jpath, "a") as f:
        f.write(json.dumps({"schema": "desk.journal.v9", "seq": 2}) + "\n")
    with pytest.raises(J.JournalError, match="unknown schema"):
        plan(jpath)


def test_observations_are_market_mode_and_latest_wins(jpath):
    J.observe(key="qqq_last", value=500.0, observed_at="2026-11-24T14:50:00Z", path=jpath, now=NOW)
    J.observe(key="qqq_last", value=501.5, observed_at="2026-11-24T14:55:00Z", path=jpath, now=NOW)
    o = J.observe(key="trend", value="uptrend", observed_at=NOW.isoformat(), path=jpath, now=NOW)
    assert o["mode"] == "MARKET" and o["trade_id"] is None
    assert J.latest_observations(jpath)["qqq_last"]["value"] == 501.5
    for bad in ({"key": "qqq_last", "value": "high"}, {"key": "trend", "value": "sideways"}, {"key": "password", "value": 1}):
        with pytest.raises(J.JournalError):
            J.observe(observed_at=NOW.isoformat(), path=jpath, now=NOW, **bad)
    with pytest.raises(J.JournalError, match="never stored"):
        J.observe(key="qqq_last", value=1.0, observed_at=NOW.isoformat(), source="tradingview_mcp", path=jpath)
    with pytest.raises(J.JournalError, match="invalid mode"):
        J._append(jpath, "MARKET", None, "PLAN", {}, NOW)
    assert J.verify(jpath, backups=jpath.parent)["observations"] == 3


def test_no_network_and_registry_unchanged(jpath, monkeypatch):
    before = REGISTRY.read_bytes() if REGISTRY.exists() else b""
    monkeypatch.setattr(socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    plan(jpath)
    assert (REGISTRY.read_bytes() if REGISTRY.exists() else b"") == before


def test_conviction_is_recorded_and_validated(jpath):
    p = plan(jpath, mode="PAPER", price=0.30, conviction=3, conviction_reason="all items aligned")
    assert p["payload"]["conviction"] == 3 and p["schema"] == "desk.journal.v1.1"
    for bad in (0, 4, "3", True):
        with pytest.raises(J.JournalError, match="conviction"):
            plan(jpath, mode="PAPER", price=0.30, conviction=bad)


def _closed(jpath, entry=0.30, exit_px=0.45):
    p = plan(jpath, mode="PAPER", price=entry)
    J.entry(p["trade_id"], quantity=1, avg_price=entry, fill_time=NOW.isoformat(), source="PAPER_ASSUMED", path=jpath)
    J.exit(p["trade_id"], quantity=1, avg_price=exit_px, fill_time=NOW.isoformat(), source="PAPER_ASSUMED", reason="target", path=jpath)
    return p["trade_id"]


def test_review_only_on_closed_trades_with_known_tags(jpath):
    open_trade = plan(jpath, mode="PAPER", price=0.30)
    J.entry(open_trade["trade_id"], quantity=1, avg_price=0.30, fill_time=NOW.isoformat(), source="PAPER_ASSUMED", path=jpath)
    with pytest.raises(J.JournalError, match="closed trade"):
        J.review(open_trade["trade_id"], mfe_premium=0.5, path=jpath)
    tid = _closed(jpath)
    r = J.review(tid, mfe_premium=0.55, mae_premium=0.20, mistake_tags=["early_exit", "early_exit"], notes="sold too soon", path=jpath)
    assert r["event_type"] == "REVIEW" and r["payload"]["mistake_tags"] == ["early_exit"] and r["payload"]["source"] == "MANUAL_OBSERVATION"
    with pytest.raises(J.JournalError, match="unknown mistake tags"):
        J.review(tid, mistake_tags=["bad_luck"], path=jpath)
    with pytest.raises(J.JournalError, match="cannot exceed"):
        J.review(tid, mfe_premium=0.30, mae_premium=0.40, path=jpath)
    with pytest.raises(J.JournalError, match="credentials or account"):
        J.review(tid, notes="my password is x", path=jpath)


def test_v1_and_v1_1_lines_read_together(jpath):
    J.SCHEMA, saved = "desk.journal.v1", J.SCHEMA
    try:
        plan(jpath, mode="PAPER", price=0.30)
    finally:
        J.SCHEMA = saved
    plan(jpath, mode="PAPER", price=0.30, conviction=2)
    assert [r["schema"] for r in J.read(jpath)] == ["desk.journal.v1", "desk.journal.v1.1"]
    assert J.verify(jpath, backups=jpath.parent)["status"] == "VERIFIED"
