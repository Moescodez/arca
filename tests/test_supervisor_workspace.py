"""Saved supervisor review, without providers or automatic repair execution."""
import json
import base64
from unittest.mock import patch
from fastapi.testclient import TestClient
from src.supervisor import workspace_service as service


def test_repair_attempts_are_not_improvements():
    cycle = {'actions_taken': [{}, {}], 'pre_scan_gap_total': 14, 'post_scan_gap_total': 14}
    assert service.cycle_outcome(cycle)['status'] == 'no_improvement'
    assert service.cycle_outcome(cycle)['net_gaps_resolved'] == 0
    assert service.cycle_outcome({**cycle, 'post_scan_gap_total': 12})['status'] == 'improved'
    assert service.cycle_outcome({**cycle, 'dry_run': True})['status'] == 'dry_run'
    assert service.cycle_outcome({'actions_taken': [{}]})['status'] == 'unverified'


def test_review_persists_and_rejects_overlap(tmp_path, monkeypatch):
    monkeypatch.setattr(service, 'ROOT', tmp_path)
    monkeypatch.setattr(service, 'REVIEW_PATH', tmp_path / 'review.json')
    result = service.run_review()
    assert result['status'] == 'no_data'
    assert json.loads(service.REVIEW_PATH.read_text()) == result
    service._review_lock.acquire()
    try:
        import pytest
        with pytest.raises(RuntimeError):
            service.run_review()
    finally:
        service._review_lock.release()


def test_read_plan_does_not_persist():
    from src.supervisor.supervisor_plan import build_action_plan
    with patch('src.supervisor.supervisor_plan.save_action_queue') as save, patch('src.supervisor.supervisor_plan.append_decision_log') as log:
        plan = build_action_plan({'next_recommended_action': {'command': 'test', 'action': 'Review'}}, persist=False)
        assert plan['do_now'][0]['action'] == 'Review'
        save.assert_not_called()
        log.assert_not_called()


def test_supervisor_routes_are_guarded_and_offline(tmp_path, monkeypatch):
    from src.webhook_server import app
    monkeypatch.setenv('THESIQ_AUTH_ENABLED', 'false')
    monkeypatch.setenv('THESIQ_APP_PASSWORD', 'supervisor-test-password')
    monkeypatch.setattr(service, 'REVIEW_PATH', tmp_path / 'review.json')
    class UnexpectedNetwork(BaseException): pass
    def deny(*a, **k): raise UnexpectedNetwork()
    with patch('requests.sessions.Session.request', deny), patch('curl_cffi.requests.Session.request', deny):
        client = TestClient(app)
        assert client.post('/api/research/supervisor/review').status_code == 401
        token = base64.b64encode(b'operator:supervisor-test-password').decode()
        response = client.post('/api/research/supervisor/review', headers={
            'X-Workspace-Request': '1', 'Authorization': f'Basic {token}'})
        assert response.status_code == 200
        assert response.json()['mode'] == 'rules_only'
        before = service.REVIEW_PATH.read_bytes()
        page = client.get('/research?tab=supervisor')
        assert page.status_code == 200
        assert 'Review saved evidence' in page.text
        assert 'Net gaps resolved' in page.text
        assert service.REVIEW_PATH.read_bytes() == before
        payload = client.get('/api/research/supervisor').json()
        assert payload['action_plan']['do_next']
        assert payload['review']['generated_at']


def test_stale_and_unknown_dates():
    assert service.freshness('2020-01-01T00:00:00+00:00') == 'stale'
    assert service.freshness(None) == 'unknown'


def test_stock_audit_does_not_require_etf_holdings(monkeypatch):
    from src.supervisor import bob_audit
    monkeypatch.setattr(bob_audit, '_load_ticker_artifacts', lambda ticker: ({'instrument_type': 'STOCK'}, {'technical': {}}))
    missing, _ = bob_audit._collect_gaps('PLTR')
    assert not any(field.startswith('holdings.') for field in missing)
