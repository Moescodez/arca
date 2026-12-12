"""The market study must be one-shot, bound to admitted data and faithful to the engine."""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import run_htf_market_study as study  # noqa: E402
import verify_htf_market_study as verifier  # noqa: E402
from src.backtest import research_workbench as w  # noqa: E402
from src.research import experiment_registry as registry  # noqa: E402

SPEC = w.STUDY / "STRATEGY_SPECIFICATIONS.md"
needs_spec = pytest.mark.skipif(not SPEC.exists(), reason="Frozen study files are not on this machine")


def fake_info(data_sha="a" * 64):
    return {"snapshot": "x.pkl", "sha256": data_sha, "status": "ADMITTED_WITH_EXCLUSIONS", "reuse": "test",
            "evaluation_sessions": ["2025-04-14", "2026-01-02"], "warmup_sessions": ["2025-03-17"]}


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(registry, "PATH", tmp_path / "registry.jsonl")
    monkeypatch.setattr(study, "study_folder", lambda market: tmp_path / "study" / market)
    return tmp_path


@needs_spec
def test_plan_digest_is_stable_and_bound_to_the_data():
    first, again = study.build_plan("MES", fake_info()), study.build_plan("MES", fake_info())
    assert [p["plan_sha256"] for p in first["presets"]] == [p["plan_sha256"] for p in again["presets"]]
    changed = study.build_plan("MES", fake_info("b" * 64))
    assert not {p["plan_sha256"] for p in first["presets"]} & {p["plan_sha256"] for p in changed["presets"]}


@needs_spec
def test_presets_register_before_any_result_and_a_repeat_is_refused(isolated, monkeypatch):
    plan = study.build_plan("MES", fake_info())
    monkeypatch.setattr(study, "ROOT", isolated)
    folder = study.register(plan)
    events = registry.read_registry()
    assert len(events) == 12 and all(e["outcome"] is None for e in events)
    assert (folder / "registration.json").exists()
    with pytest.raises(SystemExit, match="already registered"):
        study.register(plan)
    assert len(registry.read_registry()) == 12


@needs_spec
def test_existing_study_folder_is_never_overwritten(isolated):
    study.study_folder("MES").mkdir(parents=True)
    with pytest.raises(SystemExit, match="already exists"):
        study.register(study.build_plan("MES", fake_info()))
    assert registry.read_registry() == []


def test_m2k_is_refused_because_the_signals_assume_a_quarter_tick(monkeypatch):
    assert "M2K" not in study.MARKETS
    monkeypatch.setattr(sys, "argv", ["run", "--market", "M2K"])
    with pytest.raises(SystemExit) as refused:
        study.main()
    assert refused.value.code == 2


def test_changed_snapshot_fails_the_binding(tmp_path, monkeypatch):
    snapshot, admission = tmp_path / "snapshot", tmp_path / "admission"
    snapshot.write_text("bars")
    admission.write_text("admitted")
    binding = {"status": "ADMITTED_WITH_EXCLUSIONS", "backtest_permitted": True, "snapshot": str(snapshot),
               "sha256": w.sha(snapshot), "admission": str(admission), "admission_sha256": w.sha(admission)}
    path = tmp_path / "bindings.json"
    path.write_text(json.dumps({"MES": binding}))
    monkeypatch.setattr(study, "BINDINGS", path)
    assert study.load_binding("MES")["sha256"] == binding["sha256"]
    snapshot.write_text("different bars")
    with pytest.raises(ValueError, match="hash mismatch"):
        study.load_binding("MES")


def test_verifier_flags_a_signal_that_needs_future_data(monkeypatch):
    monkeypatch.setattr(w, "features", lambda minute, tf: None)
    monkeypatch.setattr(w, "signals", lambda config, minute, frame, info: [])
    trade = {"signal_time": "2025-05-01T10:00:00-04:00", "direction": 1, "initial_stop": 100.0}
    config = {"id": "preset", "family": "TREND_PULLBACK", "tf": 5}

    class Minute:
        bar_start_et = verifier.pd.Series(dtype="datetime64[ns, America/New_York]")

        def __getitem__(self, mask):
            return self

    problems = []
    verifier.causal(config, [trade], Minute(), {}, problems, {})
    assert len(problems) == 1 and "future data" in problems[0]


def test_mnq_parity_with_the_verified_batch(monkeypatch, tmp_path):
    """With the frozen signals, the adapter must reproduce saved MNQ results exactly."""
    saved = ROOT / "reports/futures/arca_v1/verification_329342b6.json"
    if not saved.exists() or not SPEC.exists():
        pytest.skip("Admitted development data is not on this machine")
    pd = verifier.pd
    info = w.binding()
    minute = pd.read_pickle(ROOT / info["snapshot"])
    frame = w.features(minute, 15)
    prior = study.mnq_comparison()["presets"]
    for config in study.presets("MNQ"):
        if config["tf"] != 15:
            continue
        card, _ = study.run_one("MNQ", config, minute, frame, info, tmp_path, w.signals)
        expected = prior[f"{config['family']}-15-{config['exit']}"]
        assert card["trades"] == expected["trades"]
        assert card["net_base_usd"] == pytest.approx(expected["net_base_usd"], abs=.006)
        assert card["net_3_tick_usd"] == pytest.approx(expected["net_3_tick_usd"], abs=.006)


def test_superseding_appends_and_repeats_add_nothing(isolated, monkeypatch):
    import record_study_disposition as recorder
    strategy = recorder.superseded_presets("MES")[0]
    assert strategy.endswith("-15-2R-v1")
    registry.register_experiment(hypothesis="h", strategy_id=strategy, spec_sha256="s", parameters={"plan_sha256": "p"},
                                 instrument="MES", timeframe="15m", partition="dev", status="REGISTERED", timestamp="t", source="x")
    registry.record_experiment_outcome(strategy_id=strategy, plan_sha256="p", outcome={"net_profit": 1}, status="DONE", source="x", recorded_at="t")
    folder = study.study_folder("MES")
    folder.mkdir(parents=True)
    (folder / "DISPOSITION.json").write_text(json.dumps({"recorded_at": "t"}))
    monkeypatch.setattr(recorder, "ROOT", isolated)
    before = len(registry.read_registry())
    assert recorder.supersede("MES") == 1 and recorder.supersede("MES") == 0
    rows = registry.read_registry()
    assert len(rows) == before + 1 and rows[-1]["status"] == "SUPERSEDED_SIGNAL_DEFECT"
