"""LEVEL-DEPLETION-TV5-v1 discovery script: refusals and dry-run registration (no TradingView, no market data)."""
import hashlib
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("ld_tv5_disc", ROOT / "scripts/research/level_depletion_tv5_discovery.py")
D = importlib.util.module_from_spec(spec)
spec.loader.exec_module(D)


def test_not_ready_so_check_fails_and_discover_refuses(tmp_path):
    """Before registration check() is 1; since the one discovery run was recorded it is 2 (never run again). Either way
    discover() must refuse."""
    assert D.check() in (1, 2)
    with pytest.raises(SystemExit, match="refused"):
        D.discover(tmp_path / "missing.csv")


def test_real_registration_needs_approval():
    with pytest.raises(SystemExit, match="approved"):
        D.register(dry_run=False, approved=False)


def test_dry_run_writes_only_a_copy_and_is_stable():
    from src.research import experiment_registry as reg
    before = hashlib.sha256(reg.PATH.read_bytes()).hexdigest()
    a, b = D.register(dry_run=True, approved=False), D.register(dry_run=True, approved=False)
    assert a["real_registry_unchanged"] and hashlib.sha256(reg.PATH.read_bytes()).hexdigest() == before
    assert a["event"]["experiment_id"] == b["event"]["experiment_id"] and a["event"]["spec_sha256"] == D.spec_sha()
    assert a["event"]["strategy_id"] == D.SID and a["event"]["parameters"]["trials"] == 3


def test_spec_pins_every_file_and_preset_matches():
    from src.research import tradingview_presets as tp
    s = D.spec()
    assert set(s["files_sha256"]) == set(D.PINNED)
    p = tp.get("TV-NQ-LD-DISCOVERY-5M-v1")
    assert p.kind == "research_trial" and p.source_sha256 == s["files_sha256"]["pine_discovery_run"]
    assert 'input.string("RESEARCH (outcomes; preregistered only)", "Mode"' in p.source.read_text()
