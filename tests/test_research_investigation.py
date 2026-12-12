"""The investigation view must refuse altered evidence."""
import hashlib
import json

import pytest
from fastapi import HTTPException

from src.app import research_investigation as view


def write(folder, summary):
    folder.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(summary).encode()
    (folder / "summary.json").write_bytes(raw)
    (folder / "summary.sha256").write_text(hashlib.sha256(raw).hexdigest() + "\n")


def test_summary_is_served_when_its_checksum_matches(tmp_path, monkeypatch):
    monkeypatch.setattr(view, "FOLDER", tmp_path)
    write(tmp_path, {"examples": [], "status": {"native_runs_this_cycle": 0}})
    assert view.investigation()["status"]["native_runs_this_cycle"] == 0


def test_altered_summary_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(view, "FOLDER", tmp_path)
    write(tmp_path, {"examples": []})
    (tmp_path / "summary.json").write_text(json.dumps({"examples": [], "edited": True}))
    with pytest.raises(HTTPException) as refused:
        view.investigation()
    assert refused.value.status_code == 409


def test_missing_investigation_reports_not_found(tmp_path, monkeypatch):
    monkeypatch.setattr(view, "FOLDER", tmp_path)
    with pytest.raises(HTTPException) as refused:
        view.investigation()
    assert refused.value.status_code == 404


def test_only_listed_charts_are_served_and_altered_charts_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(view, "FOLDER", tmp_path)
    (tmp_path / "charts").mkdir()
    (tmp_path / "charts" / "a.png").write_bytes(b"image")
    write(tmp_path, {"examples": [{"chart": "a.png", "chart_sha256": hashlib.sha256(b"image").hexdigest()}]})
    assert str(view.chart("a.png").path).endswith("a.png")
    with pytest.raises(HTTPException) as unknown:
        view.chart("../summary.json")
    assert unknown.value.status_code == 404
    (tmp_path / "charts" / "a.png").write_bytes(b"edited")
    with pytest.raises(HTTPException) as altered:
        view.chart("a.png")
    assert altered.value.status_code == 409


def test_callback_free_pine_cannot_use_order_fill_recalculation():
    from pathlib import Path
    source = (Path(__file__).parents[1] / "tradingview/pine/tf_htf_repair6_callback_free.pine").read_text()
    assert "calc_on_order_fills=false" in source and "calc_on_order_fills=true" not in source
    assert "calc_on_every_tick=false" in source and "varip" not in source and "fillCallback" not in source
    assert 'strategy.exit("Protect", "Entry", stop=selectedStop, limit=plannedTarget)' in source
