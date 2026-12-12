from dataclasses import replace

import pytest

from src.paper_execution.kernel import Intent, RiskPolicy, PaperKernel, net_pnl_cents

I = Intent('signal-1', 'SYNTH-MGC', 1, 30000, 29990, 30020, 1000, 1001)
P = RiskPolicy('SYNTH-MGC', 100, 192, 2, 5000, 10, max_adverse_gap_ticks=0)


def reserve(k, account='a', intent=I, policy=P, **kw):
    args = dict(now_ms=1002, snapshot_ms=1002, equity_cents=10000, floor_cents=0)
    return k.reserve(account, intent, policy, **(args | kw))


@pytest.fixture
def kernel(tmp_path):
    k = PaperKernel(tmp_path / 'paper.sqlite')
    k.add_account('a')
    assert k.reconcile('a', [])
    yield k
    k.close()


def test_costed_sizing_and_lifecycle(kernel):
    # $13.92 risk each: 3 contracts cost $41.76; four exceed $50.
    assert reserve(kernel) == 3
    assert reserve(kernel) == 3
    assert len(kernel.snapshot('a')) == 1
    kernel.transition('a', I.signal_id, 'RESERVED', 'OPEN')
    with pytest.raises(ValueError, match='state mismatch'):
        kernel.transition('a', I.signal_id, 'RESERVED', 'OPEN')
    with pytest.raises(ValueError, match='active exposure'):
        reserve(kernel, intent=replace(I, signal_id='second'))
    kernel.transition('a', I.signal_id, 'OPEN', 'CLOSED')
    assert net_pnl_cents(I, 30020, 3, P) == 5424
    assert net_pnl_cents(I, 29988, 3, P) == -4176
    assert kernel.snapshot('a') == []
    # Retry after close returns old receipt, never reopens.
    assert reserve(kernel) == 3
    assert kernel.snapshot('a') == []


@pytest.mark.parametrize('side', [-1, 1])
@pytest.mark.parametrize('reward_ticks', [15, 20, 25, 30])
def test_configurable_brackets_and_symmetric_costs(side, reward_ticks):
    intent = replace(I, side=side, stop_ticks=30000-side*10, target_ticks=30000+side*reward_ticks)
    assert net_pnl_cents(intent, intent.target_ticks, 2, P) == 2*(reward_ticks*100-192)


@pytest.mark.parametrize('changes', [dict(observed_ms=1003), dict(decision_ms=999),
    dict(entry_ticks=float('nan')), dict(side=True), dict(stop_ticks=30000)])
def test_bad_or_noncausal_intents(kernel, changes):
    with pytest.raises(ValueError):
        reserve(kernel, intent=replace(I, **changes))
    assert kernel.snapshot('a') == []


@pytest.mark.parametrize('kw', [dict(now_ms=3000), dict(snapshot_ms=1003),
    dict(snapshot_ms=0), dict(equity_cents=float('nan')), dict(equity_cents=1392)])
def test_staleness_numeric_and_inclusive_floor(kernel, kw):
    with pytest.raises(ValueError):
        reserve(kernel, **kw)
    assert kernel.snapshot('a') == []


def test_one_cent_buffer(kernel):
    assert reserve(kernel, equity_cents=1393) == 1


def test_account_isolation_and_idempotency_conflict(kernel):
    assert reserve(kernel) == 3
    with pytest.raises(ValueError, match='idempotency conflict'):
        reserve(kernel, intent=replace(I, target_ticks=30030))
    kernel.add_account('b')
    assert kernel.reconcile('b', [])
    assert reserve(kernel, account='b', policy=replace(P, budget_cents=1500)) == 1
    kernel.halt('a')
    assert len(kernel.snapshot('a')) == 1  # Halt is not a claimed flatten.
    assert len(kernel.snapshot('b')) == 1


def test_restart_and_reconciliation_are_fail_closed(tmp_path):
    path = tmp_path / 'paper.sqlite'
    k = PaperKernel(path)
    k.add_account('a')
    k.reconcile('a', [])
    reserve(k)
    expected = k.snapshot('a')
    k.close()
    k = PaperKernel(path)
    with pytest.raises(ValueError, match='paused'):
        k.transition('a', I.signal_id, 'RESERVED', 'OPEN')
    assert k.reconcile('a', expected)
    k.transition('a', I.signal_id, 'RESERVED', 'OPEN')
    assert not k.reconcile('a', [])
    assert not k.reconcile('a', k.snapshot('a'))  # Mismatch latches halt.
    k.transition('a', I.signal_id, 'OPEN', 'CLOSED')
    with pytest.raises(ValueError, match='halted'):
        reserve(k, intent=replace(I, signal_id='second'))
    k.close()


def test_policy_invalid_values(kernel):
    for field in ('tick_value_cents', 'round_trip_fee_cents', 'stop_slippage_ticks',
                  'budget_cents', 'max_contracts', 'max_age_ms', 'max_adverse_gap_ticks'):
        for value in (True, float('inf'), -1):
            with pytest.raises(ValueError):
                reserve(kernel, policy=replace(P, **{field: value}))


def test_competing_connections_cannot_double_reserve(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    barrier = Barrier(2)
    path = tmp_path / 'concurrent.sqlite'
    init = PaperKernel(path)
    init.add_account('a')
    init.close()

    def worker(signal):
        k = PaperKernel(path)
        barrier.wait(timeout=5)
        k.reconcile('a', [])
        barrier.wait(timeout=5)
        try:
            return reserve(k, intent=replace(I, signal_id=signal))
        except ValueError as exc:
            return str(exc)
        finally:
            k.close()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, ['one', 'two']))
    assert sum(isinstance(r, int) for r in results) == 1
    assert 'active exposure exists' in results


def test_unknown_accounts_fail_loudly(kernel):
    # K-1: halting a misspelled ID must raise instead of silently doing nothing; the real account is unchanged.
    with pytest.raises(ValueError, match='unknown account'):
        kernel.halt('typo-account')
    assert kernel.db.execute("SELECT ready, halted FROM accounts WHERE id='a'").fetchone() == (1, 0)
    # K-3: reserve and transition name the real cause instead of "paused or halted".
    with pytest.raises(ValueError, match='unknown account'):
        reserve(kernel, account='ghost')
    with pytest.raises(ValueError, match='unknown account'):
        kernel.transition('ghost', I.signal_id, 'RESERVED', 'OPEN')
    kernel.halt('a')
    assert kernel.db.execute("SELECT ready, halted FROM accounts WHERE id='a'").fetchone() == (0, 1)
    with pytest.raises(ValueError, match='paused or halted'):
        reserve(kernel)


def test_gap_risk_must_be_stated_and_bounds_the_worst_loss(kernel):
    # K-2: sizing used to cover only the stop plus slippage; a gap beyond that breached the protected floor.
    with pytest.raises(ValueError, match='max_adverse_gap_ticks'):
        reserve(kernel, policy=RiskPolicy('SYNTH-MGC', 100, 192, 2, 5000, 10))
    gapped = replace(P, max_adverse_gap_ticks=8)
    quantity = reserve(kernel, policy=gapped, equity_cents=10000, floor_cents=5001)
    assert quantity == 2                                       # (10 + 2 + 8) * 100 + 192 = 2,192c a contract
    worst_loss = quantity * ((10 + 2 + 8) * 100 + 192)
    assert 10000 - worst_loss > 5001                           # still strictly above the floor after the gap
