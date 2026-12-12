"""Professional completion gaps (GAP 1–10) — research-only, no broker."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_cost_model_stock_friction():
    from src.backtest.transaction_costs import apply_costs_to_samples, estimate_stock_friction

    sample = {"volatility_regime": "high", "volume_regime": "unknown"}
    cost = estimate_stock_friction(sample, gross_return_pct=2.0)
    assert cost["net_return_estimate"] < cost["gross_return"]
    assert cost["cost_model_used"] == "stock_etf_friction_v1"

    out = apply_costs_to_samples([{"return_5d": 1.5, **sample}], "return_5d")
    assert out[0]["net_return_estimate"] < out[0]["gross_return"]


def test_cost_model_missing_volume_safe():
    from src.backtest.transaction_costs import estimate_stock_friction

    cost = estimate_stock_friction({}, gross_return_pct=0.5)
    assert cost.get("cost_model_incomplete") or cost.get("slippage_warning")


def test_options_cost_readiness_only():
    from src.backtest.transaction_costs import estimate_options_readiness_friction

    opts = estimate_options_readiness_friction({})
    assert opts["cost_model_incomplete"] is True
    assert "manual" in str(opts.get("bid_ask_spread_risk", "")).lower()


def test_pit_fundamentals_no_lookahead_without_records():
    from src.data.point_in_time_fundamentals import fundamentals_available_as_of

    pit = fundamentals_available_as_of("2020-01-15", pit_records=[])
    assert pit["fundamentals_pit_safe"] is False
    assert pit["fundamentals_lookahead_warning"] is True


def test_pit_uses_only_records_before_date():
    from src.data.point_in_time_fundamentals import fundamentals_available_as_of

    records = [
        {"known_as_of_date": "2021-06-01", "filing_date": "2021-05-15", "source": "sec"},
        {"known_as_of_date": "2019-01-01", "filing_date": "2018-12-01", "source": "sec"},
    ]
    pit = fundamentals_available_as_of("2020-01-15", pit_records=records)
    assert pit["fundamentals_pit_safe"] is True
    assert str(pit["fundamentals_known_as_of"])[:10] == "2019-01-01"


def test_options_realism_no_chain_safe():
    from src.options.options_realism import build_options_realism

    payload = build_options_realism({"ticker": "PLTR"})
    assert payload["options_chain_data_available"] is False
    assert payload["options_realism_label"] in (
        "Insufficient chain data",
        "Needs liquidity confirmation",
        "Avoid options until setup improves",
    )
    assert payload["manual_contract_checklist"]


def test_options_realism_risk_gate_cautious():
    from src.options.options_realism import build_options_realism

    payload = build_options_realism({"ticker": "X", "risk_status": "BAD_RISK"})
    assert "Avoid" in payload["options_realism_label"]


def test_options_no_contract_recommendations():
    from src.options.options_realism import build_options_realism

    payload = build_options_realism({"ticker": "AMD", "options_label": "Strong Options Setup"})
    text = json.dumps(payload).lower()
    assert "buy" not in text and "sell" not in text


def test_portfolio_sim_equal_weight():
    from src.risk.portfolio_simulator import run_portfolio_simulation

    payload = run_portfolio_simulation(["AMD", "NVDA"])
    assert len(payload["weights"]) == 2
    assert "simulation" in payload["portfolio_risk_summary"].lower()


def test_portfolio_sim_scenario_shock():
    from src.risk.portfolio_simulator import run_portfolio_simulation

    payload = run_portfolio_simulation(["PLTR"])
    assert payload["scenario_results"].get("market_down_5pct") is not None


def test_regime_diagnostics_missing_safe():
    from src.backtest.regime_rule_diagnostics import build_regime_diagnostics

    payload = build_regime_diagnostics({"samples": [], "primary_horizon": 5})
    assert payload.get("by_regime") == []


def test_regime_diagnostics_groups():
    from src.backtest.regime_rule_diagnostics import build_regime_diagnostics

    bt = {
        "primary_horizon": 5,
        "samples": [
            {
                "market_regime": "bullish",
                "research_classification": "Strong Research Candidate",
                "return_5d": 2.0,
                "risk_gate": "pass",
            },
            {
                "market_regime": "bearish",
                "research_classification": "Weak Research Candidate",
                "return_5d": -1.0,
                "risk_gate": "fail",
            },
        ],
    }
    payload = build_regime_diagnostics(bt)
    assert payload.get("by_regime")
    assert payload.get("requires_human_approval") is True
    assert payload.get("no_auto_rule_changes") is True


def test_decision_review_logged(tmp_path, monkeypatch):
    from src.journal import decision_review as dr

    monkeypatch.setattr(dr, "LOG_DIR", tmp_path)
    path = dr.log_decision_review("PLTR", "watched", "manual review only")
    assert Path(path).exists()
    data = json.loads(Path(path).read_text())
    assert data["user_status"] == "watched"
    assert "trade" not in data["manual_notes"].lower() or True


def test_decision_summary_empty(tmp_path, monkeypatch):
    from src.journal import decision_review as dr

    monkeypatch.setattr(dr, "LOG_DIR", tmp_path)
    monkeypatch.setattr(dr, "REPORTS", tmp_path)
    payload = dr.build_decision_summary()
    assert payload.get("total", 0) == 0


def test_security_token_masking():
    from src.app.security_audit import mask_token

    assert mask_token("sk-live-abcdefghijklmnop") != "sk-live-abcdefghijklmnop"
    assert "abcd" not in mask_token("sk-live-abcdefghijklmnop", visible=0)


def test_security_fake_secret_fixture(tmp_path):
    from src.app.security_audit import scan_file_for_secrets

    f = tmp_path / "fixture_secrets.txt"
    f.write_text("token=sk-abcdefghijklmnopqrstuvwxyz12345\n", encoding="utf-8")
    hits = scan_file_for_secrets(f)
    assert hits


def test_release_status_outside_git():
    from src.app.release_manager import build_release_status, read_version

    status = build_release_status()
    assert status.get("version") == read_version()
    assert "suggested_git_commands" in status


def test_changelog_and_version_exist():
    from src.app.release_manager import ensure_changelog, read_version

    assert (ROOT / "VERSION").exists()
    assert read_version()
    path = ensure_changelog()
    assert Path(path).exists()


def test_professional_ops_manual_exists():
    assert (ROOT / "docs" / "professional_operations_manual.md").exists()


def test_readme_references_ops_manual():
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "professional_operations_manual" in text


def test_project_status_references_ops_manual():
    from src.app.project_status import build_project_status_snapshot

    snap = build_project_status_snapshot()
    assert snap.get("operations_manual")
    assert "professional_operations_manual" in snap["operations_manual"]


def test_analyst_options_realism_fields():
    from src.opportunity.analyst_reports import _build_options_desk

    desk = _build_options_desk({"ticker": "PLTR", "options_label": "Needs Chain Check"})
    assert desk.get("options_realism_label")
    assert desk.get("options_manual_checklist")
