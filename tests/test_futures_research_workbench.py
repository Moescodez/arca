"""Engineering fixtures only; no synthetic profitability claims."""
import copy
import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from src.app.futures_research_routes import router
from src.backtest import research_workbench as w
from src.backtest import research_execution as e


def request():
    return dict(instrument='MNQ',timeframe=5,htf=60,family='OR_RETEST',exit='2R',dataset=w.DATASET,mode='local_replay')


def test_only_registered_development_presets():
    assert w.config_for(request())['reward_risk']==2
    for key,value in [('dataset','holdout'),('instrument','NQ'),('timeframe',30),('family','C1'),('htf',15),('exit','TRAIL')]:
        body=request();body[key]=value
        with pytest.raises(ValueError):w.config_for(body)


def minute_fixture(days=12):
    rows=[]
    for day in pd.bdate_range('2025-03-17',periods=days):
        for i,t in enumerate(pd.date_range(day.strftime('%Y-%m-%d')+' 09:30',periods=390,freq='min',tz='America/New_York')):
            price=20000+len(rows)*.01
            rows.append(dict(open=price,high=price+1,low=price-1,close=price+.1,volume=100,
                session_end_date=t.strftime('%Y-%m-%d'),selected_contract='MNQM5',roll_event=False,
                bar_start_et=t,bar_start_utc=t.tz_convert('UTC'),instrument='MNQ'))
    return pd.DataFrame(rows)


def test_features_never_see_future_prices():
    m=minute_fixture();cut=m.bar_start_utc.iloc[-120]
    a=w.features(m,5);changed=m.copy();changed.loc[changed.bar_start_utc>=cut,['open','high','low','close']]+=500
    b=w.features(changed,5)
    pd.testing.assert_frame_equal(a[a.bar_end_utc<=cut].reset_index(drop=True),b[b.bar_end_utc<=cut].reset_index(drop=True))
    available=a.structure_available.dropna()
    assert (available<=a.loc[available.index,'bar_start_utc']).all()


def execution_fixture():
    m=minute_fixture(1).iloc[:3].copy()
    m[['open','high','low','close']]=[100,101,99,100]
    s=dict(signal_time=m.bar_start_et.iloc[0].isoformat(),direction=1,stop=98,limit=101,
           session='2025-03-17',contract='MNQM5',volatility_regime='UNKNOWN',atr=1)
    return m,s


def test_stop_before_target_and_adverse_fee_arithmetic():
    m,s=execution_fixture();m.loc[m.index[0],['high','low']]=[110,97]
    trade,reason=e.execute('MNQ',{'id':'test','exit':'2R','reward_risk':2},s,m,1,1,0,-2000,-500)
    assert reason=='FILLED' and trade['exit_reason']=='STOP'
    assert trade['entry']==100.25 and trade['exit']==97.75
    assert trade['net_pnl']==pytest.approx(-6.22)
    assert trade['ambiguous_stop_target']==1


def test_three_r_is_a_distinct_fixed_target():
    m,s=execution_fixture();m.loc[m.index[0],['high','low']]=[108,99]
    trade,_=e.execute('MNQ',{'id':'test','exit':'3R','reward_risk':3},s,m,1,1,0,-2000,-500)
    assert trade['target']==107 and trade['exit_reason']=='TARGET_3R'
    assert trade['net_pnl']==pytest.approx(12.28)


def test_eod_floor_locks_and_touch_breaches():
    account=e.EODLossLimit();account.end_day(500);assert account.floor==-1500
    account.end_day(2500);assert account.floor==0
    account.end_day(1000);assert account.floor==0
    account.observe(0,'now');assert account.status=='BREACHED'


def test_registration_precedes_engine_and_results_reuse(tmp_path,monkeypatch):
    monkeypatch.setattr(w,'OUTPUT',tmp_path)
    monkeypatch.setattr(w,'binding',lambda:{'sha256':'test','evaluation_sessions':['2025-04-14'],'admitted_sessions':['2025-04-14']})
    calls=[]
    def replay(config,info):
        assert len(list(tmp_path.glob('*/registration.json')))==1
        calls.append(1)
        return dict(status='COMPLETED_LOCAL_REPLAY',net_profit=0,trades=[],funded_status='NOT_ESTABLISHED',limitations=[])
    monkeypatch.setattr(w,'local_result',replay)
    a=w.run(request());b=w.run(request())
    assert len(calls)==1 and b['cache_hit'] and a['id']==b['id']
    assert w.saved()[0]['id']==a['id']


def test_http_run_calls_real_service_and_rejects_cross_origin(monkeypatch):
    app=FastAPI();app.include_router(router);client=TestClient(app)
    calls=[]
    monkeypatch.setattr(w,'run',lambda body:calls.append(body) or {'status':'called'})
    assert client.post('/api/futures-research/run',json=request()).status_code==403
    assert client.post('/api/futures-research/run',json=request(),headers={'X-ThesisForge-Request':'1','Origin':'https://elsewhere.example'}).status_code==403
    assert client.post('/api/futures-research/run',json=request(),headers={'X-ThesisForge-Request':'1'}).json()['status']=='called'
    assert len(calls)==1


def test_bound_real_catalog_and_native_arithmetic_without_new_backtests():
    catalog=w.catalog();assert catalog['datasets'][0]['sessions']==179
    result=w.native_result(w.config_for(request()))
    assert result['status']=='REUSED_VERIFIED_NATIVE_RESULT'
    assert result['net_profit']==pytest.approx(-448.38)
    assert result['funded_status']=='NOT_ESTABLISHED'


def test_native_evidence_tampering_fails_closed(monkeypatch):
    original=w.sha
    monkeypatch.setattr(w,'sha',lambda p:'changed' if str(p).endswith('NATIVE_VERIFICATION.json') else original(p))
    with pytest.raises(ValueError,match='Native evidence changed'):
        w.native_result(w.config_for(request()))


def test_rankings_reuse_all_twelve_without_calling_replay(monkeypatch):
    app=FastAPI();app.include_router(router);client=TestClient(app)
    def forbidden(*args):raise AssertionError('No replay allowed on GET')
    monkeypatch.setattr(w,'local_result',forbidden)
    rows=client.get('/api/futures-research/native-rankings').json()
    assert len(rows)==12
    assert rows[0]['net_profit']==250.54
