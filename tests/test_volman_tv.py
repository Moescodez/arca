"""VOLMAN Python twin: protection of sealed windows, causality, exits, costs, HAC, and generated-script freshness."""
import copy
import math
import subprocess
import sys
from pathlib import Path

import numpy as np

from src.research import volman_tv as V

ROOT = Path(__file__).resolve().parents[1]
BARS = V.synthetic()


def _nan_where(bars, pred):
    out = copy.deepcopy(bars)
    for b in out:
        if pred(b.d8):
            b.ao = b.ac = b.rc = b.vol = math.nan
    return out


def _fp(bars, mode):
    res = V.run(bars, mode)
    return V.fingerprint(res, V.analyse(res))


def test_sealed_gap_never_read_in_w1_and_e2():
    poisoned = _nan_where(BARS, lambda d: V.GAP_START <= d <= V.GAP_END)
    for mode in ("W1", "E2"):
        assert _fp(poisoned, mode) == _fp(BARS, mode)
    e1 = _fp(poisoned, "E1")
    assert math.isnan(e1["F1"]) or e1 != _fp(BARS, "E1")      # E1 does read the gap (estimator only)


def test_e1_reads_only_closes_in_the_sealed_span():
    poisoned = copy.deepcopy(BARS)
    for b in poisoned:
        if V.GAP_START <= b.d8 <= V.GAP_END:
            b.ao = b.vol = math.nan
    assert _fp(poisoned, "E1") == _fp(BARS, "E1")
    res = V.run(BARS, "E1")
    assert not any(V.GAP_START <= d <= V.GAP_END for d in res["arms"][0].series["d8"])


def test_nothing_after_2025_is_read_and_w2_not_read_in_w1():
    after = _nan_where(BARS, lambda d: d > V.W2_END)
    for mode in V.MODES:
        assert _fp(after, mode) == _fp(BARS, mode)
    w2 = _nan_where(BARS, lambda d: d >= V.W2_START)
    assert _fp(w2, "W1") == _fp(BARS, "W1")


def test_flat_across_window_ends_and_no_trading_in_gap():
    res = V.run(BARS, "E1")
    for a in res["arms"][:4]:
        d8 = a.series["d8"]
        assert max(d for d in d8 if d <= V.W1_END) <= V.W1_LAST
        assert not any(V.GAP_START <= d <= V.GAP_END for d in d8)
        # exposure is zero on the last recorded day of each window (the exit at the open)
        last_w1 = max(i for i, d in enumerate(d8) if d <= V.W1_END)
        assert a.series["exp"][last_w1] == 0.0
        last_w2 = max(i for i, d in enumerate(d8) if d >= V.W2_START)
        assert a.series["exp"][last_w2] == 0.0


def test_e2_restarts_short_estimator_in_w2():
    res = V.run(BARS, "E2")
    d8 = [d for d in res["arms"][0].series["d8"] if d >= V.W2_START]
    w2_days = [b.d8 for b in BARS if V.W2_START <= b.d8 <= V.W2_END]
    # needs 20 W2 returns (21 bars) before the first decision, so the first evaluated day is bar 22 of W2
    assert d8[0] == w2_days[21]


def test_decisions_are_causal():
    base = V.run(BARS, "W1")["arms"][0].series
    k = 300
    changed = copy.deepcopy(BARS)
    for b in changed[k:]:
        b.ac *= 1.5
        b.ao *= 1.5
        b.rc *= 1.5
    alt = V.run(changed, "W1")["arms"][0].series
    cut = changed[k].d8
    # the weight held on day `cut` was decided at the previous close, so it cannot depend on bar `cut`; exposure on a day is
    # measured at that day's close, so it is compared only before `cut`
    for key, keep in (("w", lambda d: d <= cut), ("exp", lambda d: d < cut)):
        a = [v for d, v in zip(base["d8"], base[key]) if keep(d)]
        b = [v for d, v in zip(alt["d8"], alt[key]) if keep(d)]
        assert a == b


def test_trade_cost_arithmetic():
    a = V.Arm(True, 100_000.0, "MES", "BASE")
    assert abs(a.side("MES", 2.0) - (0.94 + 2 * 0.25 * 5)) < 1e-12
    assert abs(a.side("ES", 2.0) - (2.87 + 2 * 0.25 * 50)) < 1e-12
    s = V.Arm(True, 100_000.0, "MES", "STRESS")
    assert abs(s.side("MES", 5.0) - (0.94 * 2 + 5 * 0.25 * 5)) < 1e-12
    assert V.fround(2.5) == 3 and V.fround(1.49) == 1


def test_routing():
    a = V.Arm(True, 1_000_000.0, "COMBO", "BASE")
    e, m = a.route_contracts(1.0, 7600.0)
    assert e == 2 and m == V.fround((1_000_000 - 2 * 7600 * 50) / (7600 * 5))
    assert V.Arm(True, 50_000.0, "MES", "BASE").route_contracts(2.0, 7600.0) == (0.0, 3)


def test_hac_matches_independent_newey_west():
    rng = np.random.default_rng(3)
    m = list(rng.normal(0.0004, 0.01, 800))
    c = list(0.7 * np.array(m) + rng.normal(0.0002, 0.006, 800))
    d, se, L = V.hac_dsr(m, c)
    y = np.column_stack([m, c, np.square(m), np.square(c)])
    n = len(m)
    yc = y - y.mean(0)
    psi = yc.T @ yc / n
    for j in range(1, L + 1):
        g = yc[j:].T @ yc[:-j] / n
        psi += (1 - j / (L + 1)) * (g + g.T)
    mu = y.mean(0)
    sm, sc = math.sqrt(mu[2] - mu[0] ** 2), math.sqrt(mu[3] - mu[1] ** 2)
    grad = np.array([mu[2] / sm ** 3, -mu[0] / (2 * sm ** 3), -mu[3] / sc ** 3, mu[1] / (2 * sc ** 3)])
    assert abs(se - math.sqrt(252 * grad @ psi @ grad / n)) < 1e-10
    assert abs(d - math.sqrt(252) * (mu[0] / sm - mu[1] / sc)) < 1e-12


def test_synthetic_exercises_every_path():
    res = V.run(BARS, "E1")
    tot = lambda key: sum(a.stats[z][key] for a in res["arms"] for z in ("W1", "W2"))
    assert tot("liq") > 0 and tot("forced") > 0 and any(a.ruined for a in res["arms"])
    assert res["rolls"]["W1"] > 0 and res["rolls"]["W2"] > 0


def test_generated_pine_is_fresh():
    r = subprocess.run([sys.executable, str(ROOT / "scripts/tradingview/build_volman.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


# ---------- workflow hooks and presets ----------
import pytest  # noqa: E402

from src.research import volman_tv_hooks as H  # noqa: E402


def _rows(*signals):
    return [{"Type": "Entry long", "Signal": s} for s in signals]


def test_selftest_hook(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "OUT", tmp_path)
    ok = H.selftest(_rows("VMST|R=PASS|P=3|W1=1/1.0|E1=1/2.0|E2=1/3.0|C=abc|E"))
    assert ok["verdict"] == "PARITY_PASS" and ok["exact"] == 3
    assert H.selftest(_rows("VMST|R=FAIL|P=2|C=abc|E"))["verdict"] == "SELFTEST_FAIL"
    assert H.selftest([])["verdict"] == "SELFTEST_MISSING"


def _census_rec(tag, d, n, bars, ro=0):
    return (f"VMC|{tag}|D={d}|F=19970909|B={bars}|G=0|R=4|RO={ro}|S=0|Z=0|FL=0|M=20190506|O0=1800|O1=1800|OC=0|OF=na|OL=na"
            f"|CL=1700|N={n}|E")


def test_census_hook_verdicts_and_refusals(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "OUT", tmp_path)
    gap = H.census(_rows(_census_rec("W1", 20220930, 1, 6580), _census_rec("W1", 20221027, 3, 6600)), "W1")
    assert gap["verdict"] == "CENSUS_NOT_FEASIBLE" and gap["record_sequence_gaps"] == 1   # a missing record N=2
    seq = H.census(_rows(_census_rec("W1", 20220930, 1, 6580), _census_rec("W1", 20221027, 2, 6600)), "W1")
    assert seq["verdict"] == "CENSUS_FEASIBLE" and seq["covered_through"] == "20221027"
    assert H.census(_rows(_census_rec("W2", 20251229, 1, 290)), "W2")["verdict"] == "CENSUS_FEASIBLE"
    assert H.census(_rows(_census_rec("W1", 20221027, 1, 4000)), "W1")["verdict"] == "CENSUS_NOT_FEASIBLE"   # < 20 years
    with pytest.raises(ValueError):
        H.census(_rows(_census_rec("W1", 20230115, 1, 6600)), "W1")            # a sealed date is refused
    with pytest.raises(ValueError):
        H.census(_rows(_census_rec("W2", 20251229, 1, 290)), "W1")             # wrong window refused


def test_presets_registered_and_outside_sealed_windows():
    from src.research import tradingview_presets as T
    for k in ("TV-ES-VOLMAN-SELFTEST-v1", "TV-ES-VOLMAN-CENSUS-W1-v1", "TV-ES-VOLMAN-CENSUS-W2-v1"):
        p = T.get(k)                                                          # source hash and protected windows re-verified
        assert p.kind == "engineering_verification" and p.interval_label == "1 day"


def test_first_w2_open_never_enters_pnl_in_e1():
    first_w2 = next(i for i, b in enumerate(BARS) if b.d8 >= V.W2_START)
    poisoned = copy.deepcopy(BARS)
    poisoned[first_w2].ao = math.nan
    assert _fp(poisoned, "E1") == _fp(BARS, "E1")
    assert V.zone(20241031) == "GAP" and V.zone(20241101) == "W2" and V.zone(20221101) == "GAP" and V.zone(20260102) == "AFTER"


def test_capture_checks_reject_blank_and_wrong_window_count(tmp_path, monkeypatch):
    from PIL import Image
    from src.research import tradingview_capture as cap
    monkeypatch.setattr(cap, "window_ids", lambda: [])
    assert cap.capture(tmp_path / "x.png")["ok"] is False
    monkeypatch.setattr(cap, "window_ids", lambda: [42])

    def fake_run(args, **kw):
        Image.new("RGB", (1200, 800), (30, 30, 30)).save(args[-1])          # a blank window (no Screen Recording)
        return type("R", (), {"returncode": 0, "stderr": ""})()
    monkeypatch.setattr(cap.subprocess, "run", fake_run)
    assert cap.capture(tmp_path / "blank.png")["ok"] is False

    def fake_run2(args, **kw):
        im = Image.new("RGB", (1600, 900), (20, 22, 30))
        from PIL import ImageDraw
        d = ImageDraw.Draw(im)
        d.rectangle([1000, 60, 1450, 420], fill=(255, 255, 255))
        for y in range(70, 410, 24):
            d.text((1010, y), "Sharpe managed 0.512", fill=(0, 0, 0))
        d.rectangle([100, 300, 900, 600], outline=(200, 60, 60))          # chart content elsewhere
        im.save(args[-1])
        return type("R", (), {"returncode": 0, "stderr": ""})()
    monkeypatch.setattr(cap.subprocess, "run", fake_run2)
    res = cap.capture(tmp_path / "ok.png")
    assert res["ok"] is True and res["window_id"] == 42 and res["crop_box"][0] >= 990
    assert Image.open(tmp_path / "ok.png").size == (res["width"], res["height"])   # only the table is kept
    import json as _json
    _json.dumps(res)                                                                  # the launcher prints it as JSON
