"""Release a stale TradingView checkpoint only when every check is proven.

The operator's own restore refuses once TradingView has restarted, so a job
interrupted before a restart can never clear itself. This never closes a window,
opens a layout, edits Pine or reruns research. It only inspects, then archives
the checkpoint. Any failed or unknown check keeps the lock in place.
"""
import json
import time

from src.research import tradingview_desktop as observer
from src.research import tradingview_workflow as native


def window_titles(result):
    return [n.get('AXTitle') for n in result.get('nodes', []) if n.get('AXRole') == 'AXWindow']


def assess(identity, observed=None):
    """Return every check and its evidence. Read-only."""
    if not identity.isalnum() or len(identity) > 40:
        raise ValueError('Invalid job identity')
    folder = native.HOME/identity
    observed = observer.invoke('observe') if observed is None else observed
    checks = []

    def check(name, passed, detail):
        checks.append({'check': name, 'passed': bool(passed), 'detail': detail})

    saved = folder/'original-session.json'
    state = json.loads(native.STATE.read_text()) if native.STATE.exists() else None
    original = json.loads(saved.read_text()) if saved.exists() else None
    check('checkpoint_owned_by_job', state is not None and state == original, 'Live checkpoint must equal this job\'s saved copy')
    steps = json.loads((folder/'steps.json').read_text()) if (folder/'steps.json').exists() else None
    operations = [s['operation'] for s in steps] if steps is not None else None
    # A job that reached the layout or Pine steps may have changes this cannot prove restored.
    check('job_changed_nothing_saved', operations == ['disposable_window', 'restore_workspace'] and not (folder/'prior-editor.json').exists(),
          f'Recorded operations: {operations}')
    pid = observed.get('pid')
    running = bool(observed.get('running')) and isinstance(pid, int)
    check('tradingview_observed', running, f'Observed process {pid}' if running else
          observed.get('error') or 'TradingView is not running. Open it, then check again')
    check('tradingview_restarted', isinstance(pid, int) and state is not None and pid != state.get('pid'),
          f'Checkpoint process {state.get("pid") if state else None}, current process {pid}')
    titles = window_titles(observed)
    expected = sorted(state['original_titles']) if state else None
    check('original_windows_present', expected is not None and sorted(titles) == expected,
          f'Expected exactly {expected}; observed {titles}')
    return {'job': identity, 'checks': checks, 'can_release': all(c['passed'] for c in checks), 'observed_titles': titles}


def release(identity, observed=None):
    """Archive the checkpoint after a passing assessment. Never deletes evidence."""
    report = assess(identity, observed)
    if not report['can_release']:
        return {**report, 'released': False}
    target = native.STATE.with_name(f'restored-workflow-{identity}-stale-release.json')
    if target.exists():
        raise ValueError('Release receipt already exists')
    folder = native.HOME/identity
    receipt = {**report, 'released': True, 'released_at': time.time(), 'research_rerun': False,
               'workspace_modified': False, 'job_outcome_unchanged': True, 'autonomous_native_success': False}
    native.w.write(folder/'lock-release.json', receipt)
    (folder/'lock-release.sha256').write_text(native.w.sha(folder/'lock-release.json'))
    native.STATE.rename(target)
    with (native.HOME/'engineering-interventions.jsonl').open('a') as log:
        log.write(json.dumps({'at': receipt['released_at'], 'job': identity, 'action': 'Owner reopened the original layout; stale checkpoint archived after all checks passed',
                              'kind': 'stale_lock_release'})+'\n')
    return receipt
