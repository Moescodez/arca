#!/usr/bin/env python3
"""Check, and optionally release, a stale TradingView checkpoint. Default is read-only.

    .venv/bin/python scripts/recover_tradingview_lock.py JOB_ID
    .venv/bin/python scripts/recover_tradingview_lock.py JOB_ID --release
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.research import tradingview_recovery as recovery  # noqa: E402


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('job')
    parser.add_argument('--release', action='store_true')
    args = parser.parse_args()
    result = recovery.release(args.job) if args.release else recovery.assess(args.job)
    for item in result['checks']:
        print(f"{'✅' if item['passed'] else '❌'} {item['check']}: {item['detail']}")
    if result.get('released'):
        print('✅ Lock released. No window, layout or Pine script was changed.')
    elif result['can_release']:
        print('🎯 All checks passed. Run again with --release to release the lock.')
    else:
        print('⚠️ Lock kept. Nothing was changed.')
    return 0 if result['can_release'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
