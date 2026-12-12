"""Synthetic end-to-end reservation/restart drill. No market data or accounts."""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.paper_execution.kernel import Intent, RiskPolicy, PaperKernel, net_pnl_cents


def main():
    with tempfile.TemporaryDirectory(prefix='arca-offline-paper-') as directory:
        path = Path(directory) / 'paper.sqlite'
        kernel = PaperKernel(path)
        intent = Intent('synthetic-1', 'SYNTH-MGC', 1, 30000, 29990, 30020, 1000, 1001)
        policy = RiskPolicy('SYNTH-MGC', 100, 192, 2, 5000, 10, max_adverse_gap_ticks=0)
        quantities = {}
        for account in ('fixture-a', 'fixture-b'):
            kernel.add_account(account)
            assert kernel.reconcile(account, [])
            quantities[account] = kernel.reserve(account, intent, policy, now_ms=1002,
                snapshot_ms=1002, equity_cents=10000, floor_cents=0)
        snapshot = kernel.snapshot('fixture-a')
        kernel.close()
        kernel = PaperKernel(path)
        assert kernel.reconcile('fixture-a', snapshot)
        kernel.transition('fixture-a', 'synthetic-1', 'RESERVED', 'OPEN')
        kernel.transition('fixture-a', 'synthetic-1', 'OPEN', 'CLOSED')
        kernel.halt('fixture-b')
        assert len(kernel.snapshot('fixture-b')) == 1
        kernel.close()
        print(json.dumps({'mode': 'SYNTHETIC_OFFLINE_ONLY', 'quantities': quantities,
            'fixture_a_net_cents': net_pnl_cents(intent, 30020, quantities['fixture-a'], policy),
            'restart_reconciled': True, 'halt_preserved_pending_exposure': True,
            'broker_connected': False}, indent=2))


if __name__ == '__main__':
    main()
