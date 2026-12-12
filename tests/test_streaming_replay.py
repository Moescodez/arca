"""Parity and failure tests on generated fixtures only; never touch research history."""
import copy
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pandas as pd
import pytest

from src.backtest import replay_engine as R
from src.backtest.streaming_replay import run_sessions, MODELS
from src.backtest.streaming_source import csv_sessions
from src.arca_mcp.streaming_agent import fixture_days, fixture_frames, run_workflow, DEFAULT_CONFIG
from test_replay_engine import sessions_frame, scripted, CONFIG, MID


def admission(days, evaluation=None):
    return {'admitted_sessions': days, 'evaluation_sessions': days if evaluation is None else evaluation, 'roll_sessions': []}


def compare(frames, config, info, model, slip, strategy=R.RegisteredRules):
    batch = MODELS[model](R.MinuteData(pd.concat(frames, ignore_index=True)), config, info,
                         slip=slip, strategy_cls=strategy).run()
    collected = {k: [] for k in ('trade', 'decision', 'session', 'equity', 'session_hash')}
    result = run_sessions(iter(frames), config, info, model=model, slip=slip, strategy_cls=strategy,
                          sink=lambda k, row: collected[k].append(copy.deepcopy(row)))
    assert result['chain_sha256'] == batch.chain
    for key, attribute in (('trade', 'trades'), ('decision', 'decisions'), ('session', 'sessions'), ('equity', 'equity')):
        assert collected[key] == getattr(batch, attribute), key
    assert {r['session']: r['sha256'] for r in collected['session_hash']} == batch.session_hashes
    expected = batch.result()['metrics']
    for key, value in expected.items():
        if isinstance(value, (float, list)):
            if isinstance(value, list) and value == [None, None]:
                assert result['metrics'][key] == value
            else:
                assert result['metrics'][key] == pytest.approx(value, rel=1e-11, abs=1e-8), key
        else:
            assert result['metrics'][key] == value, key
    return result


@pytest.mark.parametrize('model', list(MODELS))
@pytest.mark.parametrize('slip', [1, 3])
def test_exact_multisession_fills_chain_equity_and_metrics(model, slip):
    days = ['2025-03-07', '2025-03-10', '2025-03-11']  # DST crosses boundary
    edits = {(days[0], '10:30'): {'high': MID+25},
             (days[1], '10:30'): {'low': MID-15},
             (days[2], '10:30'): {'high': MID+25, 'low': MID-15}}
    frames = [sessions_frame([d], edits=edits) for d in days]
    script = {(d, '10:00'): (1, MID-10, MID+1, 5000) for d in days}
    result = compare(frames, CONFIG, admission(days), model, slip, scripted(script))
    assert result['metrics']['trades'] == 3
    assert result['max_buffered_result_rows'] < 400


@pytest.mark.parametrize('family', ['TREND_PULLBACK', 'OR_RETEST', 'STRUCTURE_RECLAIM'])
@pytest.mark.parametrize('tf', [5, 15])
@pytest.mark.parametrize('exit_rule', ['2R', '3R'])
def test_registered_rules_keep_warmup_and_indicators_across_sessions(family, tf, exit_rule):
    days = fixture_days(18)
    config = {**DEFAULT_CONFIG, 'family': family, 'tf': tf, 'exit': exit_rule, 'reward_risk': int(exit_rule[0])}
    info = admission(days, days[12:])
    info['roll_sessions'] = [days[14]]
    result = compare(list(fixture_frames(days)), config, info, 'replay_resting_limit_v2', 1)
    assert result['metrics']['evaluated_sessions'] == 6


@pytest.mark.parametrize('fault', ['missing', 'extra', 'reversed', 'short', 'gap', 'contract', 'instrument'])
def test_bad_input_never_returns_success(fault):
    days = fixture_days(2)
    frames = list(fixture_frames(days))
    if fault == 'missing': frames.pop()
    if fault == 'extra': frames.append(frames[-1])
    if fault == 'reversed': frames.reverse()
    if fault == 'short': frames[0] = frames[0].iloc[:-1]
    if fault == 'gap': frames[0].loc[100, 'bar_start_utc'] = frames[0].loc[99, 'bar_start_utc']
    if fault == 'contract': frames[0].loc[100, 'selected_contract'] = 'WRONG'
    if fault == 'instrument': frames[0].loc[100, 'instrument'] = 'ES'
    with pytest.raises(ValueError):
        run_sessions(iter(frames), DEFAULT_CONFIG, admission(days))


def test_csv_source_is_checked_through_eof(tmp_path):
    days = fixture_days(2)
    file = tmp_path / 'source.csv'
    frame = pd.concat(list(fixture_frames(days)), ignore_index=True)
    frame.to_csv(file, index=False)
    sha = hashlib.sha256(file.read_bytes()).hexdigest()
    result = run_sessions(csv_sessions(file, sha), DEFAULT_CONFIG, admission(days))
    assert result['bars'] == 780
    with pytest.raises(ValueError, match='checksum'):
        run_sessions(csv_sessions(file, '0'*64), DEFAULT_CONFIG, admission(days))


def test_long_csv_line_and_symlink_refused(tmp_path):
    file = tmp_path / 'source.csv'; file.write_text('x'*4097)
    with pytest.raises(ValueError, match='4096'):
        list(csv_sessions(file, '0'*64))
    link = tmp_path / 'link.csv'; link.symlink_to(file)
    with pytest.raises(ValueError, match='Symlink'):
        list(csv_sessions(link, '0'*64))


def test_hold_blocks_request_before_read(monkeypatch):
    from src.arca_mcp import streaming_agent as agent
    monkeypatch.setattr(agent, 'prepare_request', lambda _: pytest.fail('request read under hold'))
    with pytest.raises(ValueError, match='owner hold'):
        agent.run_workflow(request_path='does-not-exist')


def test_fixture_cannot_accept_market_data(tmp_path):
    with pytest.raises(ValueError, match='internally generated'):
        run_workflow(fixture_count=2, request_path='source.csv', output_root=tmp_path)


def test_fixture_pipeline_dedup_and_tamper_refusal(tmp_path):
    first = run_workflow(fixture_count=14, output_root=tmp_path)
    assert first['fixture'] and not first['reused']
    again = run_workflow(fixture_count=14, output_root=tmp_path)
    assert again['reused'] and first['scenarios'] == again['scenarios']
    result = Path(first['directory']) / 'RESULT.json'
    result.write_text(result.read_text().replace('TEST FIXTURE', 'ALTERED DATA'))
    with pytest.raises(ValueError, match='seal'):
        run_workflow(fixture_count=14, output_root=tmp_path)


def test_cli_memory_stays_bounded_as_history_grows(tmp_path):
    peaks = []
    for days in (20, 200):
        result = subprocess.run([sys.executable, '-m', 'src.arca_mcp.local_agent', 'stream-fixture',
            '--sessions', str(days), '--output', str(tmp_path), '--seconds', '120'],
            text=True, capture_output=True, timeout=150,
            env={**os.environ, 'OMP_NUM_THREADS': '1', 'OPENBLAS_NUM_THREADS': '1', 'VECLIB_MAXIMUM_THREADS': '1'})
        assert result.returncode == 0, result.stderr
        report = json.loads(result.stdout)
        peaks.append(report['peak_rss_mib'])
        assert report['scenarios']['1']['bars'] == days * 390
        assert report['scenarios']['3']['max_buffered_result_rows'] < 800
        assert sum(p.stat().st_size for p in Path(report['directory']).iterdir()) < 100_000
    assert max(peaks) < 1500
    assert peaks[1] - peaks[0] < 40, peaks
    print('Fresh-process RSS MiB, 20 / 200 sessions:', peaks)


def test_account_breach_and_contract_roll_state_match():
    days = fixture_days(3)
    frames = [sessions_frame([day], edits={(days[0], '10:01'): {
        'open': MID-300, 'high': MID-300, 'low': MID-300, 'close': MID-300}}) for day in days]
    frames[-1]['selected_contract'] = 'SYNTH-NEXT'
    script = {(day, '10:00'): (1, MID-10, MID+1, 5000) for day in days}
    result = compare(frames, CONFIG, admission(days), 'replay_resting_limit_v2', 3, scripted(script))
    assert result['metrics']['topstep_mll_status'] == 'BREACHED'
    assert result['metrics']['trades'] == 1


def test_failure_is_preserved_without_success_receipt(tmp_path, monkeypatch):
    from src.arca_mcp import streaming_agent as agent
    def broken(days):
        yield from fixture_frames(days[:1])
        raise ValueError('synthetic interrupted input')
    monkeypatch.setattr(agent, 'fixture_frames', broken)
    with pytest.raises(ValueError, match='interrupted input'):
        run_workflow(fixture_count=2, output_root=tmp_path)
    folder = next(tmp_path.glob('fixture-*'))
    assert (folder / 'FAILURE.json').exists()
    assert not (folder / 'COMPLETED.json').exists()
    assert not (folder / 'RESULT.json').exists()
    with pytest.raises(ValueError, match='missing or unreadable'):
        run_workflow(fixture_count=2, output_root=tmp_path)


def test_metadata_admission_is_bound_and_protected_windows_refused(tmp_path, monkeypatch):
    from src.arca_mcp.streaming_agent import prepare_request
    days = fixture_days(2)
    source = str(tmp_path / 'never-open-this.csv')
    info = admission(days)
    binding = tmp_path / 'binding.json'
    from src.backtest import admitted_stream as adapter
    entry = {'snapshot': source, 'source': source, 'sha256': 'a'*64, 'source_sha256': 'a'*64,
             'admission': str(tmp_path / 'receipt.json'), 'product': 'MNQ', 'status': 'ADMITTED_WITH_EXCLUSIONS',
             'backtest_permitted': True, 'warmup_sessions': [], **info}
    monkeypatch.setattr(adapter, 'ROOT', tmp_path.resolve())
    monkeypatch.setattr(adapter, 'canonical_binding', lambda product: entry)
    binding.write_text(json.dumps({'MNQ': entry}))
    request = {'model': 'replay_resting_limit_v2', 'product': 'MNQ', 'config': DEFAULT_CONFIG,
               'info': info, 'source': {'format': 'admitted_binding'},
               'partition': 'development', 'external_processing_authorized': True,
               'authorization_reference': 'SYNTHETIC TEST', 'hypothesis': 'SYNTHETIC TEST',
               'admission_reference': str(binding), 'admission_sha256': hashlib.sha256(binding.read_bytes()).hexdigest()}
    file = tmp_path / 'request.json'; file.write_text(json.dumps(request))
    assert prepare_request(file)['info'] == entry  # Does not open the nonexistent source.
    for changes in ({'status': 'REJECTED'}, {'backtest_permitted': False}, {'source_sha256': 'b'*64}):
        binding.write_text(json.dumps({'MNQ': {**entry, **changes}}))
        request['admission_sha256'] = hashlib.sha256(binding.read_bytes()).hexdigest()
        file.write_text(json.dumps(request))
        with pytest.raises(ValueError, match='not admitted|canonical'):
            prepare_request(file)
    binding.write_text('{}')
    with pytest.raises(ValueError, match='binding checksum'):
        prepare_request(file)
    request['info']['admitted_sessions'] = ['2024-01-02']
    file.write_text(json.dumps(request))
    with pytest.raises(PermissionError, match='protected'):
        prepare_request(file)


def test_unsupported_config_refused_without_consuming_source():
    def forbidden():
        pytest.fail('Source must not open')
        yield
    with pytest.raises(ValueError, match='Fixed exit'):
        run_sessions(forbidden(), {**DEFAULT_CONFIG, 'exit': 'TRAIL'}, admission(fixture_days(1)))


def test_streaming_respects_existing_engine_lock(tmp_path, monkeypatch):
    import fcntl
    from src.backtest import research_workbench as w
    monkeypatch.setattr(w, 'OUTPUT', tmp_path)
    with (tmp_path / '.execution.lock').open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match='engine busy'):
            run_workflow(fixture_count=1, output_root=tmp_path)
    assert not list(tmp_path.glob('fixture-*'))


@pytest.mark.parametrize('model,entry', [('replay_bar_ioc_v1', 'IOC'), ('replay_resting_limit_v1', 'RESTING'), ('replay_resting_limit_v2', 'RESTING')])
def test_stream_deduplicates_canonical_prior_studies_across_code_versions(model, entry):
    from src.arca_mcp.streaming_agent import prior_equivalent
    config = {**DEFAULT_CONFIG, 'id': 'different-label'}
    request = {'config': config, 'product': 'MNQ', 'model': model}
    row = {'event_type': 'experiment_registration', 'instrument': 'MNQ', 'strategy_id': 'OLD-v2',
           'parameters': {'config': {**config, 'entry': entry}, 'stream_identity': 'old-code-digest'}}
    assert prior_equivalent([row], request, 'new-code-digest', 'economic') == 'OLD-v2'
    assert prior_equivalent([{**row, 'instrument': 'MES'}], request, 'new-code-digest', 'economic') is None
    legacy = {**row, 'parameters': {'config': {k: v for k, v in config.items() if k != 'entry'}}}
    if entry == 'IOC':
        assert prior_equivalent([legacy], request, 'new-code-digest', 'economic') == 'OLD-v2'


def test_economic_identity_survives_code_changes_without_legacy_config():
    from src.arca_mcp.streaming_agent import prior_equivalent
    request = {'config': DEFAULT_CONFIG, 'product': 'MNQ', 'model': 'replay_bar_ioc_v1'}
    rows = [{'event_type': 'experiment_registration', 'strategy_id': 'prior',
             'parameters': {'economic_identity': 'same', 'stream_identity': 'old'}}]
    assert prior_equivalent(rows, request, 'new', 'same') == 'prior'
