"""Research storage guard: refuses unsafe writes, never deletes."""
import pytest

from src.research import storage_guard as sg

P = {"min_free_gb": 6.0, "research_tree": "reports/research", "research_budget_mb": 500, "per_run_max_mb": 25}


def test_allows_a_small_write_with_room():
    assert sg.check(1.0, policy=P, free_bytes=9 * 10**9, used_mb=70)["free_gb"] == 9.0


@pytest.mark.parametrize("free,used,incoming", [(5.9e9, 70, 1), (9e9, 70, 30), (9e9, 499.5, 1)])
def test_refuses_low_space_oversized_runs_and_budget_overflow(free, used, incoming):
    with pytest.raises(sg.StorageRefused):
        sg.check(incoming, policy=P, free_bytes=int(free), used_mb=used)


def test_checks_destination_volume_and_retains_local_reserve(tmp_path, monkeypatch):
    from types import SimpleNamespace
    local = tmp_path / 'local'; local.mkdir()
    external = tmp_path / 'external'; external.mkdir()
    monkeypatch.setattr(sg, 'ROOT', local)
    monkeypatch.setattr(sg.shutil, 'disk_usage', lambda p: SimpleNamespace(free=(5 if p == external else 10) * 10**9))
    with pytest.raises(sg.StorageRefused, match='free space'):
        sg.check(.6, policy=P, destination=external / 'new-output')
    monkeypatch.setattr(sg.shutil, 'disk_usage', lambda p: SimpleNamespace(free=(5 if p == local else 10) * 10**9))
    with pytest.raises(sg.StorageRefused, match='free space'):
        sg.check(.6, policy=P, destination=external)


def test_custom_output_is_accounted_without_double_counting(tmp_path, monkeypatch):
    monkeypatch.setattr(sg, 'ROOT', tmp_path)
    canonical = tmp_path / P['research_tree']; canonical.mkdir(parents=True)
    external = tmp_path / 'external'; external.mkdir()
    monkeypatch.setattr(sg, 'tree_mb', lambda p: 400 if p == canonical else 101)
    with pytest.raises(sg.StorageRefused, match='research tree'):
        sg.check(.6, policy=P, free_bytes=10**10, destination=external)
    assert sg.check(.6, policy=P, free_bytes=10**10, destination=canonical / 'child')['research_mb'] == 400


@pytest.mark.parametrize('value', [-1, float('nan'), float('inf'), True])
def test_invalid_sizes_fail_closed(value):
    with pytest.raises(sg.StorageRefused):
        sg.check(value, policy=P, free_bytes=10**10, used_mb=0)
