"""Serial streaming research workflow with an internal-only fixture lane."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import resource
import sys
from datetime import date, datetime, timezone

from src.backtest.streaming_replay import run_sessions, MODELS, validate_config
from src.research.bounded_io import read_bounded_regular_file

ROOT = Path(__file__).resolve().parents[2]
VERSION = 'arca_streaming_v1'
DEFAULT_CONFIG = {'id': 'SYNTHETIC-STREAM-v1', 'family': 'TREND_PULLBACK', 'tf': 5,
                  'exit': '2R', 'reward_risk': 2, 'htf': True}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()).hexdigest()


def fixture_days(count):
    import pandas as pd
    return [d.strftime('%Y-%m-%d') for d in pd.bdate_range('2019-01-02', periods=count)]


def fixture_frames(days):
    """Deterministic generated prices only. Never accepts an external data path."""
    import numpy as np
    import pandas as pd
    price = 20000.
    rng = np.random.default_rng(20261113)
    for day in days:
        changes = rng.choice([-1., -.5, .25, .5, 1.], size=390)
        closes = price + np.cumsum(changes)
        opens = np.r_[price, closes[:-1]]
        stamps = pd.date_range(day + ' 09:30', periods=390, freq='min', tz='America/New_York')
        yield pd.DataFrame({'open': opens, 'high': np.maximum(opens, closes) + .5,
                            'low': np.minimum(opens, closes) - .5, 'close': closes,
                            'volume': 5000., 'session_end_date': day, 'selected_contract': 'SYNTHETIC',
                            'bar_start_utc': stamps.tz_convert('UTC'), 'bar_start_et': stamps, 'instrument': 'MNQ'})
        price = float(closes[-1])


class OutputDigest:
    """Hash every finalized output row without retaining per-minute evidence."""
    def __init__(self):
        self.chain = hashlib.sha256()
        self.count = 0

    def __call__(self, kind, row):
        self.chain.update(json.dumps([kind, row], sort_keys=True, allow_nan=False, separators=(',', ':')).encode() + b'\n')
        self.count += 1


def prepare_request(path):
    """Metadata-only validation; does not open price data or register a trial."""
    request = json.loads(read_bounded_regular_file(path, maximum_bytes=256_000, label='stream request'))
    if request.get('model') not in MODELS or request.get('product') != 'MNQ':
        raise ValueError('Explicit supported replay model and MNQ product required')
    source = request['source']
    if source.get('format') != 'admitted_binding':
        raise ValueError('Production streaming requires the canonical admitted_binding; arbitrary CSV admission is unsupported')
    if request.get('partition') != 'development' or request.get('external_processing_authorized') is not True or not request.get('authorization_reference'):
        raise ValueError('Authorized development data and its permission reference are required')
    from src.data_acquisition.protected import assert_permitted
    from src.data_acquisition.core import assert_not_quarantined
    days = request['info']['admitted_sessions']
    if not days or len(days) > 20000 or days != sorted(set(days)):
        raise ValueError('Explicit ordered admission including warmup is required')
    for day in days:
        assert_permitted('MNQ', date.fromisoformat(day), date.fromisoformat(day))
    if not request.get('hypothesis') or not request.get('admission_reference'):
        raise ValueError('Hypothesis and admission reference required')
    validate_config(request['config'], request['model'])
    if 'evaluation_sessions' not in request['info']:
        raise ValueError('Explicit evaluation sessions required')
    for key in ('evaluation_sessions', 'roll_sessions'):
        values = request['info'].get(key, [])
        if len(set(values)) != len(values) or not set(values) <= set(days):
            raise ValueError('Evaluation/roll sessions must be unique admitted dates')
    # A caller-provided checksum is integrity evidence, not admission authority.
    reference = ROOT / request['admission_reference']
    assert_not_quarantined(reference)
    payload = read_bounded_regular_file(reference, maximum_bytes=256_000, label='admission binding')
    if hashlib.sha256(payload).hexdigest() != request.get('admission_sha256'):
        raise ValueError('Admission binding checksum mismatch')
    binding = json.loads(payload)
    from src.backtest.admitted_stream import validate_binding
    entry = binding.get(request['product']) or {}
    validate_binding(entry, request['product'])
    for key in ('admitted_sessions', 'warmup_sessions', 'evaluation_sessions', 'roll_sessions'):
        if entry.get(key, []) != request['info'].get(key, []):
            raise ValueError('Request session list differs from admitted binding')
    request['info'] = entry
    source.update(sha256=entry['source_sha256'], admitted=entry)
    return request


def prior_equivalent(rows, request, identity, economic_identity):
    """Use the canonical cross-study rules; code changes do not create a new hypothesis."""
    from src.arca_mcp.tools import _prior_equivalent
    config = request['config']
    entry = 'IOC' if request['model'] == 'replay_bar_ioc_v1' else 'RESTING'
    prior = _prior_equivalent(rows, request['product'], config['family'], config['tf'], config['exit'], entry)
    if prior:
        return prior
    for row in rows:
        parameters = row.get('parameters', {})
        if parameters.get('stream_identity') == identity or parameters.get('economic_identity') == economic_identity:
            return row.get('strategy_id', 'previous streaming trial')
    return None


def run_workflow(*, fixture_count=None, request_path=None, output_root=None, seconds=300):
    # Share the existing worker's execution lock, including fixture runs.
    if fixture_count is None:
        from src.arca_mcp.local_agent import require_trial_release
        require_trial_release()
    import fcntl
    from src.backtest import research_workbench as workbench
    # Explicit fixture output roots are self-contained (including their lock).
    # Real runs and default fixtures share the legacy worker's lock.
    lock_root = Path(output_root) if fixture_count is not None and output_root else workbench.OUTPUT
    from src.research import storage_guard
    storage_guard.check(.6, destination=Path(output_root) if output_root else ROOT / 'reports/research/streaming_v1')
    storage_guard.check(.001, destination=lock_root)
    lock_root.mkdir(parents=True, exist_ok=True)
    with (lock_root / '.execution.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise ValueError('Research engine busy; no streaming trial registered') from exc
        return _run_workflow(fixture_count=fixture_count, request_path=request_path,
                             output_root=output_root, seconds=seconds)


def _run_workflow(*, fixture_count=None, request_path=None, output_root=None, seconds=300):
    """Prepare -> deduplicate -> register (real only) -> two streams -> receipt.

    Real execution checks the existing owner hold before even reading a request.
    Fixture mode has no source path, registry writes, or trading-candidate status.
    """
    if fixture_count is not None:
        if request_path is not None or isinstance(fixture_count, bool) or not 1 <= fixture_count <= 5000:
            raise ValueError('Fixture mode accepts only 1..5000 internally generated sessions')
        days = fixture_days(fixture_count)
        request = {'fixture': True, 'generator': 'synthetic_random_walk_v1', 'sessions': fixture_count,
                   'config': DEFAULT_CONFIG, 'model': 'replay_resting_limit_v2', 'product': 'MNQ',
                   'info': {'admitted_sessions': days, 'evaluation_sessions': days[12:], 'roll_sessions': []}}
        source = lambda: fixture_frames(days)
    else:
        from src.arca_mcp.local_agent import require_trial_release
        require_trial_release()
        request = prepare_request(request_path)
        if request.get('approved') is not True:
            raise ValueError('Exact trial approval required')
        from src.backtest.admitted_stream import admitted_sessions
        source = lambda: admitted_sessions(request['source']['admitted'], product=request['product'])
    if not 1 <= seconds <= 1800:
        raise ValueError('Wall-time budget must be 1..1800 seconds')
    # Bind the versioned adapter and engine source; no stale reuse after code changes.
    from src.backtest import replay_engine, replay_resting_limit, streaming_replay, streaming_source, research_execution, admitted_stream
    code_hashes = {Path(m.__file__).name: hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest()
                   for m in (replay_engine, replay_resting_limit, streaming_replay, streaming_source, research_execution, admitted_stream)}
    code_hashes['streaming_agent.py'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    economic = {k: request[k] for k in ('model', 'product', 'info')}
    economic['config'] = {k: v for k, v in request['config'].items() if k != 'id'}
    economic['source'] = request.get('source', {}).get('sha256') or request.get('generator')
    economic['fixture'] = fixture_count is not None
    identity = digest({'version': VERSION, 'economic_request': economic, 'code': code_hashes})
    economic_identity = digest(economic)
    root = Path(output_root) if output_root else ROOT / 'reports/research/streaming_v1'
    from src.research import storage_guard
    storage_guard.check(.6, destination=root)
    root.mkdir(parents=True, exist_ok=True)
    folder = root / (('fixture-' if fixture_count is not None else 'trial-') + identity[:24])
    # Existing completed receipt is checked, not overwritten or recomputed.
    if folder.exists():
        receipt = json.loads(read_bounded_regular_file(folder / 'RESULT.json', maximum_bytes=100_000, label='saved result'))
        completed = json.loads(read_bounded_regular_file(folder / 'COMPLETED.json', maximum_bytes=1000, label='completion marker'))
        seal = read_bounded_regular_file(folder / 'RESULT.sha256', maximum_bytes=100, label='result seal').decode().strip()
        if digest(receipt) != seal or receipt.get('identity') != identity or completed.get('receipt_sha256') != seal:
            raise ValueError('Saved streaming evidence does not match its seal/request')
        return {**receipt, 'reused': True, 'directory': str(folder)}
    if fixture_count is None:
        from src.research import experiment_registry as registry
        prior = prior_equivalent(registry.read_registry(), request, identity, economic_identity)
        if prior:
            raise ValueError(f'This configuration was already studied as {prior}; reuse its evidence')
    folder.mkdir()  # Exclusive reservation: concurrent/partial runs cannot overwrite.
    def write(name, value):
        with (folder / name).open('x') as handle:
            json.dump(value, handle, indent=2, allow_nan=False)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
    write('REQUEST.json', {'request': request, 'identity': identity, 'source_hashes': code_hashes})
    registration = None
    if fixture_count is None:
        registration = 'ARCA-STREAM-' + identity[:24]
        registry_config = {**request['config'], 'entry': 'IOC' if request['model'] == 'replay_bar_ioc_v1' else 'RESTING'}
        registry.register_experiment(hypothesis=request['hypothesis'], strategy_id=registration,
            spec_sha256=identity, parameters={'stream_identity': identity, 'economic_identity': economic_identity,
                'config': registry_config, 'model': request['model']}, instrument=request['product'],
            timeframe=str(request['config']['tf']), partition='development', status='PREREGISTERED_STREAMING',
            timestamp=datetime.now(timezone.utc).isoformat(), source=str(folder / 'REQUEST.json'))
    from src.arca_mcp.resource_budget import start_watchdog
    stop = start_watchdog(lambda reason: write('FAILURE.json', {'detail': reason, 'identity': identity}),
                          memory_mb=1500, seconds=seconds)
    try:
        scenarios = {}
        for slip in (1, 3):  # Serial: never hold two engines or datasets in memory.
            sink = OutputDigest()
            scenarios[str(slip)] = run_sessions(source(), request['config'], request['info'],
                model=request['model'], product=request['product'], slip=slip, sink=sink)
            scenarios[str(slip)].update(output_sha256=sink.chain.hexdigest(), finalized_output_rows=sink.count)
        receipt = {'identity': identity, 'version': VERSION, 'fixture': fixture_count is not None,
                   'label': 'TEST FIXTURE — NOT RESEARCH EVIDENCE' if fixture_count is not None else 'DEVELOPMENT SIMULATION — NOT INDEPENDENT VALIDATION',
                   'scenarios': scenarios, 'source_hashes': code_hashes, 'broker_execution_enabled': False,
                   'promotion_allowed': False, 'peak_rss_mib': resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 ** 2 if sys.platform == 'darwin' else 1024),
                   'output_policy': 'compact metrics and hashes only; no candles or minute equity stored'}
        stop.set()  # Final bounded transaction, not long-running computation.
        write('RESULT.json', receipt)
        with (folder / 'RESULT.sha256').open('x') as handle:
            handle.write(digest(receipt) + '\n')
        if registration:
            registry.record_spec_experiment_outcome(strategy_id=registration, spec_sha256=identity,
                outcome={'receipt_sha256': digest(receipt)}, status='STREAMING_DEVELOPMENT_RESULT',
                source=str(folder / 'RESULT.json'), recorded_at=datetime.now(timezone.utc).isoformat())
        write('COMPLETED.json', {'receipt_sha256': digest(receipt)})
        return {**receipt, 'directory': str(folder), 'reused': False}
    except Exception as exc:
        stop.set()
        if not (folder / 'FAILURE.json').exists():
            write('FAILURE.json', {'identity': identity, 'detail': str(exc)[:500], 'registered': registration})
        raise
    finally:
        stop.set()
