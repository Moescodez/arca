"""Pipeline config — per-ticker override with global defaults."""

from __future__ import annotations

import json

from src.research.pipeline_config import load_pipeline_config, pipeline_config_path


def test_load_pipeline_config_global_defaults():
    cfg = load_pipeline_config("AMD")
    assert cfg["ticker"] == "AMD"
    assert cfg["lookback_days"] == 250
    assert "macro_symbols" in cfg


def test_load_pipeline_config_ticker_override(tmp_path, monkeypatch):
    amd_dir = tmp_path / "AMD"
    amd_dir.mkdir()
    override = {"lookback_days": 180, "custom_flag": True}
    (amd_dir / "pipeline_config.json").write_text(json.dumps(override), encoding="utf-8")

    monkeypatch.setattr("src.research.pipeline_config.COMPANIES_ROOT", tmp_path)
    cfg = load_pipeline_config("AMD")
    assert cfg["lookback_days"] == 180
    assert cfg["custom_flag"] is True
    assert cfg["sr_lookback_days"] == 50  # from defaults


def test_pipeline_config_path():
    path = pipeline_config_path("qqq")
    assert path.name == "pipeline_config.json"
    assert path.parent.name == "QQQ"
