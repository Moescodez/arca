"""Synthetic only: no registration, price history, network or desktop access."""
import argparse
import json
import subprocess
import sys

import numpy as np
import pytest

from src.arca_mcp import local_agent as agent
from src.research import tv_research as tv
from test_tv_research import PKG


def test_owner_hold_precedes_registration(monkeypatch):
    monkeypatch.setattr(agent, 'read_json', lambda _: {'new_trials_on_hold': True})
    with pytest.raises(ValueError, match='owner hold'):
        agent.execute(argparse.Namespace(command='run', request='must-not-be-read'))


def test_missing_policy_fails_closed(monkeypatch):
    monkeypatch.setattr(agent, 'read_json', lambda _: {})
    with pytest.raises(ValueError, match='owner hold'):
        agent.require_trial_release()


def test_ingestion_requires_rights_reference(monkeypatch):
    monkeypatch.setattr(agent, 'read_json', lambda _: {})
    with pytest.raises(ValueError, match='authorization_reference'):
        agent.execute(argparse.Namespace(command='ingest', operator='x', fixture=False))


def test_duplicate_exports_rejected_before_analysis(tmp_path):
    pkg = tv.make_package(PKG, write=False)
    path = tmp_path / 'package.json'; path.write_text(json.dumps(pkg))
    csv = 'tests/fixtures/tv_list_of_trades_FIXTURE.csv'
    with pytest.raises(ValueError, match='duplicate export'):
        tv.import_run(path, [csv, csv], {}, record=False, fixture=True)


def test_tampered_package_refused(tmp_path):
    pkg = tv.make_package(PKG, write=False); pkg['slippage_ticks'] = 99
    path = tmp_path / 'package.json'; path.write_text(json.dumps(pkg))
    with pytest.raises(ValueError, match='fingerprint'):
        tv.import_run(path, [], {}, record=False)


def test_batched_bootstrap_preserves_original_result():
    trades = [{'net': float(i - 12), 'fees': 1., 'quantity': 1,
               'entry_time': f'2020-01-{i+1:02d}T10:00:00'} for i in range(25)]
    rng = np.random.default_rng(20261113)
    values = np.array([t['net'] for t in trades])
    original = values[rng.integers(0, len(values), size=(2000, len(values)))].sum(axis=1) / len(values)
    assert tv.analyze(trades, .5)['expectancy_ci90_day_block'] == [float(np.quantile(original, .05)), float(np.quantile(original, .95))]


def test_watchdog_stops_child_and_records_reason(tmp_path):
    marker = tmp_path / 'failure.txt'
    code = f'''from pathlib import Path
import time
from src.arca_mcp.resource_budget import start_watchdog
start_watchdog(lambda reason: Path({str(marker)!r}).write_text(reason), memory_mb=0, interval=.01)
time.sleep(10)
'''
    result = subprocess.run([sys.executable, '-c', code], timeout=5)
    assert result.returncode == 1
    assert 'RSS budget exceeded' in marker.read_text()


def test_oversized_export_refused_before_parser(tmp_path, monkeypatch):
    pkg = tv.make_package(PKG, write=False)
    package = tmp_path / 'package.json'; package.write_text(json.dumps(pkg))
    export = tmp_path / 'oversize.csv'
    with export.open('wb') as handle:
        handle.truncate(24_000_001)
    monkeypatch.setattr(tv, '_native_trades', lambda _: pytest.fail('parser must not run'))
    with pytest.raises(ValueError, match='size budget'):
        tv.import_run(package, [export], {}, record=False)


def test_path_traversal_package_refused(tmp_path):
    pkg = tv.make_package(PKG, write=False)
    pkg['package_id'] = '../../escape'
    package = tmp_path / 'package.json'; package.write_text(json.dumps(pkg))
    with pytest.raises(ValueError, match='simple names'):
        tv.import_run(package, ['unused'], {}, record=False)


def test_cli_fixture_end_to_end(tmp_path):
    package = tmp_path / 'package.json'
    package.write_text(json.dumps(tv.make_package(PKG, write=False)))
    operator = tmp_path / 'operator.json'; operator.write_text('{}')
    result = subprocess.run([sys.executable, '-m', 'src.arca_mcp.local_agent', 'ingest',
                             str(package), str(operator), 'tests/fixtures/tv_list_of_trades_FIXTURE.csv',
                             '--fixture', '--preview'], capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    evidence = json.loads(result.stdout)
    assert evidence['fixture'] is True
    assert evidence['metrics']['trades'] == 3
    assert evidence['metrics']['net_usd'] == pytest.approx(-63.66)


def test_worker_rejects_protected_binding_before_loading(monkeypatch):
    from src.arca_mcp import job
    monkeypatch.setattr(job.diagnose, 'load_market_binding', lambda _: {
        'sha256': 'expected', 'snapshot': 'data/futures/massive/forbidden.pkl',
    })
    monkeypatch.setattr(job.diagnose, 'load_market', lambda _: pytest.fail('must not open bars'))
    with pytest.raises(job.Stopped, match='mixed partitions'):
        job.admitted_data({'config': {'market': 'MNQ'}, 'window': {}, 'data_sha256': 'expected'})


def test_canonical_entrypoint_routes_without_dashboard_startup():
    result = subprocess.run([sys.executable, 'main.py', 'arca-agent', '--help'],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    assert 'stream-fixture' in result.stdout and 'stream-prepare' in result.stdout
    refused = subprocess.run([sys.executable, 'main.py', 'arca-agent', 'stream', '/does-not-exist'],
                             capture_output=True, text=True, timeout=15)
    assert refused.returncode == 2 and 'owner hold' in refused.stderr


def test_verification_failure_sets_nonzero_cli_exit(monkeypatch):
    from src.arca_mcp import local_agent
    monkeypatch.setattr(local_agent, 'execute', lambda args: {'verification_exit_code': 1})
    monkeypatch.setattr(__import__('resource'), 'setrlimit', lambda *args: None)
    assert local_agent.main(['verify-admitted']) == 1
