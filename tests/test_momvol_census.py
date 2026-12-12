"""MOMVOL-CENSUS-v1 (family A, S1-S2): features identical to MOMVOL v1, causal events, exact forward moves, correct clustered stats.
Synthetic engineering bars only; no market data."""
import math
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts/tradingview"))
import build_momvol as BM  # noqa: E402
from src.research import momvol as M  # noqa: E402
from src.research import momvol_census as C  # noqa: E402


class Logged(C.Census):
    def __post_init__(self):
        super().__post_init__()
        self.events = []

    def _add(self, ev, h, x):
        self.events.append((dict(ev), h, x))
        super()._add(ev, h, x)


@pytest.fixture(scope="module")
def run():
    bars = BM.synthetic(sessions=40, seed=8)
    e, c = M.Engine(), Logged()
    for b in bars:
        e.step(b)
        c.step(b)
    e.finish()
    c.finish()
    return bars, e, c


def test_features_and_thresholds_equal_momvol_v1(run):
    _, e, c = run
    assert e.thr_log.keys() == c.thr_log.keys()
    for d in e.thr_log:
        for k in ("m", "rv", "a_lo", "a_hi", "p"):
            assert e.thr_log[d][k] == c.thr_log[d][k], (d, k)
    sig = {(d["session"], d["minute"], d["dir"]) for d in e.decisions if d["arm"] == "SIG"}
    events = {(ev["d8"], ev["minute"], ev["dir"]) for ev, h, _ in c.events if ev["arm"] == "SIG" and h == 3}
    assert sig <= events          # MOMVOL v1's locked-out SIG decisions are a subset of the census's SIG events


def test_forward_moves_are_exact_and_end_by_15_55(run):
    bars, _, c = run
    by = defaultdict(list)
    for b in bars:
        by[b.d8].append(b)
    assert c.events
    for ev, h, x in c.events:
        day = by[ev["d8"]]
        i = [b.minute for b in day].index(ev["minute"]) + 1          # entry bar = next bar
        exit_bar = day[i + h - 1]
        assert exit_bar.minute <= 950
        assert x == pytest.approx(ev["dir"] * (exit_bar.close - day[i].open) / ev["atr"], abs=1e-12)


def test_events_are_causal_later_bars_change_nothing(run):
    bars, _, _ = run
    sessions = list(dict.fromkeys(b.d8 for b in bars))
    cutoff = sessions[29]
    a, b = C.Census(record_until=cutoff), C.Census(record_until=cutoff)
    changed = [M.Bar(x.d8, x.minute, x.open, x.high * 1.5, x.low * 0.5, x.close * 1.1, x.volume * 9, x.nonfull)
               if x.d8 > cutoff else x for x in bars]
    for x in bars:
        a.step(x)
    for x in changed:
        b.step(x)
    a.finish()
    b.finish()
    assert a.records() == b.records()


def test_clustered_and_paired_statistics_match_a_direct_computation(run):
    _, _, c = run
    recs = c.records()
    assert len(recs) == len(C.KEYS) + 8 + 1 == 237
    res = C.analyse(recs)
    g = res["meta"]["full"]
    for h in C.HORIZONS:
        per = defaultdict(lambda: defaultdict(list))
        for ev, hh, x in c.events:
            if hh == h:
                per[ev["arm"]][ev["d8"]].append(x)
        def direct(arm):
            xs = [x for v in per[arm].values() for x in v]
            m = sum(xs) / len(xs)
            u = [sum(x - m for x in v) / len(xs) for v in per[arm].values()]
            return m, math.sqrt(g / (g - 1) * sum(t * t for t in u))
        for arm in C.ARMS:
            m, se = direct(arm)
            assert res["S1"][h][arm]["mean_atr"] == pytest.approx(m, abs=1e-7)   # records carry 6 decimals
            assert res["S1"][h][arm]["se"] == pytest.approx(se, rel=1e-4)
        ma, mb = direct("SIG")[0], direct("RND")[0]
        na_ = sum(len(v) for v in per["SIG"].values())
        nb = sum(len(v) for v in per["RND"].values())
        days = set(per["SIG"]) | set(per["RND"])
        u = [sum(x - ma for x in per["SIG"].get(d, [])) / na_ - sum(x - mb for x in per["RND"].get(d, [])) / nb for d in days]
        se = math.sqrt(g / (g - 1) * sum(t * t for t in u))
        assert res["S1"][h]["SIG_minus_RND"]["diff"] == pytest.approx(ma - mb, abs=1e-7)
        assert res["S1"][h]["SIG_minus_RND"]["se"] == pytest.approx(se, rel=1e-4)


def test_holm_and_costs():
    adj = C.holm({1: 0.01, 2: 0.04, 3: 0.03, 4: 0.5})
    assert adj[1] == pytest.approx(0.04) and adj[3] == pytest.approx(0.09) and adj[2] == pytest.approx(0.09) and adj[4] == pytest.approx(0.5)
    assert C.COST_POINTS["base"] == pytest.approx(0.59) and C.COST_POINTS["stress"] == pytest.approx(1.09)


def test_generated_pine_is_current():
    r = subprocess.run([sys.executable, str(ROOT / "scripts/tradingview/build_momvol_census.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_hooks_read_an_export_and_refuse_incomplete_ones(run, tmp_path, monkeypatch):
    from src.research import momvol_census_hooks as H
    monkeypatch.setattr(H, "OUT", tmp_path)
    _, _, c = run
    recs = c.records()
    rows = [{"Type": "Entry long", "Signal": f"MC|{r}|N={i + 1}|E"} for i, r in enumerate(recs)]
    rows += [{"Type": "Exit long", "Signal": "X"}]
    out = H.census(list(reversed(rows)))
    assert out["exact"] == 237 and out["verdict"] in ("CONTINUATION_PRESENT", "CONTINUATION_BELOW_COSTS", "NO_CONTINUATION_INFORMATION")
    assert H.census(rows[:-10])["verdict"] == "CENSUS_INVALID"
    assert H.census(rows + [{"Type": "Entry long", "Signal": "MCINCOMPLETE|emitted=5|E"}])["verdict"] == "CENSUS_INVALID"
    st = [{"Type": "Entry long", "Signal": "MCST|R=PASS|X=237|C=237|F=0|FF=|E"}]
    assert H.selftest(st)["verdict"] == "PARITY_PASS"
    assert H.selftest([{"Type": "Entry long", "Signal": "MCST|R=FAIL|X=237|C=237|F=2|FF=x|E"}])["verdict"] == "SELFTEST_FAIL"
