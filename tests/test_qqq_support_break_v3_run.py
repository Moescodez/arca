"""QQQ-SUPPORT-BREAK-v3 run and register scripts: synthetic data only, nothing written to the registry or reports."""
import importlib.util
import json
import random
from pathlib import Path

import pytest

from src.research import qqq_indicators_mtf as I
from src.research import qqq_mtf_data as D
from src.research import qqq_support_break as V2
from src.research import qqq_support_break_v3 as V3

ROOT = Path(__file__).resolve().parents[1]
DRAFT = ROOT / "docs/research/qqq_support_break/SPEC_v3_DRAFT.json"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / f"scripts/research/{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


RUN, REGISTER = _load("qqq_support_break_v3_run"), _load("qqq_support_break_v3_register")


def _walk(seed, n_sess=8, per=78):
    rng, px, rows = random.Random(seed), 100.0, []
    for i in range(n_sess * per):
        o = px
        c = max(1.0, o + rng.gauss(0, 0.4))
        h, l = max(o, c) + abs(rng.gauss(0, 0.2)), min(o, c) - abs(rng.gauss(0, 0.2))
        rows.append({"session": f"S{i // per}", "date": f"2026-03-{2 + i // per:02d}", "minute": 570 + 5 * (i % per),
                     "end_utc": (i + 1) * 300_000, "open": o, "high": h, "low": l, "close": c, "volume": 100 + (i * 37) % 101})
        px = c
    return rows


def _daily(bars):
    out = {}
    for b in bars:
        d = out.setdefault(b["date"], {"date": b["date"], "open": b["open"], "high": b["high"], "low": b["low"], "close": b["close"]})
        d["high"], d["low"], d["close"] = max(d["high"], b["high"]), min(d["low"], b["low"]), b["close"]
    return list(out.values())


@pytest.fixture
def restore_vix_state(monkeypatch):
    """study() replaces S.vix_state with the saved flags, as the run script does; restore it after each test."""
    monkeypatch.setattr(V2, "vix_state", V2.vix_state)
    monkeypatch.setattr(V3, "vix_state", V3.vix_state)


def _run(S, seed):
    b = _walk(seed)
    fam_bars = {"INTRA": b, "SWING": [{**x, "session": "ALL", "minute": -1} for x in b]}
    flags = {x["date"]: {"VIX_HIGH": i % 2 == 0, "VIX_UP": i % 3 == 0} for i, x in enumerate(_daily(b))}
    return RUN.study(S, D, I, fam_bars, _daily(b), [], flags, json.loads(DRAFT.read_text())["model_features"])


@pytest.mark.parametrize("seed", [1, 2])
def test_study_runs_end_to_end_on_synthetic_bars(seed, restore_vix_state):
    events, census, res = _run(V3, seed)
    assert events and sum(c["touches"] for c in census.values()) == len(events)
    assert all(e.get("touch_to_break_bars", 1) >= 1 for e in events)                    # audit item 1 holds in the run
    intra = res["families"]["INTRA"]
    assert intra["touches"] == intra["breaks"] + intra["rejects"] + intra["no_resolution"]
    assert intra["entries"]["E1_all"]["n"] > 0 and "twin_mean_R" in intra["entries"]["E1_all"]
    assert res["holm_family"] == sum(1 for f in res["families"].values() for v in f["feature_splits"].values() if v["p"] is not None)
    assert {e["features"]["VIX_HIGH"] for e in events} <= {True, False}                  # flags reached the features


def test_compare_counts_the_audited_differences(restore_vix_state):
    e2, _, r2 = _run(V2, 1)
    e3, _, r3 = _run(V3, 1)
    cmp = json.loads(json.dumps(RUN.compare(e2, e3, r2, r3), default=float))
    f = cmp["families"]["INTRA"]
    assert f["v2_break_on_touch_bar"] == sum(1 for e in e2 if e["family"] == "INTRA" and e.get("touch_to_break_bars") == 0) > 0
    assert f["v2_touches"] - f["only_v2"] == f["v3_touches"] - f["only_v3"]                # shared touches counted once
    assert sum(f["same_touch_relabelled"].values()) > 0
    k = next(iter(cmp["feature_splits"]))
    assert set(cmp["feature_splits"][k]) == {"v2_with_rate", "v2_without_rate", "v2_holm", "v3_with_rate", "v3_without_rate", "v3_holm"}


def test_compare_on_hand_made_events():
    ev = lambda t, brk, **k: {"family": "INTRA", "level": "X", "L": 100.0, "touch_index": t, "break": brk, **k}
    v2 = [ev(1, "BREAK", touch_to_break_bars=0), ev(5, "REJECT", rearm_index=5), ev(9, "NONE")]
    v3 = [ev(1, "REJECT", rearm_index=2), ev(5, "BREAK", touch_to_break_bars=1), ev(12, "NONE")]
    res = {"families": {"INTRA": {"feature_splits": {}, "break_rate_of_resolved": 0.5}}}
    f = RUN.compare(v2, v3, res, res)["families"]["INTRA"]
    assert f["same_touch_relabelled"] == {"BREAK->REJECT": 1, "REJECT->BREAK": 1}
    assert (f["only_v2"], f["only_v3"], f["v2_break_on_touch_bar"], f["v2_reject_on_touch_bar"]) == (1, 1, 1, 1)


def test_run_refuses_without_approval_or_frozen_spec(monkeypatch, tmp_path):
    with pytest.raises(SystemExit, match="needs --approved"):
        RUN.main([])
    monkeypatch.setattr(RUN, "SPEC", tmp_path / "SPEC_v3.json")
    with pytest.raises(SystemExit, match="not frozen"):
        RUN.main(["--approved"])


def test_run_refuses_changed_code(monkeypatch, tmp_path):
    spec = json.loads(DRAFT.read_text())
    spec["code_sha256"] = {"src/research/qqq_support_break_v3.py": "0" * 64}
    p = tmp_path / "SPEC_v3.json"
    p.write_text(json.dumps(spec))
    (tmp_path / "SPEC_v3.sha256").write_text(RUN.sha(p) + "  SPEC_v3.json\n")
    monkeypatch.setattr(RUN, "SPEC", p)
    with pytest.raises(SystemExit, match="code changed"):
        RUN.preflight()


def test_register_rows_match_the_spec_and_refuse_duplicates():
    spec = json.loads(DRAFT.read_text())
    rows = REGISTER.rows_for(spec, "a" * 64, set())
    assert [r["strategy_id"] for r in rows] == spec["registry_ids"] and len(rows) == 9
    assert all(r["spec_sha256"] == "a" * 64 and r["status"] == "REGISTERED_AFTER_PRIOR_VERSION_RESULTS" for r in rows)
    assert all(r["parameters"]["corrects"] == "QQQ-SUPPORT-BREAK-v2-TV-AUDIT-1" for r in rows)
    assert rows[0]["hypothesis"].endswith("Registration INTRA-BREAK.")
    with pytest.raises(SystemExit, match="already registered"):
        REGISTER.rows_for(spec, "a" * 64, {spec["registry_ids"][3]})


def test_register_refuses_before_freeze(monkeypatch, tmp_path):
    monkeypatch.setattr(REGISTER, "SPEC", tmp_path / "SPEC_v3.json")
    with pytest.raises(SystemExit, match="not frozen"):
        REGISTER.main([])
