from datetime import datetime, timezone

from src.research import arca_options_brief as B

OPEN = datetime(2026, 11, 16, 15, 0, tzinfo=timezone.utc)      # Monday 10:00 ET
CLOSED = datetime(2026, 11, 13, 21, 30, tzinfo=timezone.utc)   # Friday 16:30 ET


def quote(**k):
    q = {"contract": "XLV270319C00190000", "source": "broker-test", "fetched_at": OPEN.isoformat(), "quote_time": OPEN.isoformat(),
         "feed_delay_seconds": 0, "bid": 8.5, "ask": 8.9, "open_interest": 2926}
    q.update(k)
    return q


def idea(**k):
    base = {key: f"text for {key}" for key, _ in B.FIELDS}
    base.update(horizon="swing", evidence_confidence="DISCRETIONARY_UNVALIDATED: test",
                price_timestamp={"price": 188.85, "timestamp": "2026-11-13T21:00:00+00:00", "source": "yfinance"}, quote=quote())
    base.update(k)
    return base


def test_quote_gate_fails_closed():
    assert B.check_quote(quote(), now=OPEN)["status"] == "VERIFIED_LIVE"
    assert B.check_quote(quote(fetched_at=CLOSED.isoformat(), quote_time=CLOSED.isoformat()), now=CLOSED)["status"] == "CLOSING_SNAPSHOT"
    for bad, text in ((dict(bid=6.85, ask=6.75), "crossed"), (dict(bid=8.05, ask=8.05), "locked"), (dict(bid=0), "one-sided"),
                      (dict(bid=6.5, ask=10.75), "spread"), (dict(open_interest=None), "open interest not provided"),
                      (dict(open_interest=12), "below"), (dict(fetched_at="2026-11-16T15:00:00"), "UTC offset"), (dict(source=None), "missing source")):
        result = B.check_quote(quote(**bad), now=OPEN)
        assert result["status"] == "REJECTED" and any(text in r for r in result["reasons"]), bad
    old = B.check_quote(quote(), now=datetime(2026, 11, 16, 15, 45, tzinfo=timezone.utc))
    assert old["status"] == "REJECTED" and "minutes ago" in old["reasons"][0]
    assert B.check_quote(None)["status"] == "REJECTED"


def test_verdicts_follow_the_quote_and_fields():
    assert B.validate_idea(idea(), now=OPEN)["verdict"] == "CONTRACT_CANDIDATE"
    assert B.validate_idea(idea(quote=quote(fetched_at=CLOSED.isoformat(), quote_time=CLOSED.isoformat())), now=CLOSED)["verdict"] == "CONDITIONAL"
    assert B.validate_idea(idea(quote=quote(quote_time=None)), now=OPEN)["verdict"] == "CONDITIONAL"
    assert B.validate_idea(idea(quote=quote(bid=7, ask=6)), now=OPEN)["verdict"] == "UNDERLYING_ONLY"
    no_quote = idea(quote=None, **{k: "NOT AVAILABLE: no live chain" for k in B.CONTRACT_FIELDS})
    assert B.validate_idea(no_quote, now=OPEN)["verdict"] == "UNDERLYING_ONLY"
    assert B.validate_idea(idea(quote=None), now=OPEN)["verdict"] == "INCOMPLETE"   # contract fields claimed without a quote
    assert B.validate_idea(idea(decision="NO_TRADE"), now=OPEN)["verdict"] == "NO_TRADE"


def test_required_labels_and_fields():
    assert "field 19" in " ".join(B.validate_idea(idea(no_trade_conditions=""), now=OPEN)["problems"])
    assert B.validate_idea(idea(horizon="tactical"), now=OPEN)["verdict"] == "INCOMPLETE"
    assert B.validate_idea(idea(horizon="tactical", risk_label="HIGH RISK"), now=OPEN)["verdict"] == "CONTRACT_CANDIDATE"
    assert B.validate_idea(idea(evidence_confidence="HIGH"), now=OPEN)["verdict"] == "INCOMPLETE"
    assert B.validate_idea(idea(price_timestamp={"price": 1, "timestamp": "today", "source": "x"}), now=OPEN)["verdict"] == "INCOMPLETE"


def test_stored_render_redacts_sources_that_bar_storage():
    tv = {"value": "IV 13.8%, delta 0.50", "source": "tradingview_mcp"}
    brief = {"title": "T", "ideas": [idea(iv_greeks=tv)]}
    stored, shown = B.render(brief, now=OPEN), B.render(brief, now=OPEN, stored=False)
    assert "IV 13.8%" not in stored and "section 27.3" in stored
    assert "IV 13.8%, delta 0.50 (tradingview_mcp)" in shown
    assert "CONTRACT_CANDIDATE 1" in stored and stored.count("\n1. **Ticker and company:**") == 1


def test_non_finite_bid_or_ask_is_rejected():
    for bad in (dict(bid=float("nan")), dict(ask=float("nan")), dict(ask=float("inf"))):
        result = B.check_quote(quote(**bad), now=OPEN)
        assert result["status"] == "REJECTED" and "non-finite" in result["reasons"][0], bad


def test_fetch_time_is_never_an_observation_time():
    """2026-11-14 owner rule: a contract fetched during market hours is not VERIFIED_LIVE without its own bid/ask time."""
    yahoo_like = quote(source="yfinance", quote_time=None, feed_delay_seconds=None)
    r = B.check_quote(yahoo_like, now=OPEN)
    assert r["status"] == "CONDITIONAL" and "broker-side quote" in r["reasons"][0] and "fetch time" in r["reasons"][0]
    delayed = B.check_quote(quote(feed_delay_seconds=900), now=OPEN)
    assert delayed["status"] == "CONDITIONAL" and "delayed" in delayed["reasons"][0]
    unstated = B.check_quote(quote(feed_delay_seconds=None), now=OPEN)
    assert unstated["status"] == "CONDITIONAL" and "not stated" in unstated["reasons"][0]
    after_close = quote(quote_time="2026-11-13T21:30:00+00:00")  # fetched Monday, observed Friday 16:30 ET
    assert B.check_quote(after_close, now=OPEN)["status"] == "CLOSING_SNAPSHOT"
    last_minute = B.check_quote(quote(quote_time="2026-11-13T20:59:00+00:00"), now=OPEN)  # Friday 15:59 ET: in session, days old
    assert last_minute["status"] == "REJECTED" and "minutes ago" in last_minute["reasons"][0]
    assert B.check_quote(quote(quote_time="not a time"), now=OPEN)["status"] == "REJECTED"
