"""A stale TradingView checkpoint is released only when every check is proven."""
import json

import pytest

from src.research import tradingview_recovery as recovery
from src.research import tradingview_workflow as native

TITLE = 'MNQ1! / Original layout'
JOB = 'abc123'


def observed(pid=200, titles=(TITLE,)):
    return {'running': True, 'pid': pid, 'nodes': [{'AXRole': 'AXApplication', 'AXTitle': 'TradingView'}]
            + [{'AXRole': 'AXWindow', 'AXTitle': t} for t in titles]}


@pytest.fixture
def stale(tmp_path, monkeypatch):
    monkeypatch.setattr(native, 'HOME', tmp_path/'workflow')
    monkeypatch.setattr(native, 'STATE', tmp_path/'session.json')
    state = {'created': 'then', 'original_titles': [TITLE], 'pid': 100}
    native.STATE.write_text(json.dumps(state))
    folder = native.HOME/JOB
    folder.mkdir(parents=True)
    (folder/'original-session.json').write_text(json.dumps(state))
    (folder/'steps.json').write_text(json.dumps([{'operation': 'disposable_window'}, {'operation': 'restore_workspace'}]))
    return folder


def failed(report):
    return {c['check'] for c in report['checks'] if not c['passed']}


def test_all_checks_pass_then_release_archives_and_keeps_evidence(stale):
    assert recovery.assess(JOB, observed())['can_release']
    assert native.STATE.exists()
    result = recovery.release(JOB, observed())
    assert result['released'] and result['autonomous_native_success'] is False and result['research_rerun'] is False
    assert not native.STATE.exists()
    assert native.STATE.with_name(f'restored-workflow-{JOB}-stale-release.json').exists()
    assert (stale/'lock-release.json').exists() and (stale/'original-session.json').exists()
    assert 'stale_lock_release' in (native.HOME/'engineering-interventions.jsonl').read_text()


@pytest.mark.parametrize('seen,expected', [
    (observed(titles=('Something else',)), 'original_windows_present'),
    (observed(titles=(TITLE, 'MNQ1! / ThesisIQ Research abc')), 'original_windows_present'),
    (observed(titles=()), 'original_windows_present'),
    (observed(pid=100), 'tradingview_restarted'),
    ({'error': 'Desktop helper failed', 'nodes': []}, 'tradingview_observed'),
])
def test_lock_is_kept_when_workspace_is_not_proven(stale, seen, expected):
    result = recovery.release(JOB, seen)
    assert result['released'] is False and expected in failed(result)
    assert native.STATE.exists() and not (stale/'lock-release.json').exists()


def test_lock_is_kept_if_the_job_reached_pine_or_layout_steps(stale):
    (stale/'prior-editor.json').write_text('{}')
    assert 'job_changed_nothing_saved' in failed(recovery.assess(JOB, observed()))
    (stale/'prior-editor.json').unlink()
    (stale/'steps.json').write_text(json.dumps([{'operation': 'disposable_window'}, {'operation': 'open_research_layout'}]))
    assert 'job_changed_nothing_saved' in failed(recovery.assess(JOB, observed()))


def test_lock_is_kept_for_a_checkpoint_owned_by_another_job(stale):
    native.STATE.write_text(json.dumps({'original_titles': [TITLE], 'pid': 100, 'created': 'other'}))
    assert 'checkpoint_owned_by_job' in failed(recovery.assess(JOB, observed()))


def test_invalid_identity_rejected(stale):
    with pytest.raises(ValueError):
        recovery.assess('../evil', observed())
