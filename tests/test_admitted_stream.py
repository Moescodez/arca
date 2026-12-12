"""Admission-bound session iterator on synthetic sources (no market data)."""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

import pandas as pd
import pytest

from src.backtest import admitted_stream as A

DAYS = ["2025-05-05", "2025-05-06", "2025-05-08"]          # 2025-05-07 exists in the source but is not admitted


def _write(tmp_path, days=("2025-05-05", "2025-05-06", "2025-05-07", "2025-05-08"), drop_last=False):
    rows = ["timestamp_utc,ticker,window_start,session_end_date,open,high,low,close,transactions,volume,dollar_volume,selected_contract,roll_event"]
    px = 20000.0
    for day in days:
        start = pd.Timestamp(day, tz="America/New_York") - pd.Timedelta(hours=6)       # 18:00 the evening before
        for i in range(23 * 60):
            t = start + pd.Timedelta(minutes=i)
            px += .25 if i % 3 else -.25
            rows.append(f"{t.tz_convert('UTC').isoformat(sep=' ')},MNQM5,0,{day},{px},{px + .5},{px - .5},{px},5,{10 + i % 7},1,MNQM5,False")
    if drop_last:
        rows = rows[:-(23 * 60)]
    src = tmp_path / "MNQ_src.csv.gz"
    with gzip.open(src, "wt") as f:
        f.write("\n".join(rows) + "\n")
    adm = tmp_path / "admission.json"
    adm.write_text("{}")
    snap = tmp_path / "snapshot.pkl.gz"
    snap.write_bytes(b"snapshot")
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()  # noqa: E731
    return {"source": str(src), "source_sha256": sha(src), "admission": str(adm), "admission_sha256": sha(adm),
            "snapshot": str(snap), "sha256": sha(snap), "admitted_sessions": DAYS}


@pytest.fixture
def synthetic(monkeypatch):
    """Isolate the streaming mechanics: accept the synthetic binding (the canonical-seal check is tested separately)."""
    monkeypatch.setattr(A, "validate_binding", lambda info, product: (Path(info["source"]), list(info["admitted_sessions"])))
    monkeypatch.setattr(A, "_safe_path", lambda name: Path(name))


def test_yields_admitted_regular_sessions_in_order_with_snapshot_columns(tmp_path, synthetic):
    info, rec = _write(tmp_path), {}
    frames = list(A.admitted_sessions(info, receipt=rec))
    assert [f["session_end_date"].iloc[0] for f in frames] == DAYS
    assert all(len(f) == 390 for f in frames) and rec["rows"] == 3 * 390 and rec["sessions"] == 3
    f = frames[0]
    assert list(f.columns) == ["open", "high", "low", "close", "volume", "session_end_date", "selected_contract", "roll_event",
                               "bar_start_utc", "bar_start_et", "instrument"]
    et = f["bar_start_et"]
    assert (et.dt.hour * 60 + et.dt.minute).tolist() == list(range(570, 960)) and str(et.dt.tz) == "America/New_York"
    assert f["open"].dtype == "float64" and f["roll_event"].dtype == bool and (f["instrument"] == "MNQ").all()


def test_refuses_changed_source_or_admission_and_short_sources(tmp_path, synthetic):
    info = _write(tmp_path)
    with pytest.raises(A.AdmissionStreamError):
        list(A.admitted_sessions({**info, "source_sha256": "0" * 64}))
    with pytest.raises(A.AdmissionStreamError):
        list(A.admitted_sessions({**info, "admission_sha256": "0" * 64}))
    short = _write(tmp_path, drop_last=True)
    with pytest.raises(A.AdmissionStreamError):
        list(A.admitted_sessions(short))


def test_refuses_protected_windows_before_reading(tmp_path):
    info = {**_write(tmp_path), "product": "MNQ", "backtest_permitted": True, "status": "ADMITTED_WITH_EXCLUSIONS",
            "admitted_sessions": ["2024-01-03"]}                                    # reserved MNQ-C1 evaluation window
    with pytest.raises(Exception, match="(?i)protect|reserv|permit"):
        list(A.admitted_sessions(info))


def test_refuses_a_binding_that_is_not_the_sealed_canonical_admission(tmp_path, monkeypatch):
    monkeypatch.setattr(A, "canonical_binding", lambda product: {"trusted": True})
    info = {**_write(tmp_path), "product": "MNQ", "backtest_permitted": True, "status": "ADMITTED_WITH_EXCLUSIONS"}
    with pytest.raises(A.AdmissionStreamError, match="canonical"):
        list(A.admitted_sessions(info))


@pytest.mark.parametrize("changes", [{"status": "REJECTED"}, {"backtest_permitted": False}])
def test_rejected_admission_fails_before_source_read(tmp_path, monkeypatch, changes):
    info = {**_write(tmp_path), "product": "MNQ", "backtest_permitted": True, "status": "ADMITTED_WITH_EXCLUSIONS", **changes}
    monkeypatch.setattr(A, "_sha", lambda _: pytest.fail("No dataset read before authority validation"))
    with pytest.raises(A.AdmissionStreamError, match="not admitted"):
        A.check_binding(info, "MNQ")


def _mutate_source(tmp_path, info, transform):
    path = tmp_path / "MNQ_src.csv.gz"
    with gzip.open(path, "rt") as f:
        rows = f.read().splitlines()
    with gzip.open(path, "wt") as f:
        f.write("\n".join(transform(rows)) + "\n")
    return {**info, "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


@pytest.mark.parametrize("fault", ["extra", "duplicate", "missing", "naive", "nan", "contract", "header"])
def test_bad_sessions_are_rejected_without_repair(tmp_path, synthetic, fault):
    info = _write(tmp_path)
    def change(rows):
        i = next(i for i, r in enumerate(rows) if r.startswith("2025-05-05 13:30:"))
        if fault == "extra": rows.insert(i, rows[i])
        elif fault == "duplicate": rows[i + 1] = rows[i]
        elif fault == "missing": rows.pop(i + 1)
        elif fault == "naive": rows[i] = rows[i].replace("+00:00", "")
        elif fault == "nan":
            cells = rows[i].split(","); cells[4] = "nan"; rows[i] = ",".join(cells)
        elif fault == "contract":
            cells = rows[i].split(","); cells[-2] = "MNQU5"; rows[i] = ",".join(cells)
        else: rows[0] = "x" * 4097
        return rows
    info = _mutate_source(tmp_path, info, change)
    with pytest.raises(ValueError):
        list(A.admitted_sessions(info))


def test_source_replacement_during_iteration_prevents_receipt(tmp_path, synthetic):
    info = _write(tmp_path)
    receipt = {}
    iterator = A.admitted_sessions(info, receipt=receipt)
    next(iterator)
    source = tmp_path / "MNQ_src.csv.gz"
    replacement = tmp_path / "new.gz"
    replacement.write_bytes(source.read_bytes())
    replacement.replace(source)
    with pytest.raises(A.AdmissionStreamError, match="changed during"):
        list(iterator)
    assert not receipt


def test_source_symlink_refused(tmp_path, synthetic):
    info = _write(tmp_path)
    link = tmp_path / "link.gz"
    link.symlink_to(info["source"])
    with pytest.raises(A.AdmissionStreamError, match="regular file"):
        list(A.admitted_sessions({**info, "source": str(link)}))


def test_canonical_receipt_seals_are_enforced_without_price_reads(tmp_path, monkeypatch):
    from src.backtest import research_workbench as w
    study = tmp_path / 'study'; native = study / 'repair_v2'; native.mkdir(parents=True)
    binding = study / 'DEVELOPMENT_BINDING.json'
    binding.write_text(json.dumps({'MNQ': {'metadata_only': True}}))
    receipt = native / 'VERIFICATION_RECEIPT.json'
    receipt.write_text(json.dumps({'frozen_bindings': {'DEVELOPMENT_BINDING.json': hashlib.sha256(binding.read_bytes()).hexdigest()}}))
    monkeypatch.setattr(A, 'ROOT', tmp_path.resolve())
    monkeypatch.setattr(w, 'STUDY', study)
    monkeypatch.setattr(w, 'NATIVE', native)
    assert A.canonical_binding() == {'metadata_only': True}
    binding.write_text(json.dumps({'MNQ': {'metadata_only': False}}))
    with pytest.raises(A.AdmissionStreamError, match='binding changed'):
        A.canonical_binding()


def test_verifier_counts_zero_trade_scenarios_as_equal():
    """A sealed scenario with no trades must compare equal to its expected zero counts (sweep defect, 2026-11-13)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("verify_admitted_stream", Path(__file__).resolve().parents[1] / "scripts/research/verify_admitted_stream.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    expect = {"trade": [], "decision": [{"a": 1}], "equity": []}
    d = module.Digest(expect)
    d("decision", {"a": 1})
    assert d.count == {k: len(v) for k, v in expect.items()} and not d.mismatch
    d("trade", {"unexpected": True})
    assert d.mismatch == [["trade", 0]]
