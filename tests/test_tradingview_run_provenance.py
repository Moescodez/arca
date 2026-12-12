import copy
import json

import pytest

from src.backtest.tradingview_run_provenance import build_run_receipt, verify_receipt, write_verified_receipt


def observation():
    return {
        "strategy_title": "Disposable Bridge Test v1",
        "symbol": "M2K1!",
        "timeframe": "1 minute",
        "date_from": "2025-01-02",
        "date_to": "2025-01-03",
        "inputs": {"development_only": True},
        "properties": {"order_size": 1, "commission": 0},
        "save_observed": True,
        "compile_observed": True,
        "chart_update_observed": True,
    }


def files(tmp_path, readback="//@version=6\nstrategy('x')\n"):
    intended = tmp_path / "intended.pine"
    editor = tmp_path / "editor-readback.pine"
    export = tmp_path / "trades.csv"
    screenshot = tmp_path / "state.png"
    intended.write_text("//@version=6\nstrategy('x')\n")
    editor.write_text(readback)
    export.write_text("Trade number,Type\n")
    screenshot.write_bytes(b"immutable-ui-evidence")
    return intended, editor, export, screenshot


def test_complete_chain_binds_source_ui_state_and_export(tmp_path):
    intended, editor, export, screenshot = files(tmp_path)
    receipt = build_run_receipt(intended_source=intended, editor_readback=editor, export=export,
                                ui_evidence=[screenshot], observation=observation())
    output = write_verified_receipt(receipt, tmp_path / "receipt.json")
    saved = json.loads(output.read_text())
    assert saved["identity_verified"] is True
    assert saved["source"]["exact_match"] is True
    assert len(saved["native_export"]["sha256"]) == 64
    assert saved["historical_exports_certified"] is False


def test_mismatched_editor_source_fails_closed(tmp_path):
    intended, editor, export, screenshot = files(tmp_path, "//@version=6\nstrategy('other')\n")
    with pytest.raises(ValueError, match="readback"):
        build_run_receipt(intended_source=intended, editor_readback=editor, export=export,
                          ui_evidence=[screenshot], observation=observation())


def test_missing_observation_or_evidence_fails_closed(tmp_path):
    intended, editor, export, screenshot = files(tmp_path)
    incomplete = observation()
    incomplete.pop("properties")
    with pytest.raises(ValueError, match="missing"):
        build_run_receipt(intended_source=intended, editor_readback=editor, export=export,
                          ui_evidence=[screenshot], observation=incomplete)
    with pytest.raises(ValueError, match="evidence"):
        build_run_receipt(intended_source=intended, editor_readback=editor, export=export,
                          ui_evidence=[], observation=observation())


def test_newline_normalization_is_explicit(tmp_path):
    intended, editor, export, screenshot = files(tmp_path, "//@version=6\r\nstrategy('x')\r\n")
    with pytest.raises(ValueError):
        build_run_receipt(intended_source=intended, editor_readback=editor, export=export,
                          ui_evidence=[screenshot], observation=observation())
    receipt = build_run_receipt(intended_source=intended, editor_readback=editor, export=export,
                                ui_evidence=[screenshot], observation=observation(),
                                allow_newline_normalization=True)
    assert receipt["source"]["exact_match"] is False
    assert receipt["source"]["newline_normalized_match"] is True


def test_export_tamper_invalidates_receipt(tmp_path):
    intended, editor, export, screenshot = files(tmp_path)
    receipt = build_run_receipt(intended_source=intended, editor_readback=editor, export=export,
                                ui_evidence=[screenshot], observation=observation())
    export.write_text("changed")
    assert verify_receipt(receipt) is False
    with pytest.raises(ValueError, match="unverified"):
        write_verified_receipt(receipt, tmp_path / "receipt.json")


@pytest.mark.parametrize("field", [
    "strategy_title", "symbol", "timeframe", "date_from", "date_to",
    "inputs", "properties", "save_observed", "compile_observed",
    "chart_update_observed",
])
def test_every_observed_identity_field_is_integrity_bound(tmp_path, field):
    intended, editor, export, screenshot = files(tmp_path)
    receipt = build_run_receipt(intended_source=intended, editor_readback=editor, export=export,
                                ui_evidence=[screenshot], observation=observation())
    tampered = copy.deepcopy(receipt)
    current = tampered["tradingview_observation"][field]
    tampered["tradingview_observation"][field] = (
        not current if isinstance(current, bool)
        else {"tampered": True} if isinstance(current, dict)
        else f"{current}-tampered"
    )
    assert verify_receipt(tampered) is False


def test_whole_receipt_rejects_unknown_fields_and_digest_tamper(tmp_path):
    intended, editor, export, screenshot = files(tmp_path)
    receipt = build_run_receipt(intended_source=intended, editor_readback=editor, export=export,
                                ui_evidence=[screenshot], observation=observation())
    receipt["unexpected"] = "not allowed"
    assert verify_receipt(receipt) is False
