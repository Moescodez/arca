"""Tests for PD1G / DATAEDGE1 market summary malformed data handling."""

from src.pro_dashboard.market_summary import build_market_summary, format_market_summary_markdown


def test_summary_generated_with_missing_ohlcv_safe():
    payload = build_market_summary([])
    assert payload["research_only"] is True
    assert "missing" in str(payload.get("missing_data_warnings")).lower() or payload["records_used"] == 0


def test_uses_source_confidence():
    records = [
        {"ticker": "AMD", "source_confidence_label": "Medium", "source_agreement_status": "OK", "theme": "Semis"},
    ]
    payload = build_market_summary(records, tickers=["AMD"])
    assert payload["records_used"] == 1


def test_no_fake_market_claims_when_empty():
    md = format_market_summary_markdown(build_market_summary([]))
    assert "manual review required" in md.lower() or "missing" in md.lower()


def test_handles_string_macro_context():
    records = [
        {"ticker": "AMD", "macro_context": "risk_on", "setup_label": "B", "theme": "Semis"},
        {"ticker": "SPY", "setup_label": "C", "trade_bias": "long", "data_status": "OK", "risk_status": "OK"},
    ]
    payload = build_market_summary(records, tickers=["AMD", "SPY"])
    assert payload["records_used"] >= 1
    assert payload.get("regime_bias") == "risk_on"
    malformed = payload.get("malformed_data_warnings") or []
    assert any(m.get("malformed_field") == "macro_context" for m in malformed)


def test_handles_string_where_dict_expected_analyst_reports():
    records = [
        {
            "ticker": "NVDA",
            "macro_context": {"context": "neutral"},
            "analyst_reports": "placeholder string desk",
            "source_confidence_label": "Low",
        }
    ]
    payload = build_market_summary(records, tickers=["NVDA"])
    assert payload["records_used"] == 1
    malformed = payload.get("malformed_data_warnings") or []
    assert any(m.get("malformed_field") == "analyst_reports" for m in malformed)


def test_handles_missing_source_agreement():
    records = [{"ticker": "PLTR", "macro_context": "neutral", "theme": "Software"}]
    payload = build_market_summary(records, tickers=["PLTR"])
    malformed = payload.get("malformed_data_warnings") or []
    assert any("source agreement missing" in (m.get("warning") or "").lower() for m in malformed)
    assert payload["records_used"] == 1


def test_handles_malformed_catalyst_theme_rows():
    records = [
        {
            "ticker": "COIN",
            "macro_context": "risk_off",
            "theme": ["Crypto", "Fintech"],
            "analyst_reports": {
                "catalyst_quartr": "Supportive catalyst label as string",
            },
        }
    ]
    payload = build_market_summary(records, tickers=["COIN"])
    assert payload["records_used"] == 1
    notes = payload.get("catalyst_theme_notes") or []
    assert notes or payload.get("malformed_data_warnings")


def test_skips_non_dict_record_rows():
    payload = build_market_summary(["bad-row", {"ticker": "AMD", "macro_context": "neutral"}])
    assert payload["records_used"] == 1
    malformed = payload.get("malformed_data_warnings") or []
    assert any(m.get("malformed_field") == "records[0]" for m in malformed)


def test_warning_included_instead_of_crash():
    md = format_market_summary_markdown(
        build_market_summary([{"ticker": "AMD", "macro_context": "bullish"}])
    )
    assert "Market Summary" in md
    assert "Malformed Data Warnings" in md or "missing" in md.lower()
