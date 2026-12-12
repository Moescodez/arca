"""Local CLI over existing ARCA workflows. No network acquisition or desktop control."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
# Set before importing numerical modules. One process, one numerical thread.
for key in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'VECLIB_MAXIMUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS'):
    os.environ[key] = '1'
sys.path.insert(0, str(ROOT / 'scripts'))
from src.research.bounded_io import read_bounded_regular_file


def read_json(path):
    return json.loads(read_bounded_regular_file(path, maximum_bytes=256_000, label='request'))


def require_trial_release():
    policy = read_json(ROOT / 'configs/arca_local_agent_v1.json')
    if policy.get('new_trials_on_hold') is not False:
        raise ValueError('New trials are on owner hold; preparation and saved-result inspection remain available.')


def execute(args):
    if args.command in ('stream', 'stream-fixture', 'stream-prepare'):
        from src.arca_mcp import streaming_agent
        if args.command == 'stream-prepare':
            return streaming_agent.prepare_request(args.request)
        return streaming_agent.run_workflow(
            fixture_count=args.sessions if args.command == 'stream-fixture' else None,
            request_path=args.request if args.command == 'stream' else None,
            output_root=args.output, seconds=args.seconds)
    if args.command == 'verify-admitted':
        # Reproduces a sealed, already-registered preset through the admission-bound iterator; registers nothing.
        import importlib.util
        spec = importlib.util.spec_from_file_location('verify_admitted_stream', ROOT / 'scripts/research/verify_admitted_stream.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        from src.arca_mcp.resource_budget import start_watchdog
        stop = start_watchdog(lambda reason: print(reason, file=sys.stderr, flush=True), memory_mb=1500, seconds=1800)
        try:
            return {'verification_exit_code': module.main(args.preset)}
        finally:
            stop.set()
    from src.research import tv_research as tv
    if args.command == 'prepare':
        package = read_json(args.request)
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', package.get('package_id', '')):
            raise ValueError('package_id must be a simple name')
        pine = (ROOT / package['pine_path']).resolve()
        if not pine.is_relative_to(ROOT / 'tradingview/pine'):
            raise ValueError('Pine source must be inside tradingview/pine')
        read_bounded_regular_file(pine, maximum_bytes=1_000_000, label='Pine source')
        from src.research import storage_guard
        if args.write:
            storage_guard.check(.3)
        return tv.make_package(package, write=args.write)
    if args.command == 'ingest':
        operator = read_json(args.operator)
        if not args.fixture and (operator.get('external_processing_authorized') is not True
                                 or not operator.get('authorization_reference')):
            raise ValueError('Authorized export processing needs a documented authorization_reference')
        if operator.get('xlsx'):
            raise ValueError('This bounded CLI accepts CSV only; XLSX inspection is a separate workflow')
        return tv.import_run(Path(args.package), [Path(p) for p in args.exports], operator,
                             record=not args.preview, fixture=args.fixture)
    from src.arca_mcp import tools, research_operator as operator
    if args.command == 'status':
        return {'policy': read_json(ROOT / 'configs/arca_local_agent_v1.json'),
                'research': tools.arca_status(), 'desktop_automation': 'UNSUPPORTED_NOT_AUTHORIZED',
                'broker_execution_enabled': False}
    if args.command == 'history':
        return tools.arca_get_research_history(strategy_prefix=args.prefix, offset=args.offset, limit=50)
    if args.command == 'inspect':
        return operator.arca_operator_inspect(args.job)
    if args.command == 'evaluate':
        return operator.arca_operator_evaluate(args.job)
    if args.command == 'run':
        require_trial_release()  # Before registration or any price-data access.
        request = read_json(args.request)
        if request.get('approved') is not True:
            raise ValueError('The exact trial requires owner approval in its request')
        started = operator.arca_operator_start(**request)
        if started['state'] != 'started':
            return started
        job = started['job_id']
        deadline = time.monotonic() + request.get('max_seconds', tools.DEFAULT_JOB_SECONDS) + 60
        while time.monotonic() < deadline:
            state = operator.arca_operator_inspect(job)
            if state['state'] == 'completed':
                return operator.arca_operator_evaluate(job)
            if state['state'] in operator.FAILED_STATES:
                return state
            time.sleep(1)
        tools.arca_cancel_research_job(job)
        return {'job_id': job, 'state': 'cancellation_requested', 'detail': 'Local wait budget expired; inspect the job for final state'}
    raise ValueError('Unknown command')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('status')
    p = commands.add_parser('prepare'); p.add_argument('request'); p.add_argument('--write', action='store_true')
    p = commands.add_parser('ingest'); p.add_argument('package'); p.add_argument('operator'); p.add_argument('exports', nargs='+')
    p.add_argument('--preview', action='store_true'); p.add_argument('--fixture', action='store_true')
    p = commands.add_parser('history'); p.add_argument('--prefix'); p.add_argument('--offset', type=int, default=0)
    for name in ('inspect', 'evaluate'):
        p = commands.add_parser(name); p.add_argument('job')
    p = commands.add_parser('run'); p.add_argument('request')
    p = commands.add_parser('stream-prepare'); p.add_argument('request')
    p = commands.add_parser('verify-admitted'); p.add_argument('preset', nargs='?', default='TF-CLAUDE-HTF-MNQ-OR_RETEST-5-2R-v2')
    p = commands.add_parser('stream'); p.add_argument('request')
    p.add_argument('--output'); p.add_argument('--seconds', type=int, default=300)
    p = commands.add_parser('stream-fixture'); p.add_argument('--sessions', type=int, default=30)
    p.add_argument('--output'); p.add_argument('--seconds', type=int, default=300)
    args = parser.parse_args(argv)
    if args.command in ('stream', 'stream-fixture', 'verify-admitted'):
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (1800, 1830))
    try:
        result = execute(args)
        print(json.dumps(result, indent=2, default=str))
        if result.get('verification_exit_code'):
            return 1
        return 1 if result.get('state') in ('failed', 'timed_out', 'cancelled', 'start_failed', 'abandoned', 'cancellation_requested') else 0
    except (ValueError, RuntimeError, OSError) as exc:
        from src.utils.log_sanitize import mask_secrets
        print(json.dumps({'status': 'REFUSED', 'detail': mask_secrets(str(exc))}), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
