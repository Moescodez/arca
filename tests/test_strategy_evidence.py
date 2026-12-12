"""The evidence page must report saved results exactly and fail closed."""
import shutil

import pytest

from src.app import strategy_evidence as evidence
from src.research import prospective_futures_collector as collector

pytestmark = pytest.mark.skipif(not evidence.LIBRARY.exists(), reason="local evidence library not present")


def _clear():
    for cached in (evidence._manifest, evidence.library, evidence.strategy_detail, evidence.overlap):
        cached.cache_clear()


def test_library_keeps_every_registered_configuration_including_losses():
    data = evidence.library()
    assert data["registered"] == 40
    assert data["qualified"] == 1
    assert data["positive_both"] == 5
    assert sum(s["net"] < 0 for s in data["strategies"]) > 0
    assert data["scope"]["independently_validated"] is False
    assert data["scope"]["broker_execution_enabled"] is False
    assert data["c1_independent_evaluation"].startswith("BLOCKED")


def test_every_traded_configuration_reconciles_to_saved_metrics():
    for strategy in evidence.library()["strategies"]:
        detail = evidence.strategy_detail(strategy["id"])
        if detail["tiers"] is None:
            assert strategy["trades"] == 0
            continue
        for tier in detail["tiers"].values():
            metrics = tier["metrics"]
            assert sum(t["net"] for t in tier["trades"]) == pytest.approx(metrics["net_profit"], abs=.01)
            assert sum(m["net"] for m in tier["months"]) == pytest.approx(metrics["net_profit"], abs=.01)
            assert len(tier["trades"]) == metrics["trades"]
            assert tier["reconciled_drawdown"]["minute_close"] == pytest.approx(metrics["minute_close_max_drawdown"], abs=.01)
            assert tier["reconciled_drawdown"]["intrabar"] == pytest.approx(metrics["intrabar_max_drawdown_upper_bound"], abs=.01)


def test_mnq_c1_matches_published_report_figures():
    tiers = evidence.strategy_detail("MNQ-C1")["tiers"]
    assert tiers["base"]["metrics"]["net_profit"] == pytest.approx(3587.06, abs=.01)
    assert tiers["stress"]["metrics"]["net_profit"] == pytest.approx(2888.28, abs=.01)


def test_excursions_are_in_r_and_bound_the_realized_result():
    trades = evidence.strategy_detail("MNQ-C1")["tiers"]["base"]["trades"]
    assert all(t["mae_r"] is not None and t["mfe_r"] is not None for t in trades)
    first = trades[0]
    assert first["mae_r"] == pytest.approx(8 / 28) and first["mfe_r"] == pytest.approx(2.0)
    # A stop-out cannot be smaller than the adverse move that caused it; a 2R target needs 2R in favour.
    assert all(t["mae_r"] >= .99 for t in trades if t["reason"].startswith("STOP") and t["net_r"] < -.9)
    assert all(t["mfe_r"] >= 1.99 for t in trades if t["reason"] == "TARGET_2R")


def test_drawdown_stays_underwater_on_sessions_without_a_position():
    tier = evidence.strategy_detail("MNQ-C1")["tiers"]["base"]
    assert min(p["drawdown_intrabar"] for p in tier["curve"]) == pytest.approx(-tier["metrics"]["intrabar_max_drawdown_upper_bound"], abs=.01)
    idle = [(a, b) for a, b in zip(tier["curve"], tier["curve"][1:]) if b["trades"] == 0]
    assert any(a["drawdown_close"] < 0 for a, _ in idle)
    for a, b in idle:
        assert b["equity"] == a["equity"]
        assert b["drawdown_close"] <= 0
        if a["drawdown_close"] < 0 and a["trades"] == 0:
            assert b["drawdown_close"] == pytest.approx(a["drawdown_close"])


def test_changed_result_fails_closed(tmp_path, monkeypatch):
    source = evidence.LIBRARY / "micro_extension_v1/results/MNQ/C1/slip1/metrics.json"
    copy = tmp_path / "metrics.json"
    shutil.copy(source, copy)
    copy.write_text(copy.read_text().replace("3587", "9587"))
    monkeypatch.setattr(evidence, "ROOT", tmp_path)
    monkeypatch.setattr(evidence, "_manifest", lambda: {"metrics.json": "0" * 64})
    with pytest.raises(evidence.EvidenceIntegrityError):
        evidence._verified(copy)


def test_unknown_identifier_is_rejected_not_used_as_a_path():
    _clear()
    with pytest.raises(KeyError):
        evidence.strategy_detail("../../../../.env")


def test_overlap_is_symmetric_and_labelled_descriptive():
    data = evidence.overlap()
    cells = {(c["row"], c["column"]): c for c in data["cells"]}
    for (row, column), cell in cells.items():
        assert cell["correlation"] == pytest.approx(cells[(column, row)]["correlation"])
    assert all(cells[(i, i)]["correlation"] == pytest.approx(1) for i in data["ids"])
    assert "Descriptive only" in data["note"]


def test_collector_failure_output_masks_the_provider_key():
    message = "ConnectionError:GET /futures/v1/aggs/ESZ6?limit=50000&apiKey=abc123SECRETvalue456 failed"
    masked = collector.mask_secrets(message)
    assert "abc123SECRETvalue456" not in masked
    assert "ESZ6" in masked
