#!/usr/bin/env python3
"""Check, and optionally release, the lock of a native run that saved its own layout or script. Default is read-only.

    .venv/bin/python scripts/recover_tradingview_saved_job.py JOB_ID
    .venv/bin/python scripts/recover_tradingview_saved_job.py JOB_ID --release

Owner-approved 2026-11-16. For jobs that changed nothing, use scripts/recover_tradingview_lock.py.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.research import tradingview_recovery_saved as recovery  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('job')
    parser.add_argument('--release', action='store_true')
    parser.add_argument('--owner-reopened-editor', action='store_true',
                        help='You reopened your own script in Pine Editor because the job could not restore it')
    args = parser.parse_args()
    o = args.owner_reopened_editor
    result = recovery.release(args.job, owner_reopened_editor=o) if args.release else recovery.assess(args.job, owner_reopened_editor=o)
    for item in result['checks']:
        print(f"{'✅' if item['passed'] else '❌'} {item['check']}: {item['detail']}")
    print('Saved by this job (kept in your TradingView account):', result.get('saved_artifacts') or 'nothing recorded')
    if result.get('released'):
        print('✅ Lock released. Nothing was deleted, closed or edited.')
    elif result['can_release']:
        print('🎯 All checks passed. Run again with --release to release the lock.')
    else:
        print('⚠️ Lock kept. Nothing was changed.')
    return 0 if result['can_release'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
