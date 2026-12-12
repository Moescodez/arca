"""Portable owner snapshots reuse read-only routes and cannot become active research commands."""
import hashlib
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from src.arca_intelligence import portable, server, overview

STAMP = datetime(2026, 11, 13, tzinfo=timezone.utc)


def fixture_views():
    return ({'generated_at': STAMP.isoformat(), 'brief': {'learned': {
        'headline': '<script>danger()</script>', 'explanation': 'FIXTURE saved finding',
        'source_time': '2025-05-05', 'verification': 'VERIFIED', 'evidence_class': 'development'}},
        'status': {'health': {'overall': 'OK', 'checks': 3, 'not_ok': 0, 'secret': 'NEVER_EXPORT_THIS'}},
        'private_path': '/private/secret'},
        {'entries': [{'title': 'FIXTURE result', 'market': 'MNQ', 'evidence_class': 'development',
                      'stats': {'trades': 3, 'net_cents': -20866, 'stress_net_cents': None},
                      'raw_bars': 'NEVER_EXPORT_BARS'}]})


def test_export_is_bounded_escaped_and_explicitly_offline():
    brief, results = fixture_views()
    a = portable.report(brief, results, now=STAMP)
    assert a == portable.report(brief, results, now=STAMP)
    text = a.decode()
    assert '<script>' not in text and '&lt;script&gt;' in text
    assert 'NEVER_EXPORT' not in text and '/private/secret' not in text
    assert '-$208.66' not in text and '$-208.66' in text
    assert '<td>—</td>' in text and 'Offline snapshot' in text
    assert 'new-trial hold remains active' in text and 'default-src' in text
    with pytest.raises(ValueError, match='row budget'):
        portable.report(brief, {'entries': [{}] * 2001}, now=STAMP)
    with pytest.raises(ValueError, match='size budget'):
        portable.report({'brief': {'learned': {'headline': 'x' * 1_000_001}}}, {}, now=STAMP)


def test_options_only_reads_bounded_regular_saved_brief(tmp_path, monkeypatch):
    monkeypatch.setattr(portable, 'ROOT', tmp_path)
    monkeypatch.setattr(portable, 'OPTIONS', tmp_path / 'briefs')
    portable.OPTIONS.mkdir()
    assert portable.options_brief()['available'] is False
    path = portable.OPTIONS / 'WEEKLY_BRIEF_2026-11-16.md'
    path.write_text('FIXTURE no verified contract recommendation')
    result = portable.options_brief()
    assert result['classification'] == 'SAVED_RESEARCH_NOT_LIVE_QUOTES'
    assert result['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
    newer = portable.OPTIONS / 'WEEKLY_BRIEF_2026-11-23.md'
    newer.symlink_to(path)
    with pytest.raises(ValueError):
        portable.options_brief()


def test_remote_download_keeps_auth_and_write_refusals(tmp_path, monkeypatch):
    monkeypatch.setattr(server, 'LOGINS_FILE', tmp_path / 'no-logins')
    monkeypatch.setenv('ARCA_REMOTE_LOGINS', 'owner@example.test')
    brief, results = fixture_views()
    monkeypatch.setattr(overview, 'brief', lambda: brief)
    monkeypatch.setattr(overview, 'results', lambda: results)
    monkeypatch.setattr(portable, 'options_brief', lambda: {'text': '<script>bad()</script>', 'available': True})
    client = TestClient(server.create_app(), base_url='http://127.0.0.1:8711')
    owner = {'Tailscale-User-Login': 'owner@example.test'}
    for path in ('/api/arca/v1/portable-report', '/api/arca/v1/options/brief/view'):
        assert client.get(path).status_code == 403
        assert client.get(path, headers={'Tailscale-User-Login': 'intruder'}).status_code == 403
        assert client.post(path, headers=owner).status_code == 403
        response = client.get(path, headers=owner)
        assert response.status_code == 200
        assert response.headers['cache-control'] == 'no-store'
        assert '<script>' not in response.text
    assert 'attachment' in client.get('/api/arca/v1/portable-report', headers=owner).headers['content-disposition']
