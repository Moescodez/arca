"""Controller lifecycle fixtures; never evidence of strategy performance."""
import json
import time
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from src.research import experiment_registry, futures_controller as c
from src.app.futures_research_routes import router, ObjectiveRequest
from src.backtest import research_workbench as w

@pytest.fixture
def isolated(tmp_path,monkeypatch):
    if not (w.STUDY/'STRATEGY_SPECIFICATIONS.md').exists():
        pytest.skip('frozen MNQ HTF study spec not present (reports/ is gitignored)')
    monkeypatch.setattr(c,'HOME',tmp_path/'controller')
    monkeypatch.setattr(experiment_registry,'PATH',tmp_path/'registry.jsonl')
    monkeypatch.setattr(w,'binding',lambda:{'sha256':'fixture','snapshot':'fixture'})
    return ObjectiveRequest(objective='Review MNQ registered development evidence',approved=True).model_dump()

def test_approval_and_scope(isolated):
    with pytest.raises(ValueError):c.submit({**isolated,'approved':False})
    with pytest.raises(ValueError):c.submit({**isolated,'objective':'Trade crypto'})
    assert c.jobs()==[]

def test_registration_before_execution_and_no_fishing(isolated):
    a=c.submit(isolated);b=c.submit(isolated)
    assert a['experiments'][0]['fingerprint']!=b['experiments'][0]['fingerprint']
    assert (c.HOME/a['id']/'registration.sha256').exists()
    assert a['state']=='waiting' and a['cursor']==0
    assert a['api_spend_usd']==0 and not a['broker_execution_enabled']

def test_pause_resume_cancel_persistent(isolated):
    job=c.submit(isolated);identity=job['id']
    assert c.control(identity,'pause')['state']=='paused'
    assert c.get(identity)['state']=='paused'
    assert c.control(identity,'resume')['state']=='waiting'
    assert c.control(identity,'cancel')['state']=='cancelled'
    with pytest.raises(ValueError):c.control(identity,'resume')

def test_scheduled_job_not_executed_early(isolated,monkeypatch):
    job=c.submit({**isolated,'delay_minutes':60})
    monkeypatch.setattr(c.subprocess,'Popen',lambda *a,**k:pytest.fail('Must not launch'))
    c.tick();assert c.get(job['id'])['state']=='waiting'

def test_budget_blocks_before_spawn(isolated,monkeypatch):
    job=c.submit(isolated);job['elapsed_seconds']=job['budget']['max_seconds']
    with c.connect() as db:c.save(db,job)
    monkeypatch.setattr(c.subprocess,'Popen',lambda *a,**k:pytest.fail('Budget exhausted'))
    c.tick();assert c.get(job['id'])['state']=='blocked'

def test_tampered_registration_rejected(isolated):
    job=c.submit(isolated);(c.HOME/job['id']/'registration.json').write_text('{}')
    with pytest.raises(ValueError,match='integrity'):c.execute(job['id'],0)

def test_api_limits_and_origin(isolated):
    app=FastAPI();app.include_router(router);client=TestClient(app)
    assert client.post('/api/futures-research/controller',json={**isolated,'max_experiments':13}).status_code==422
    assert client.post('/api/futures-research/controller',json={**isolated,'api_budget_usd':1}).status_code==422
    assert client.post('/api/futures-research/controller',json=isolated,headers={'origin':'https://evil.example'}).status_code==403

def test_failed_job_cannot_resume_gate(isolated):
    job=c.submit(isolated);job['state']='failed'
    with c.connect() as db:c.save(db,job)
    with pytest.raises(ValueError):c.control(job['id'],'resume')

class ProcessFixture:
    returncode=0
    pid=12345
    def poll(self):return 0
    def kill(self):pass
    def wait(self,**kw):return 0

def test_completed_checkpoint_and_report(isolated,monkeypatch):
    job=c.submit(isolated);folder=c.HOME/job['id'];card={'net_profit':0,'fixture_only':True}
    w.write(folder/'card-0.json',card);(folder/'card-0.sha256').write_text(w.sha(folder/'card-0.json'))
    monkeypatch.setattr(c.subprocess,'Popen',lambda *a,**k:ProcessFixture())
    c.tick();saved=c.get(job['id'])
    assert saved['state']=='completed' and saved['cursor']==1
    assert w.read(folder/'report.json')['experiments'][0]['card']['fixture_only']

def test_failure_does_not_advance_or_invent_result(isolated,monkeypatch):
    job=c.submit(isolated)
    class Bad(ProcessFixture):
        returncode=1
    monkeypatch.setattr(c.subprocess,'Popen',lambda *a,**k:Bad())
    c.tick();saved=c.get(job['id'])
    assert saved['state']=='failed' and saved['cursor']==0
    assert 'card' not in saved['experiments'][0]

def test_pause_during_worker_preserves_checkpoint(isolated,monkeypatch):
    job=c.submit(isolated)
    class Running(ProcessFixture):
        stopped=False
        def poll(self):return 0 if self.stopped else None
        def terminate(self):self.stopped=True
    process=Running()
    def spawn(*a,**kw):
        c.control(job['id'],'pause');return process
    monkeypatch.setattr(c.subprocess,'Popen',spawn)
    c.tick();saved=c.get(job['id'])
    assert saved['state']=='paused' and saved['cursor']==0 and process.stopped

def test_restart_recovers_with_conservative_budget_charge(isolated):
    job=c.submit(isolated);job['state']='running';job['started_at']=time.time()-8
    with c.connect() as db:c.save(db,job)
    c.STOP.set()
    try:c.loop()
    finally:c.STOP.clear()
    saved=c.get(job['id'])
    assert saved['state']=='waiting' and saved['elapsed_seconds']>=8
    assert saved['cursor']==0

def test_exhausted_catalog_stops_without_repeat(isolated):
    first=c.submit({**isolated,'max_experiments':12})
    assert len(first['experiments'])==12
    second=c.submit(isolated)
    assert second['state']=='blocked' and second['experiments']==[]

def test_cancelled_job_never_launches(isolated,monkeypatch):
    job=c.submit(isolated);c.control(job['id'],'cancel')
    monkeypatch.setattr(c.subprocess,'Popen',lambda *a,**k:pytest.fail('Cancelled job'))
    c.tick();assert c.get(job['id'])['state']=='cancelled'

def test_queue_connections_close_after_polling(isolated):
    import sqlite3
    for _ in range(300):
        with c.connect() as db:db.execute('SELECT 1').fetchone()
        with pytest.raises(sqlite3.ProgrammingError):db.execute('SELECT 1')

def test_restart_preserves_live_external_controller(isolated):
    import os
    job=c.submit(isolated);job.update(state='running',owner_pid=os.getpid(),started_at=time.time()-8)
    with c.connect() as db:c.save(db,job)
    c.STOP.set()
    try:c.loop()
    finally:c.STOP.clear()
    assert c.get(job['id'])['state']=='running'
    assert c.get(job['id'])['elapsed_seconds']==0


def test_interrupted_native_is_not_automatically_replayed(isolated):
    job=c.submit(isolated);job['state']='running';job['budget']['mode']='native_development'
    with c.connect() as db:c.save(db,job)
    c.STOP.set()
    try:c.loop()
    finally:c.STOP.clear()
    assert c.get(job['id'])['state']=='blocked'


def test_batch_filters_select_only_requested_presets(isolated):
    job=c.submit({**isolated,'max_experiments':12,'timeframes':[15],'families':['TREND_PULLBACK'],'exits':['2R','3R']})
    assert [(e['request']['timeframe'],e['request']['family'],e['request']['exit']) for e in job['experiments']]==[(15,'TREND_PULLBACK','2R'),(15,'TREND_PULLBACK','3R')]

def test_batch_registers_in_shared_registry_before_results(isolated):
    job=c.submit({**isolated,'max_experiments':2})
    rows=experiment_registry.read_registry()
    assert [r['strategy_id'] for r in rows]==[e['config']['id'] for e in job['experiments']]
    assert all(r['outcome'] is None and r['broker_execution_enabled'] is False for r in rows)
    card={'result_id':'x','result_sha256':'y','net_profit':1.,'stress_net':0.,'commission_usd':1.,'trades':1,'disposition':'INCONCLUSIVE'}
    c.record(job['experiments'][0],card);c.record(job['experiments'][0],card)
    outcomes=[r for r in experiment_registry.read_registry() if r['event_type']=='experiment_outcome']
    assert len(outcomes)==1 and outcomes[0]['outcome']['net_profit']==1.

def test_local_card_uses_supplied_stress_and_risk():
    trade=dict(net_pnl=-100.,fees=1.22,entry_time='2025-05-01T10:00:00-04:00')
    rows=[dict(time='t1',session='2025-05-01',minimum=-100.,maximum=0.,possible_minimum=-120.,possible_maximum=0.,close_equity=-100.,exit_minute=True)]
    sessions=[dict(net_pnl=-100.)]
    metrics=dict(intrabar_max_drawdown_upper_bound=120.,topstep_mll_status='SURVIVED')
    result={'id':'fixture','trades':[trade],'net_profit':-100.,'funded_status':'MODELED_SURVIVED','evidence':{},'limitations':[],'equity_ranges':rows,'sessions':sessions,'metrics':metrics,'monthly_net':{'2025-05':-100.}}
    stress=dict(net_profit=-104.,trade_count=1,equity_ranges=rows,sessions=sessions,metrics=metrics)
    original=w.sha
    w.sha=lambda p:'digest'
    try:card=c.make_card(result,False,stress)
    finally:w.sha=original
    assert card['stress_net']==-104. and card['stress_trades']==1 and card['checks']['cost_stress']=='LOCAL_3_TICK_ADVERSE_RUN'
    assert card['account_risk']['base']['status']=='SURVIVED' and card['account_risk']['base']['worst_session_net_usd']==-100.
    assert card['disposition']=='FAILED_ECONOMICS' and card['promotion_allowed'] is False

def test_worker_alive_sees_lock_held_elsewhere(isolated):
    assert c.worker_alive() is False
    import fcntl,os,subprocess,sys
    lock=c.HOME/'worker.lock'
    holder=subprocess.Popen([sys.executable,'-c',f"import fcntl,time;f=open({str(lock)!r},'a');fcntl.flock(f,fcntl.LOCK_EX);print('held',flush=True);time.sleep(30)"],stdout=subprocess.PIPE,text=True)
    try:
        assert holder.stdout.readline().strip()=='held'
        assert c.worker_alive() is True
    finally:holder.kill();holder.wait()
