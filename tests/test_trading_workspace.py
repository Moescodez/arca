"""Offline checks for the connected research and paper-planning workflow."""
import json
import base64
from datetime import date, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.app import workspace_routes as routes
from src.app.trading_workspace import WorkspaceStore, load_bars, research, technicals
from src.research.workspace_analysis import daily_breakout_experiment, parse_form4


def bars(count=25):
    return [{"date": (date(2026, 1, 1)+timedelta(days=i)).isoformat(), "open": 100., "high": 101., "low": 99., "close": 100., "volume": 100.} for i in range(count)]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("THESIQ_APP_PASSWORD", "workspace-test-password")
    monkeypatch.setattr(routes, "ROOT", tmp_path)
    monkeypatch.setattr(routes, "store", WorkspaceStore(tmp_path / "local.sqlite"))
    (tmp_path / "data/research/companies").mkdir(parents=True)
    app = FastAPI()
    app.include_router(routes.router)
    token = base64.b64encode(b"operator:workspace-test-password").decode()
    return TestClient(app, headers={"X-Workspace-Request": "1", "Authorization": f"Basic {token}"})


def test_persistent_watchlist_and_validated_plan_lifecycle(client):
    assert client.post('/api/workspace/watchlist', json={"ticker":"amd"}).status_code == 200
    client.post('/api/workspace/watchlist', json={"ticker":"AMD"})
    assert len(client.get('/api/workspace/state').json()['watchlist']) == 1
    body = {"ticker":"AMD", "thesis":"Research scenario", "entry":100, "stop":95, "target":110, "risk_budget":100}
    response = client.post('/api/workspace/plans', json=body)
    assert response.status_code == 200
    result = response.json()
    assert result['hypothetical_shares'] == 20
    assert result['reward_risk'] == 2
    assert result['evidence']['status'] == 'missing'
    bad = client.post('/api/workspace/plans', json={**body, "stop":110})
    assert bad.status_code == 422
    assert client.post('/api/workspace/plans', json={**body, "status":"closed"}).status_code == 422
    assert client.post('/api/workspace/plans', json={**body, "thesis":"   "}).status_code == 422
    assert client.post('/api/workspace/plans', json={**body, "exit_price":110}).status_code == 422
    closed = client.post('/api/workspace/plans', json={**body,"id":result['id'],"status":"closed","exit_price":110}).json()
    assert closed['realized_r'] == 2
    assert closed['evidence'] == result['evidence']
    assert len(client.get('/api/workspace/state').json()['plans']) == 1
    assert closed['initial_scenario']['entry'] == 100
    assert client.post('/api/workspace/plans', json={**body, "id":result['id'], "ticker":"QQQ"}).status_code == 422


def test_same_origin_guard_and_ticker_validation(client):
    assert client.post('/api/workspace/watchlist',json={"ticker":"AMD"},headers={"X-Workspace-Request":""}).status_code == 403
    assert client.post('/api/workspace/watchlist',json={"ticker":"AMD"},headers={"sec-fetch-site":"cross-site"}).status_code == 403
    assert client.post('/api/workspace/watchlist',json={"ticker":"../x"}).status_code == 422
    assert client.post('/api/workspace/watchlist',json={"ticker":"AMD"},headers={"Origin":"https://other.example"}).status_code == 403
    assert client.post('/api/workspace/watchlist',json={"ticker":"AMD"},headers={"Origin":"http://testserver"}).status_code == 200


def test_alert_missing_data_never_matches(client):
    client.post('/api/workspace/alerts',json={"ticker":"AMD","field":"close","operator":"above","threshold":1})
    result = client.post('/api/workspace/alerts/evaluate').json()['results'][0]
    assert result['matched'] is None
    assert result['data_status'] == 'missing'


def test_export_includes_all_saved_collections(client):
    client.post('/api/workspace/watchlist', json={"ticker": "AMD"})
    client.post('/api/workspace/alerts', json={"ticker": "AMD", "field": "close", "operator": "above", "threshold": 100})
    response = client.get('/api/workspace/export')
    assert response.status_code == 200
    assert 'attachment' in response.headers['content-disposition']
    assert response.headers['cache-control'] == 'no-store'
    assert response.json()['watchlist'][0]['ticker'] == 'AMD'
    assert response.json()['alerts'][0]['ticker'] == 'AMD'
    assert all(k in response.json() for k in ('plans', 'filings', 'schema_version', 'exported_at'))


def test_volume_baseline_excludes_current_bar():
    data=bars(21)
    data[-1]['volume']=1000
    assert technicals(data)['rvol'] == 10
    assert technicals(data[:20])['rvol'] is None
    assert technicals(data)['resistance'] == 101


def test_cache_read_drops_future_and_invalid_bars_without_writes(tmp_path):
    path=tmp_path/'data/cache/ohlcv/AMD_2y_1d.csv'
    path.parent.mkdir(parents=True)
    path.write_text('Date,Open,High,Low,Close,Volume\n2026-01-01,100,105,99,102,10\n2026-01-02,100,105,99,NaN,10\n2026-12-01,100,105,99,102,10\n')
    before=path.read_bytes()
    rows,source=load_bars(tmp_path,'AMD',date(2026,1,3))
    assert len(rows)==1
    assert source['as_of']=='2026-01-01'
    assert path.read_bytes()==before
    assert len(source['sha256'])==64


def test_research_withholds_invented_calendar_and_private_journal(tmp_path):
    folder=tmp_path/'data/research/companies/QQQ'
    folder.mkdir(parents=True)
    (folder/'analyst_evaluations.json').write_text(json.dumps({'catalyst':{'upcoming_events':[{'event':'FAKE FOMC'}]},'final_thesis':{'narrative':'FAKE FOMC'}}))
    (folder/'journal.json').write_text('{"private":"PRIVATE_NOTE"}')
    payload=json.dumps(research('QQQ',tmp_path,date(2026,1,3)))
    assert 'FAKE FOMC' not in payload
    assert 'PRIVATE_NOTE' not in payload


def test_backtest_enters_next_open_and_conservatively_stops():
    data=bars(24)
    data[20].update(close=103,high=104,volume=200)
    data[21].update(open=110,high=125,low=100,close=110)
    result=daily_breakout_experiment(data,cost_bps=0)
    trade=result['trades'][0]
    assert trade['entry_date']==data[21]['date']
    assert trade['entry']==110
    assert trade['reason']=='stop'
    assert trade['exit']==pytest.approx(104.5)
    assert result['total_return_pct']==pytest.approx(-5)


def test_backtest_gaps_and_costs():
    data=bars(24)
    data[20].update(close=103,high=104,volume=200)
    data[21].update(open=110,high=111,low=109,close=110)
    data[22].update(open=90,high=92,low=89,close=91)
    result=daily_breakout_experiment(data,cost_bps=10)
    assert result['trades'][0]['reason']=='gap_stop'
    assert result['trades'][0]['entry']==pytest.approx(110.11)
    assert result['trades'][0]['exit']==pytest.approx(89.91)


def test_target_gap_is_resolved_before_later_intraday_stop():
    data=bars(24)
    data[20].update(close=103,high=104,volume=200)
    data[21].update(open=110,high=111,low=109,close=110)
    data[22].update(open=125,high=130,low=90,close=100)
    trade=daily_breakout_experiment(data,cost_bps=0)['trades'][0]
    assert trade['reason']=='target_conservative_gap'
    assert trade['exit']==pytest.approx(121)


def test_form4_codes_and_xml_security():
    url='https://www.sec.gov/Archives/edgar/data/1/filing.xml'
    xml='''<ownershipDocument><documentType>4</documentType><issuer><issuerTradingSymbol>AMD</issuerTradingSymbol></issuer><nonDerivativeTable><nonDerivativeTransaction><transactionCoding><transactionCode>A</transactionCode></transactionCoding><transactionAmounts><transactionShares><value>100</value></transactionShares></transactionAmounts></nonDerivativeTransaction></nonDerivativeTable></ownershipDocument>'''
    result=parse_form4(xml,url)
    assert result['transactions'][0]['description']=='Grant or award'
    assert result['transactions'][0]['price'] is None
    with pytest.raises(ValueError):
        parse_form4('<!DOCTYPE x>'+xml,url)
    with pytest.raises(ValueError):
        parse_form4(xml,'https://evil.example/Archives/edgar/data/1')


def test_workspace_gets_never_contact_providers(monkeypatch):
    import requests
    import curl_cffi.requests
    from src.webhook_server import app
    calls = []
    def forbidden(*args,**kwargs):
        calls.append(True)
        raise AssertionError('Unexpected live provider call')
    monkeypatch.setattr(requests.sessions.Session,'request',forbidden)
    monkeypatch.setattr(curl_cffi.requests.Session,'request',forbidden)
    monkeypatch.setenv('THESIQ_AUTH_ENABLED','false')
    client=TestClient(app)
    for path in ['/research','/research/workspace','/api/workspace/markets','/api/workspace/research/QQQ','/api/workspace/research/AMD','/api/workspace/improvement-steward']:
        assert client.get(path).status_code==200
    assert not calls


def test_legacy_page_reads_use_saved_research(monkeypatch):
    from src.app.research_dashboard import build_research_board_payload, build_ticker_detail_payload
    from src.research.edge_dashboard import build_edge_workflow_ui_payload
    import requests
    import curl_cffi.requests
    # Bypass broad provider retry handlers so a regression fails immediately.
    class UnexpectedNetwork(BaseException):
        pass
    def forbidden(*args, **kwargs):
        raise UnexpectedNetwork('Page read attempted a provider request')
    monkeypatch.setattr(requests.sessions.Session, 'request', forbidden)
    monkeypatch.setattr(curl_cffi.requests.Session, 'request', forbidden)
    assert isinstance(build_research_board_payload(), dict)
    assert isinstance(build_ticker_detail_payload('AMD', cached_only=True), dict)
    assert isinstance(build_edge_workflow_ui_payload(cached_only=True), dict)


def test_default_page_is_connected_workspace(monkeypatch):
    from src.webhook_server import app
    monkeypatch.setenv('THESIQ_AUTH_ENABLED', 'false')
    client = TestClient(app)
    for path in ('/research', '/research/workspace'):
        page = client.get(path)
        assert page.status_code == 200
        assert 'workspace.js' in page.text
        assert 'plan-form' in page.text
        assert 'filing-form' in page.text


def test_agents_panel_loads_nexus_improvement_steward(monkeypatch):
    from src.webhook_server import app

    monkeypatch.setenv('THESIQ_AUTH_ENABLED', 'false')
    client = TestClient(app)
    page = client.get('/research/workspace?ticker=QQQ#agents')
    script = client.get('/static/workspace.js')
    asset = client.get('/static/nexus-improvement-steward.png')
    report = client.get('/api/workspace/improvement-steward')

    assert page.status_code == script.status_code == asset.status_code == report.status_code == 200
    assert 'nexus-steward-1' in page.text
    assert 'NEXUS / CONTINUOUS IMPROVEMENT STEWARD' in script.text
    assert 'Actual activity is represented only by the dated saved report' in script.text
    assert report.json()['bot']['name'] == 'NEXUS'
    assert report.json()['execution_receipt']['order_actions'] == 0
