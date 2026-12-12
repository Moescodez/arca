"""PRE-EARN-DRIFT v1 admission pass (red-team B2, main-session decision D-B2). Synthetic data in temporary folders
only: nothing here opens data/research/pre_earn_drift_v1/, writes the real reports folder or touches the experiment
registry (every registry call goes to an in-memory list)."""
from __future__ import annotations

import copy
import json
import re
from collections import Counter
from datetime import datetime, timedelta

import pytest

from tests.test_pre_earn_drift import (E, GATES, ROOT, RUN, SHORT, _load, committed_code, fake_registry, point_runner,
                                       write_layout)

A = _load("pre_earn_drift_admission")
F = _load("pre_earn_drift_code_freeze")
CHECKS = {"raw_folders", "grouped_daily", "reference_snapshots", "splits_dividends_report_only", "edgar_submissions",
          "acceptance_hours_F2", "loader_build_dataset"}
STAMP = "%Y-%m-%dT%H:%M:%S.000Z"


@pytest.fixture(scope="module")
def clean_raw():
    return RUN.synthetic_raw(n_firms=40, drift_bps=0.0, seed=31, first=SHORT[0], last=SHORT[1])


@pytest.fixture()
def staged(tmp_path, monkeypatch):
    """stage(raw) writes the acquisition layout and its registry rows under tmp_path and points the admission pass at
    it (reports go to tmp_path/reports/admission_v1)."""
    store = fake_registry(monkeypatch, tmp_path)

    def stage(raw: dict) -> dict:
        lay = write_layout(tmp_path, raw, first=SHORT[0], last=SHORT[1])
        for name, value in (("ROOT", tmp_path), ("SPEC", lay["spec"]), ("SHA", lay["sha"]), ("DATA", lay["data"]),
                            ("RAW", lay["raw"]), ("MANIFEST", lay["manifest"]),
                            ("OUT", tmp_path / "reports" / "admission_v1")):
            monkeypatch.setattr(A, name, value)
        monkeypatch.setattr(A, "MIN_TICKERS", 1)
        store.extend(lay["rows"])
        return lay

    return stage, store, tmp_path


def _no_data_reads(monkeypatch):
    monkeypatch.setattr(A, "_read_gz", lambda path: pytest.fail("a data file was opened"))
    monkeypatch.setattr(E, "load_raw_dir", lambda *a, **k: pytest.fail("the loader ran"))


def _shift_acceptance(raw: dict, hours: int) -> None:
    """Every acceptanceDateTime moved by `hours` (Eastern time labelled 'Z' reads 4-5 hours early)."""
    for payload in raw["submissions"].values():
        for block in [payload["recent"]] + list(payload["older"]):
            block["acceptanceDateTime"] = [
                (datetime.strptime(t, STAMP) + timedelta(hours=hours)).strftime(STAMP) if t else t
                for t in block["acceptanceDateTime"]]


def test_a_clean_synthetic_snapshot_passes_and_is_recorded_once(staged, clean_raw, capsys):
    stage, store, _ = staged
    lay = stage(clean_raw)
    n = len(store)
    assert A.record(store) == 0 and len(store) == n + 1
    event = store[-1]
    assert event["name"] == GATES.ADMISSION_PASSED and event["event_type"] == "research_decision"
    assert event["spec_sha256"] == lay["digest"] and event["status"] == "ADMISSION_PASSED"
    p = event["payload"]
    assert list(p) == ["spec_sha256", "manifest_sha256", "admission_code_sha256", "engine_sha256", "calendar_sha256",
                       "report_sha256", "acceptance_shares", "python_version", "numpy_version", "platform"]
    code = E.code_sha256(ROOT)
    assert p["manifest_sha256"] == lay["manifest_sha"] and p["engine_sha256"] == code[GATES.ENGINE_FILE]
    assert p["admission_code_sha256"] == code[GATES.ADMISSION_FILE] and p["calendar_sha256"] == code[GATES.CALENDAR_FILE]
    assert event["event_id"] == GATES.canonical_sha({"event": "research_decision", "name": GATES.ADMISSION_PASSED,
                                                     "spec": lay["digest"], "manifest": lay["manifest_sha"],
                                                     "engine": p["engine_sha256"],
                                                     "admission": p["admission_code_sha256"],
                                                     "calendar": p["calendar_sha256"]})      # every pin (I39)
    assert GATES.matching_admission(store, lay["digest"], lay["manifest_sha"], code) is event
    path = A.OUT / A.REPORT_NAME
    text = path.read_text()
    assert GATES.sha_file(path) == p["report_sha256"]
    report = json.loads(text)
    assert report["passed"] is True and report["failed_checks"] == [] and set(report["checks"]) == CHECKS
    f2 = report["checks"]["acceptance_hours_F2"]
    assert f2["pass"] and f2["shares"] == p["acceptance_shares"] and f2["filings"] > 100
    assert f2["shares"]["morning_plus_evening"] >= 0.6 and f2["shares"]["shifted_01_06_and_11_14"] <= 0.25
    assert sum(f2["by_et_hour"].values()) == f2["filings"] and len(f2["by_et_hour"]) == 24
    assert f2["filings_without_acceptance_datetime"] == 0 and f2["filings_without_acceptance_or_filing_date_dropped"] == 0
    loader = report["checks"]["loader_build_dataset"]
    assert loader["pass"] and loader["error_class"] is None and loader["sessions"] == len(clean_raw["grouped"])
    assert report["checks"]["grouped_daily"]["missing_sessions"] == 0
    assert report["checks"]["grouped_daily"]["rows_stamped_off_session"] == 0
    assert report["checks"]["edgar_submissions"]["reference_ciks_without_file"] == 0
    assert not re.search(r"\b(?:S\d{3}B?|ETF1)\b", text)                                  # no ticker in the report
    out = capsys.readouterr().out
    assert "S0" not in out and "ADMISSION-PASSED recorded" in out
    assert A.record(store) == 0 and len(store) == n + 1                                   # the same admission again
    assert "already recorded" in capsys.readouterr().out
    again = A.admit(A.gate(store))
    assert A.write_report(again)[1] == p["report_sha256"]                                 # no timestamp: same file


def test_a_calendar_change_after_a_recorded_admission_appends_one_the_freeze_accepts(staged, clean_raw, monkeypatch,
                                                                                     capsys):
    stage, store, root = staged
    lay = stage(clean_raw)
    assert A.record(store) == 0
    old = store[-1]
    # only the calendar file changes (say a holiday fix found in the freeze dry run); the engine and admission do not
    code_root = committed_code(root / "code", {GATES.CALENDAR_FILE: b"# a holiday fix\n"})
    monkeypatch.setattr(A, "CODE_ROOT", code_root)
    n = len(store)
    capsys.readouterr()
    assert A.record(store) == 0 and len(store) == n + 1
    assert "already recorded" not in capsys.readouterr().out
    new = store[-1]
    assert new["name"] == GATES.ADMISSION_PASSED and new["event_id"] != old["event_id"]
    assert new["payload"]["calendar_sha256"] == GATES.sha_file(code_root / GATES.CALENDAR_FILE)
    assert new["payload"]["calendar_sha256"] != old["payload"]["calendar_sha256"]
    for key in ("spec_sha256", "manifest_sha256", "engine_sha256", "admission_code_sha256"):
        assert new["payload"][key] == old["payload"][key], key
    code = E.code_sha256(code_root)
    assert GATES.matching_admission(store, lay["digest"], lay["manifest_sha"], code) is new
    assert GATES.matching_admission(store, lay["digest"], lay["manifest_sha"], E.code_sha256(ROOT)) is old
    for name, value in (("SPEC", lay["spec"]), ("SHA", lay["sha"]), ("OUT", root / "reports" / "run_v1"),
                        ("ROOT", code_root)):
        monkeypatch.setattr(F, name, value)
    assert F.record(store) == 0
    freeze = store[-1]
    assert freeze["name"] == GATES.CODE_FREEZE and freeze["payload"]["admission_event_id"] == new["event_id"]
    assert freeze["payload"]["code_sha256"] == code


@pytest.mark.parametrize("case, failed", [
    ("adjusted", {"grouped_daily", "loader_build_dataset"}),
    ("requested_session", {"grouped_daily", "loader_build_dataset"}),
    ("missing_key", {"grouped_daily"}),
    ("wrong_type", {"grouped_daily"}),                  # the loader would take the text volume: only admission sees it
    ("shifted_acceptance_minus_5h", {"acceptance_hours_F2"}),
    ("next_session_bars", {"grouped_daily"}),           # the loader only counts off-session stamps: admission fails them
    ("one_row_stamped_a_day_late", {"grouped_daily"}),
])
def test_the_admission_fails_closed_and_records_nothing(staged, clean_raw, case, failed):
    stage, store, _ = staged
    raw = copy.deepcopy(clean_raw)
    days = sorted(raw["grouped"])
    payload = raw["grouped"][days[3]]
    if case == "next_session_bars":                     # a file served with the next session's bars, labelled as ours
        for r in payload["results"]:
            r["t"] = E.et_ms(days[4], 0, 0)
    elif case == "one_row_stamped_a_day_late":
        payload["results"][0]["t"] += A.DAY_MS
    if case == "adjusted":
        payload["adjusted"] = True
    elif case == "requested_session":
        payload["requested_session"] = days[4].isoformat()
    elif case == "missing_key":
        del payload["results"][0]["c"]
    elif case == "wrong_type":
        payload["results"][0]["v"] = str(payload["results"][0]["v"])
    elif case == "shifted_acceptance_minus_5h":
        _shift_acceptance(raw, -5)
    stage(raw)
    n = len(store)
    with pytest.raises(SystemExit, match="not recorded: the admission failed"):
        A.record(store)
    assert len(store) == n
    report = json.loads((A.OUT / A.REPORT_NAME).read_text())
    assert report["passed"] is False and set(report["failed_checks"]) == failed
    checks = report["checks"]
    if case == "adjusted":
        assert checks["grouped_daily"]["not_unadjusted"] == 1
        assert checks["loader_build_dataset"]["error_class"] == "DataError"
        assert "unadjusted" in checks["loader_build_dataset"]["error_message"]
    elif case == "requested_session":
        assert checks["grouped_daily"]["requested_session_mismatch"] == 1
    elif case == "missing_key":
        assert checks["grouped_daily"]["rows_missing_key"]["c"] == 1
    elif case == "wrong_type":
        assert checks["grouped_daily"]["rows_wrong_type"]["v"] == 1
    elif case == "next_session_bars":
        assert checks["grouped_daily"]["rows_stamped_off_session"] == len(payload["results"])
        assert checks["grouped_daily"]["sessions_with_rows_stamped_off_session"] == 1
    elif case == "one_row_stamped_a_day_late":
        assert checks["grouped_daily"]["rows_stamped_off_session"] == 1
        assert checks["grouped_daily"]["sessions_with_rows_stamped_off_session"] == 1
        assert checks["loader_build_dataset"]["diagnostics"]["bars_stamped_off_session"] == 1    # the same rule
    else:
        shares = checks["acceptance_hours_F2"]["shares"]
        assert shares["shifted_01_06_and_11_14"] > 0.25 and shares["morning_plus_evening"] < 0.6


@pytest.mark.parametrize("case, message", [
    ("tampered", "differ from their manifest hash"), ("manifest_differs", "differs from the acquisition receipt"),
    ("unlisted", "1 unlisted"), ("missing", "1 missing"), ("two_receipts", "2 different receipt manifests"),
    ("no_receipt", "no dataset_acquisition_receipt"), ("no_approval", "OWNER-APPROVAL"),
    ("no_acquisition", "DATA-MASSIVE-EDGAR-PRE-EARN-DRIFT-v1 is not registered"),
    ("no_trial", "T1-ALL is not registered")])
def test_the_admission_refuses_before_opening_any_data_file(staged, clean_raw, monkeypatch, case, message):
    stage, store, _ = staged
    lay = stage(clean_raw)
    first_bars = sorted((lay["raw"] / "grouped_daily").glob("*.json.gz"))[0]
    if case == "tampered":
        RUN._write_gz(first_bars, {"results": []})
    elif case == "manifest_differs":
        lay["manifest"].write_text(lay["manifest"].read_text() + " ")
    elif case == "unlisted":
        RUN._write_gz(lay["raw"] / "grouped_daily" / "2025-07-01.json.gz", {"results": []})
    elif case == "missing":
        first_bars.unlink()
    elif case == "two_receipts":
        other = copy.deepcopy(store[3])
        other["event_id"], other["payload"]["manifest_sha256"] = "receipt-2", "0" * 64
        store.append(other)
    else:
        drop = {"no_receipt": "dataset_acquisition_receipt", "no_approval": "research_decision",
                "no_acquisition": "dataset_acquisition_registration", "no_trial": "experiment_registration"}[case]
        store[:] = [r for r in store if r["event_type"] != drop]
    n = len(store)
    _no_data_reads(monkeypatch)
    with pytest.raises(SystemExit, match=message):
        A.record(store)
    assert len(store) == n and not A.OUT.exists()


@pytest.mark.parametrize("name", [GATES.CODE_FREEZE, GATES.RUN_STARTED])
def test_the_admission_refuses_once_the_code_is_frozen_or_the_run_started(staged, clean_raw, monkeypatch, name):
    stage, store, _ = staged
    stage(clean_raw)
    store.append({"event_id": "later", "event_type": "research_decision", "name": name})
    _no_data_reads(monkeypatch)
    with pytest.raises(SystemExit, match="precedes the code freeze and the run"):
        A.record(store)
    with pytest.raises(SystemExit, match="precedes the code freeze and the run"):
        A.gate(store)
    assert not A.OUT.exists()


def test_the_admission_source_never_reaches_the_engine_or_an_outcome():
    text = (ROOT / GATES.ADMISSION_FILE).read_text()
    for word in ("Engine", "universe", "candidate_events", "measure", "evaluate", "run_study", "primary_study",
                 "sensitivities", "hold_returns", "select_controls", "draw_twins", "sizing", "ledger_rows",
                 "risk_unit", "ret_n", "experiment_outcome"):
        assert not re.search(rf"\b{word}\b", text), word
    used = set(re.findall(r"\bdrift\.(\w+)", text))
    assert used == {"ALLOWED_EXCHANGES", "DataError", "MIN_TICKERS", "et_ms", "item202_filings", "load_raw_dir"}


def test_the_acceptance_profile_applies_each_F2_criterion():
    def profile(**at):           # "h0730" = 07:30 ET -> count
        return A.acceptance_profile(Counter({int(k[1:3]) * 60 + int(k[3:5]): v for k, v in at.items()}), 0)

    ok = A.acceptance_profile(Counter({7 * 60 + 30: 40, 16 * 60 + 5: 40, 12 * 60: 20}), 3, 2)
    assert ok["pass"] and ok["filings"] == 100 and ok["filings_without_acceptance_datetime"] == 3
    assert ok["filings_without_acceptance_or_filing_date_dropped"] == 2
    assert ok["shares"] == {"morning_06_10": 0.4, "evening_16_18": 0.4, "morning_plus_evening": 0.8,
                            "shifted_01_06_and_11_14": 0.2}
    assert ok["by_et_hour"]["07"] == 40 and ok["by_et_hour"]["12"] == 20 and sum(ok["by_et_hour"].values()) == 100
    edges = profile(h0600=1, h1000=1, h1600=1, h1800=1)                  # windows are [start, end)
    assert edges["shares"]["morning_06_10"] == 0.25 and edges["shares"]["evening_16_18"] == 0.25
    late = profile(h0100=1, h0559=1, h1100=1, h1359=1, h1400=1, h0059=1)
    assert late["shares"]["shifted_01_06_and_11_14"] == round(4 / 6, 4)
    assert not profile(h0700=70, h1605=5, h2000=25)["pass"]                       # evening < 0.10
    assert not profile(h0700=5, h1605=70, h2000=25)["pass"]                       # morning < 0.10
    assert not profile(h0700=29, h1605=30, h2000=41)["pass"]                      # morning + evening 0.59 < 0.60
    assert not profile(h0700=37, h1605=37, h1200=26)["pass"]                      # shifted 0.26 > 0.25
    assert profile(h0700=35, h1605=30, h2000=10, h1200=25)["pass"]                # shifted exactly 0.25 passes
    empty = A.acceptance_profile(Counter(), 5)
    assert empty["pass"] is False and empty["shares"]["morning_06_10"] is None


def test_admission_then_code_freeze_then_the_single_run(staged, clean_raw, monkeypatch, capsys):
    stage, store, root = staged
    lay = stage(clean_raw)
    point_runner(monkeypatch, root, lay)
    monkeypatch.setattr(RUN, "MIN_TICKERS", 1)
    for name, value in (("SPEC", lay["spec"]), ("SHA", lay["sha"]), ("OUT", RUN.OUT),
                        ("ROOT", committed_code(root / "code"))):        # the freeze's git check passes there
        monkeypatch.setattr(F, name, value)
    with pytest.raises(SystemExit, match="ADMISSION-PASSED"):
        F.record(store)                                                     # no admission yet: no freeze
    with pytest.raises(SystemExit, match="no PRE-EARN-DRIFT-v1-CODE-FREEZE"):
        RUN.run(store)
    assert A.record(store) == 0 and F.record(store) == 0 and RUN.run(store) == 0
    admission, freeze, started = store[-3:]
    assert [admission["name"], freeze["name"], started["name"]] == [GATES.ADMISSION_PASSED, GATES.CODE_FREEZE,
                                                                     GATES.RUN_STARTED]
    assert freeze["payload"]["admission_event_id"] == admission["event_id"] == started["payload"]["admission_event_id"]
    assert started["payload"]["code_freeze_event_id"] == freeze["event_id"]
    assert started["payload"]["manifest_sha256"] == admission["payload"]["manifest_sha256"] == lay["manifest_sha"]
    result = json.loads((RUN.OUT / "RESULT.json").read_text())
    assert result["admission_event_id"] == admission["event_id"] and result["counts"]["in_sample"] > 0
    assert (RUN.OUT / "SENSITIVITIES.json").exists()
    with pytest.raises(SystemExit, match="precedes the code freeze and the run"):
        A.record(store)                                                     # no re-admission after the freeze
    with pytest.raises(SystemExit, match="cannot be frozen after the run"):
        F.record(store)
    assert len([r for r in store if r.get("name") == GATES.RUN_STARTED]) == 1
