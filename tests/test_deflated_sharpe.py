import hashlib
import json
import math
import random
from pathlib import Path
from statistics import NormalDist

import pytest

from src.research import deflated_sharpe as D

ROOT = Path(__file__).resolve().parents[1]
N = NormalDist()


def test_psr_matches_the_formula():
    sr, n, skew, kurt = 0.12, 250, -0.4, 5.0
    expected = N.cdf(sr * math.sqrt(n - 1) / math.sqrt(1 - skew * sr + (kurt - 1) / 4 * sr * sr))
    assert D.psr(sr, n, skew, kurt) == pytest.approx(expected, abs=1e-12)
    assert D.psr(0.0, 100) == pytest.approx(0.5)


def test_expected_max_sharpe_reference_value_and_monotonic():
    assert D.expected_max_sr(1, 1.0) == 0.0
    assert D.expected_max_sr(1000, 1.0) == pytest.approx(3.2546, abs=1e-3)       # (1-g)z(1-1/N) + g z(1-1/(Ne))
    vals = [D.expected_max_sr(n, 0.01) for n in (2, 10, 100, 816)]
    assert vals == sorted(vals) and D.expected_max_sr(100, 0.04) == pytest.approx(2 * D.expected_max_sr(100, 0.01))


def test_dsr_is_deflated_and_reports_assumptions():
    rng = random.Random(20261124)
    r = [rng.gauss(0.08, 1.0) for _ in range(300)]
    one = D.dsr(r, 1)
    many = D.dsr(r, 816, trial_basis="programme")
    assert one["deflated_sharpe_ratio"] == pytest.approx(one["psr_vs_zero"])          # N = 1: no deflation
    assert many["deflated_sharpe_ratio"] < one["deflated_sharpe_ratio"]
    assert many["sr_variance_assumed_null"] and many["sr_variance_across_trials"] == pytest.approx(1 / 299)
    assert any("correlated" in x for x in many["limitations"]) and "not a forecast" in many["reading"]


def test_min_track_record_length():
    assert D.min_track_record_length(0.0) is None
    short, long = D.min_track_record_length(0.3), D.min_track_record_length(0.1)
    assert 1 < short < long


def test_bad_inputs():
    with pytest.raises(ValueError):
        D.moments([1.0, 2.0])
    with pytest.raises(ValueError):
        D.moments([1.0, 1.0, 1.0])
    with pytest.raises(ValueError):
        D.expected_max_sr(0, 1.0)


def test_cli_is_read_only_and_reports_both_counts(tmp_path, capsys):
    import importlib.util
    registry = ROOT / "data/research/experiment_registry.jsonl"
    before = hashlib.sha256(registry.read_bytes()).hexdigest() if registry.exists() else None
    f = tmp_path / "r.txt"
    f.write_text("\n".join(str(x) for x in [0.5, -1, 2, -1, -1, 1.2, -1, 3, -1, 0.4]))
    spec = importlib.util.spec_from_file_location("dsr_cli", ROOT / "scripts/research/deflated_sharpe_report.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main([str(f), "--family-trials", "12", "--programme"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert set(out) == {"family", "programme_upper_bound"} and out["family"]["n_trials"] == 12
    assert out["programme_upper_bound"]["n_trials"] >= 816
    after = hashlib.sha256(registry.read_bytes()).hexdigest() if registry.exists() else None
    assert before == after
