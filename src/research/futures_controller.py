"""Persistent bounded MNQ research controller. No inference or network privileges."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT/'reports/futures/controller'
PARTITION = 'reused_development_20250317_20260102'
STOP = threading.Event()
THREAD = None

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

class ClosingConnection(sqlite3.Connection):
    def __exit__(self,*args):
        try:return super().__exit__(*args)
        finally:self.close()

def connect():
    HOME.mkdir(parents=True, exist_ok=True)
    db=sqlite3.connect(HOME/'queue.sqlite', timeout=10, factory=ClosingConnection)
    db.row_factory=sqlite3.Row
    db.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, state TEXT, due REAL, payload TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS memory (fingerprint TEXT PRIMARY KEY, job TEXT)')
    return db

def save(db, job):
    db.execute('INSERT OR REPLACE INTO jobs VALUES (?,?,?,?)',(job['id'],job['state'],job['due'],json.dumps(job)))

def jobs():
    with connect() as db:
        return [json.loads(r[0]) for r in db.execute('SELECT payload FROM jobs ORDER BY due DESC')]

def get(identity):
    with connect() as db:
        row=db.execute('SELECT payload FROM jobs WHERE id=?',(identity,)).fetchone()
        if row is None: raise ValueError('Unknown job')
        return json.loads(row[0])

def event(job, state, message):
    job['state']=state
    job['events'].append({'at':time.time(),'state':state,'message':message})

def submit(body):
    from src.backtest import research_workbench as w
    if not body['approved']:raise ValueError('Approve the displayed budget first')
    if 'mnq' not in body['objective'].lower():raise ValueError('This slice supports MNQ objectives only')
    # Only registered presets; prose never generates executable code or expands scope.
    info=w.binding()
    presets=[dict(instrument='MNQ',timeframe=tf,htf=60,family=f,exit=x,dataset=w.DATASET,mode=body['mode'])
             for tf in (5,15) if tf in body.get('timeframes',(5,15))
             for f in w.FAMILIES if f in body.get('families',w.FAMILIES)
             for x in ('2R','3R') if x in body.get('exits',('2R','3R'))]
    identity=uuid.uuid4().hex
    job={'id':identity,'objective':body['objective'],'budget':body,'due':time.time()+body['delay_minutes']*60,
         'state':'waiting','events':[],'experiments':[], 'cursor':0,'elapsed_seconds':0,
         'dataset_sha256':info['sha256'],'controller_sha256':w.sha(__file__),'backend':'deterministic_local_rules','api_spend_usd':0,
         'broker_execution_enabled':False,'independent_validation':'NOT_ESTABLISHED','launch_context':body.get('launch_context','dashboard')}
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        for request in presets:
            fingerprint=digest({'request':request,'data':info['sha256'],'spec':w.sha(w.STUDY/'STRATEGY_SPECIFICATIONS.md'),
                                'code':w.sha(w.__file__),'execution':w.sha(w.execution.__file__),'review_version':2})
            if db.execute('SELECT 1 FROM memory WHERE fingerprint=?',(fingerprint,)).fetchone():continue
            job['experiments'].append({'request':request,'fingerprint':fingerprint,'config':w.config_for(request),
                'hypothesis':'This registered preset has positive development net after costs; native reuse must also remain positive under the existing 3-tick stress scenario.',
                'acceptance':'Exploratory priority only if base and available stress nets positive; no validation or survival promotion.',
                'spec_sha256':w.sha(w.STUDY/'STRATEGY_SPECIFICATIONS.md'),
                'source_sha256':w.sha(w.__file__), 'execution_sha256':w.sha(w.execution.__file__),
                'routing':{'native':'Reuse completed exports; no TradingView automation',
                           'external':'Only bound admitted development snapshot',
                           'unsupported':'Exact native parity, independent validation, actual funded survival'},
                'state':'registered'})
            db.execute('INSERT INTO memory VALUES (?,?)',(fingerprint,identity))
            if len(job['experiments'])>=body['max_experiments']:break
        if not job['experiments']:event(job,'blocked','No unreviewed permitted presets remain; do not repeat hypothesis fishing.')
        else:event(job,'waiting','Budget approved; fixed preset order registered before execution. Existing outcomes are reused development evidence.')
        folder=HOME/identity;folder.mkdir()
        w.write(folder/'registration.json',job)
        (folder/'registration.sha256').write_text(w.sha(folder/'registration.json'))
        (folder/'controller_source.py').write_bytes(Path(__file__).read_bytes())
        register(job)
        save(db,job)
    return job

def register(job):
    """Add each experiment to the shared registry before any result exists."""
    from src.research import experiment_registry as registry
    now=datetime.now(timezone.utc).isoformat()
    for exp in job['experiments']:
        registry.register_experiment(hypothesis=exp['hypothesis'],strategy_id=exp['config']['id'],spec_sha256=exp['spec_sha256'],
            parameters={'plan_sha256':exp['fingerprint'],'job':job['id'],'request':exp['request'],'adverse_cost_scenario':job['budget'].get('adverse_cost_scenario',False)},
            instrument='MNQ',timeframe=f"{exp['request']['timeframe']}m entry, 1h trend",partition=PARTITION,
            status='REGISTERED_EXPLORATORY_BATCH',timestamp=now,source='arca_controller')

def record(exp,card):
    from src.research import experiment_registry as registry
    registry.record_experiment_outcome(strategy_id=exp['config']['id'],plan_sha256=exp['fingerprint'],status='EXPLORATORY_DEVELOPMENT_RESULT',
        outcome={k:card[k] for k in ('result_id','result_sha256','net_profit','stress_net','commission_usd','trades','disposition')},
        source='arca_controller',recorded_at=datetime.now(timezone.utc).isoformat())

def worker_alive():
    """True when any application process holds the worker lock, not only this one."""
    if THREAD and THREAD.is_alive():return True
    HOME.mkdir(parents=True,exist_ok=True)
    with (HOME/'worker.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return True
    return False

def control(identity, action):
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=db.execute('SELECT payload FROM jobs WHERE id=?',(identity,)).fetchone()
        if row is None:raise ValueError('Unknown job')
        job=json.loads(row[0])
        if job.get('autonomy_measurement_version')==1:job['human_interventions']=job.get('human_interventions',0)+1
        if job['state'] in ('completed','cancelled'):raise ValueError('Terminal job cannot resume; history is preserved')
        if action=='resume':
            if job['state'] not in ('paused','waiting'):raise ValueError('Failed or blocked jobs need diagnosis; resume cannot bypass gates')
            job['due']=time.time();event(job,'waiting','Resume requested within original remaining budget')
        elif action=='pause':event(job,'paused','Pause requested; active subprocess will be stopped')
        else:event(job,'cancelled','Cancelled; registered attempts remain in research memory')
        save(db,job)
    return job

def execute(identity, index):
    """Child process: deterministic evaluation, no scheduler access or generated code."""
    from src.backtest import research_workbench as w
    parent=os.getppid()
    def parent_guard():
        while True:
            time.sleep(.5)
            if os.getppid()!=parent:os._exit(75)
    threading.Thread(target=parent_guard,daemon=True).start()
    job=get(identity);exp=job['experiments'][index]
    registration=HOME/identity/'registration.json'
    if w.sha(registration)!=registration.with_suffix('.sha256').read_text():raise ValueError('Registration integrity mismatch')
    registered=w.read(registration)
    if (exp != registered['experiments'][index] or job['budget'] != registered['budget']
            or job['controller_sha256'] != registered['controller_sha256']):raise ValueError('Registration altered')
    info=w.binding()
    if w.sha(__file__)!=job['controller_sha256']:raise ValueError('Controller changed since registration; approval required for new code')
    if info['sha256']!=job['dataset_sha256']:raise ValueError('Dataset changed')
    if (ROOT/info['snapshot']).stat().st_size>job['budget']['max_data_mb']*1024**2:raise ValueError('Admitted snapshot exceeds data budget')
    if w.sha(w.__file__)!=exp['source_sha256'] or w.sha(w.execution.__file__)!=exp['execution_sha256']:raise ValueError('Implementation changed since registration')
    result=w.run(exp['request'])
    native=exp['request']['mode']=='reuse_verified';stress=None
    if not native and job['budget'].get('adverse_cost_scenario'):
        from src.research.candidate_intelligence import stress_review
        stress=stress_review(result,HOME/identity/f'stress-{index}')
    card=make_card(result,native,stress)
    w.write(HOME/identity/f'card-{index}.json',card)
    (HOME/identity/f'card-{index}.sha256').write_text(w.sha(HOME/identity/f'card-{index}.json'))
    record(exp,card)

def make_card(result,native,stress_run=None):
    from src.backtest import research_workbench as w
    from src.backtest.funded_account_compliance import replay_account_risk
    stress=result['runs']['3']['verified_net_usd'] if native else stress_run['net_profit'] if stress_run else None
    trades=result['trades'];nets=[t.get('net_usd',t.get('net_pnl',0)) for t in trades]
    fees=sum(t.get('commission',t.get('fees',0)) for t in trades)
    equity=peak=drawdown=0
    for value in nets:
        equity+=value;peak=max(peak,equity);drawdown=max(drawdown,peak-equity)
    card={'result_id':result['id'],'result_sha256':w.sha(w.OUTPUT/result['id']/'result.json'),
          'net_profit':result['net_profit'],'commission_usd':fees,'trades':len(trades),'stress_net':stress,
          'closed_trade_drawdown_usd':drawdown,'funded_status':result['funded_status'],
          'evidence':result['evidence'],'limitations':result['limitations'],
          'disposition':'EXPLORATORY_PRIORITY' if result['net_profit']>0 and stress is not None and stress>0 else 'REJECTED_OR_INSUFFICIENT_EVIDENCE',
          'reasoning':f"Observed net {result['net_profit']:.2f} across {len(trades)} trades; adverse-cost net {'not run' if stress is None else format(stress,'.2f')}. No independent validation. Closed-trade drawdown is not intratrade survival.",
          'next_action':'Resolve native/local contract, hourly, fill and risk differences before requesting separately gated independent validation.',
          'checks':{'provenance':'HASH_VERIFIED','data':'ADMITTED_REUSED_DEVELOPMENT','lookahead':'Existing deterministic completed-bar implementation; native tick path not independently verified',
                    'contamination':'Previously inspected development; never independent evidence','cost_stress':'EXISTING_3_TICK_NATIVE' if native else 'LOCAL_3_TICK_ADVERSE_RUN' if stress_run else 'NOT_RUN',
                    'parity':'NOT_ESTABLISHED_SEE_SAVED_COMPARISON'},'api_spend_usd':0}
    card['account_risk']={'base':replay_account_risk(result.get('equity_ranges'),result.get('sessions'),result.get('metrics')),
                          'stress':replay_account_risk(stress_run.get('equity_ranges'),stress_run.get('sessions'),stress_run.get('metrics')) if stress_run else None,
                          'note':'Frozen research thresholds on minute bars; not current vendor rules or actual funded survival.'}
    if stress_run:card['stress_trades']=stress_run['trade_count']
    elif native:card['stress_trades']=len(result['runs']['3']['trades'])
    from src.research.candidate_intelligence import evaluate
    card['candidate_review']=evaluate(result,stress,native_warning=native)
    card['disposition']=card['candidate_review']['disposition']
    card['promotion_allowed']=False
    return card

def owner_alive(job):
    pid=job.get('owner_pid')
    if not isinstance(pid,int) or pid<=0:return False
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return True

def tick(identity=None):
    """One durable experiment at a time, with bounded child and cancellation polling."""
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row=(db.execute("SELECT payload FROM jobs WHERE state='waiting' AND id=?",(identity,)).fetchone() if identity else
             db.execute("SELECT payload FROM jobs WHERE state='waiting' AND due<=? ORDER BY due LIMIT 1",(time.time(),)).fetchone())
        if not row:return
        job=json.loads(row[0]);job['started_at']=time.time();job['owner_pid']=os.getpid();event(job,'running','Inspecting bound data and executing registered experiment');save(db,job)
    identity=job['id'];index=job['cursor'];folder=HOME/identity
    remaining=job['budget']['max_seconds']-job['elapsed_seconds']
    if remaining<=0:
        with connect() as db:
            event(job,'blocked','COMPUTE_BUDGET_EXHAUSTED');save(db,job)
        return
    began=time.monotonic();error=None
    env={**os.environ,'OMP_NUM_THREADS':'1','OPENBLAS_NUM_THREADS':'1','MKL_NUM_THREADS':'1'}
    with (folder/f'worker-{index}.log').open('a') as log:
        command=([sys.executable,'-m','src.research.local_brain',identity] if job.get('backend')=='local_ai' else [sys.executable,'-m','src.research.futures_controller','execute',identity,str(index)])
        process=subprocess.Popen(command,cwd=ROOT,env=env,stdout=log,stderr=log)
        try:
            while process.poll() is None:
                current=get(identity)
                if current['state'] in ('paused','cancelled'):
                    error='INTERRUPTED';break
                if STOP.is_set():error='SERVER_RESTART';break
                if time.monotonic()-began>remaining:error='COMPUTE_BUDGET_EXHAUSTED';break
                sample=subprocess.run(['ps','-o','rss=','-p',str(process.pid)],capture_output=True,text=True,timeout=2)
                if sample.stdout.strip() and int(sample.stdout.strip())>job['budget']['max_memory_mb']*1024:error='MEMORY_BUDGET_EXHAUSTED';break
                STOP.wait(.25)
            if error:
                process.terminate()
                try:process.wait(timeout=50 if job['budget']['mode']=='native_development' else 3)
                except subprocess.TimeoutExpired:process.kill();process.wait()
            elif process.returncode:error='EVALUATION_FAILED: inspect worker log; no automatic code or gate changes'
        finally:
            if process.poll() is None:process.kill();process.wait()
    from src.backtest import research_workbench as w
    with connect() as db:
        db.execute('BEGIN IMMEDIATE')
        current=json.loads(db.execute('SELECT payload FROM jobs WHERE id=?',(identity,)).fetchone()[0])
        current['elapsed_seconds']+=time.monotonic()-began
        if current['state'] in ('paused','cancelled'):pass
        elif error=='SERVER_RESTART':event(current,'blocked' if job['budget']['mode']=='native_development' else 'waiting','Checkpoint retained after server restart; native workflows require recovery inspection')
        elif error:
            event(current,'blocked' if 'BUDGET' in error else 'failed',error)
            current['diagnostic']={'classification':error,'log':str(folder/f'worker-{index}.log'),'proposed_fix':'Inspect recorded failure and source/data bindings; engineering changes require owner approval. No automatic policy edits.'}
            diagnostic=folder/f'diagnostic-{index}.json'
            if diagnostic.exists():current['diagnostic'].update(w.read(diagnostic))
        elif current.get('backend')=='local_ai':
            if current['state']=='running':event(current,'failed','Agent exited without a verified terminal checkpoint')
        else:
            path=folder/f'card-{index}.json'
            if w.sha(path)!=path.with_suffix('.sha256').read_text():raise ValueError('Card checksum mismatch')
            current['experiments'][index].update(state='completed',card=w.read(path))
            current['cursor']+=1
            event(current,'completed' if current['cursor']==len(current['experiments']) else 'waiting','Evidence reviewed and strategy card saved')
        save(db,current)
        w.write(folder/'report.json',current)
        (folder/'report.sha256').write_text(w.sha(folder/'report.json'))

def loop():
    # OS lock also protects against accidentally starting two application workers.
    with connect():pass
    with (HOME/'worker.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return
        with connect() as db:
            for row in db.execute("SELECT payload FROM jobs WHERE state='running'").fetchall():
                job=json.loads(row[0])
                if owner_alive(job):continue
                job['elapsed_seconds']+=max(0,time.time()-job.get('started_at',time.time()))
                event(job,'blocked' if job['budget']['mode']=='native_development' else 'waiting','Interrupted native workflow requires recovery inspection' if job['budget']['mode']=='native_development' else 'Recovered checkpoint after interrupted process; elapsed time charged conservatively')
                save(db,job)
        while not STOP.is_set():
            try:tick()
            except Exception as exc:
                with connect() as db:
                    for row in db.execute("SELECT payload FROM jobs WHERE state='running'").fetchall():
                        failed=json.loads(row[0])
                        if failed.get('owner_pid') not in (None,os.getpid()):continue
                        event(failed,'failed',f'CONTROLLER_ERROR: {type(exc).__name__}: {exc}');save(db,failed)
                        from src.backtest import research_workbench as w
                        failed_path=HOME/failed['id']/'report.json'
                        w.write(failed_path,failed);failed_path.with_suffix('.sha256').write_text(w.sha(failed_path))
                with (HOME/'controller-errors.log').open('a') as log:log.write(f'{time.time()} {type(exc).__name__}: {exc}\n')
            STOP.wait(1)

def start():
    global THREAD
    if THREAD and THREAD.is_alive():return
    STOP.clear();THREAD=threading.Thread(target=loop,name='mnq-research-controller',daemon=True);THREAD.start()

def stop():
    STOP.set()
    if THREAD:THREAD.join(timeout=6)

if __name__=='__main__':
    try:execute(sys.argv[2],int(sys.argv[3]))
    except Exception as exc:
        message=str(exc)
        category=('PROVENANCE_OR_ADMISSION_FAILURE' if any(x in message.lower() for x in ('hash','binding','admi','integrity','changed','altered')) else
                  'MISSING_DATA' if isinstance(exc,FileNotFoundError) else
                  'DATA_BUDGET' if 'data budget' in message else
                  'ENGINE_BUSY' if 'owns the research engine' in message else 'UNKNOWN_IMPLEMENTATION_FAILURE')
        (HOME/sys.argv[2]/f'diagnostic-{sys.argv[3]}.json').write_text(json.dumps({'classification':category,'detail':message,'proposed_fix':'Inspect source/data bindings or worker log. No automatic gate, strategy or software changes.'}))
        raise
