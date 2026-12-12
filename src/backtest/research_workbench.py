"""Operator-driven development research. Explicit allowlist; no provider fetches."""
from __future__ import annotations

import hashlib
import fcntl
import json
import threading
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from src.backtest import research_execution as execution
from src.backtest.research_evidence import classification, load_saved
from src.research.advanced_price_action.stage1_analysis import resample_rth

ROOT = Path(__file__).resolve().parents[2]
STUDY = ROOT / 'reports/futures/trade_first/mnq_htf_discovery/v1'
NATIVE = STUDY / 'repair_v2'
OUTPUT = ROOT / 'reports/futures/workbench'
LOCK = threading.Lock()
FAMILIES = ('OR_RETEST', 'TREND_PULLBACK', 'STRUCTURE_RECLAIM')
DATASET = 'MNQ-admitted-development-20250317-20260102'


def sha(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(value, indent=2, allow_nan=False, default=str)+'\n')
    temporary.replace(path)


def binding():
    receipt = read(NATIVE / 'VERIFICATION_RECEIPT.json')
    for name, digest in receipt['frozen_bindings'].items():
        if sha(STUDY/name) != digest:
            raise ValueError('Study binding changed: '+name)
    info = read(STUDY/'DEVELOPMENT_BINDING.json')['MNQ']
    if info['backtest_permitted'] is not True or info['status'] != 'ADMITTED_WITH_EXCLUSIONS':
        raise ValueError('Development data is not admitted')
    # Only the existing development snapshot is ever opened. No raw mixed partitions.
    for key, digest in [('snapshot', 'sha256'), ('admission', 'admission_sha256')]:
        if sha(ROOT/info[key]) != info[digest]:
            raise ValueError('Development evidence hash mismatch: '+key)
    return info


def catalog():
    info = binding()
    return {'markets': ['MNQ','MES','M2K','NQ','ES','RTY'], 'timeframes': [5,15,30,60],
            'supported_market': 'MNQ', 'supported_timeframes': [5,15],
            'higher_timeframe': 'Last completed 1h candle: close/EMA20/EMA50 and EMA50 slope',
            'families': list(FAMILIES), 'exits': ['2R','3R'],
            'datasets': [{'id': DATASET, 'instrument':'MNQ', 'status':info['status'],
                          'sessions':len(info['evaluation_sessions']), 'warmup_sessions':len(info['warmup_sessions']),
                          'start':info['admitted_sessions'][0], 'end':info['admitted_sessions'][-1],
                          'reuse':info['reuse'], 'sha256':info['sha256']}],
            'scope': 'Exploratory reused development only; no validation or holdout access',
            'unavailable': 'Other markets and 30m/1h entries need separately registered presets; existing data is not evidence of preset authorization.',
            'broker_execution_enabled':False}


def config_for(body):
    if (body.get('instrument') != 'MNQ' or body.get('dataset') != DATASET
            or body.get('timeframe') not in (5,15) or body.get('family') not in FAMILIES
            or body.get('exit') not in ('2R','3R') or body.get('htf') != 60
            or body.get('mode') not in ('reuse_verified','local_replay')):
        raise ValueError('Select an admitted MNQ preset, 5m/15m entry, completed 1h trend and 2R/3R exit')
    prefix='TF-MNQ-HTF' if body['mode']=='reuse_verified' else 'TF-LOCAL-HTF'
    version='v1' if body['mode']=='reuse_verified' else 'v2'
    return {'id':f"{prefix}-{body['family']}-{body['timeframe']}-{body['exit']}-{version}",
            'family':body['family'], 'tf':body['timeframe'], 'exit':body['exit'],
            'reward_risk':int(body['exit'][0]), 'htf':True}


def features(minute, tf):
    """Use completed bars only; structure available before the signal bar opens."""
    frames = {n:resample_rth(minute,n) for n in sorted({tf,15,60})}
    for f in frames.values():
        f['ema20']=f.close.ewm(span=20, adjust=False).mean()
        f['ema50']=f.close.ewm(span=50, adjust=False).mean()
    hour=frames[60].copy()
    hour['trend']=np.where((hour.close>hour.ema20)&(hour.ema20>hour.ema50)&(hour.ema50>hour.ema50.shift(3)),1,
                           np.where((hour.close<hour.ema20)&(hour.ema20<hour.ema50)&(hour.ema50<hour.ema50.shift(3)),-1,0))
    # Explicit 53-bar warmup for the slow hourly average.
    hour.loc[hour.index<52,'trend']=0
    s=frames[15].copy(); lows=[]; highs=[]; states=[]
    for i,r in s.iterrows():
        if i>=4:
            j=i-2
            neighbors=[j-2,j-1,j+1,j+2]
            if all(s.low.iloc[j]<s.low.iloc[k] for k in neighbors):lows.append((j,float(s.low.iloc[j])))
            if all(s.high.iloc[j]>s.high.iloc[k] for k in neighbors):highs.append((j,float(s.high.iloc[j])))
        lo=lows[-1][1] if lows and i-lows[-1][0]<=78 else np.nan
        hi=highs[-1][1] if highs and i-highs[-1][0]<=78 else np.nan
        states.append({'bar_end_utc':r.bar_end_utc,'support':lo,'resistance':hi,
                       'structure_long':len(lows)>=2 and lo>lows[-2][1] and r.close>r.ema20,
                       'structure_short':len(highs)>=2 and hi<highs[-2][1] and r.close<r.ema20})
    entry=frames[tf]
    result=pd.merge_asof(entry.sort_values('bar_end_utc'),hour[['bar_end_utc','trend']].sort_values('bar_end_utc'),on='bar_end_utc',direction='backward')
    structure=pd.DataFrame(states).rename(columns={'bar_end_utc':'structure_available'})
    return pd.merge_asof(result.sort_values('bar_start_utc'),structure.sort_values('structure_available'),left_on='bar_start_utc',right_on='structure_available',direction='backward')


def signals(config, minute, frame, info):
    rows=[];tick=.25
    for day,b in frame.groupby('session_end_date',sort=True):
        if day not in info['evaluation_sessions']:continue
        b=b.reset_index(drop=True)
        m=minute[minute.session_end_date.eq(day)]
        oh=float(m.iloc[:15].high.max());ol=float(m.iloc[:15].low.min());pending=None
        for i,r in b.iterrows():
            clock=r.bar_end_et.hour*60+r.bar_end_et.minute
            if not 590<=clock<=690 or i<2:continue
            d=0;extreme=None
            if config['family']=='OR_RETEST':
                if pending:
                    born,side=pending;level=oh if side==1 else ol
                    if r.bar_end_et-born>pd.Timedelta(minutes=45) or (side==1 and r.close<ol) or (side==-1 and r.close>oh):pending=None
                    elif r.low<=level<=r.high and side*(r.close-level)>=tick and side*(r.close-r.open)>0:
                        d=side;pending=None
                previous=b.iloc[i-1].close
                breakout=1 if r.close>=oh+tick and previous<=oh else -1 if r.close<=ol-tick and previous>=ol else 0
                if not d and breakout and pending is None:pending=(r.bar_end_et,breakout)
                if d:extreme=min(r.low,r.support) if d==1 else max(r.high,r.resistance)
            elif config['family']=='TREND_PULLBACK':
                prev=b.iloc[i-1]
                long=prev.close>prev.ema20 and r.low<=r.ema20 and r.close>=r.ema20+tick and r.close>r.open
                short=prev.close<prev.ema20 and r.high>=r.ema20 and r.close<=r.ema20-tick and r.close<r.open
                d=1 if long else -1 if short else 0
                if d:extreme=min(b.iloc[i-2:i+1].low.min(),r.support) if d==1 else max(b.iloc[i-2:i+1].high.max(),r.resistance)
            else:
                long=r.low<=r.support-tick and r.close>=r.support+tick and r.close>r.open
                short=r.high>=r.resistance+tick and r.close<=r.resistance-tick and r.close<r.open
                d=1 if long else -1 if short else 0
                if d:extreme=r.low if d==1 else r.high
            structure=r.structure_long if d==1 else r.structure_short
            if not d or pd.isna(r.trend) or int(r.trend)!=d or pd.isna(structure) or not bool(structure) or not np.isfinite(extreme) or r.volume<=0:continue
            rows.append({'config':config['id'],'session':str(day),'contract':r.selected_contract,
                         'signal_time':r.bar_end_et.isoformat(),'direction':d,'signal_close':float(r.close),
                         'stop':execution.tickround(extreme-d*tick,tick,-d),
                         'limit':float(r.close)+d*tick, 'prior5_volume':float(r.volume),
                         'htf_aligned':True,'signal_eligible':True,'reason':'ELIGIBLE',
                         'setup':config['family'],'volatility_regime':'UNCLASSIFIED','atr':0.})
    return rows


def native_result(config):
    receipt=read(NATIVE/'VERIFICATION_RECEIPT.json')
    for name in ('NATIVE_VERIFICATION.json','RUN_LEDGER.csv'):
        if sha(NATIVE/name)!=receipt['artifacts_sha256'][name]:raise ValueError('Native evidence changed: '+name)
    all_rows=read(NATIVE/'NATIVE_VERIFICATION.json');runs={}
    for slip in (1,3):
        name=f"{config['family']}_{config['tf']}_{config['exit']}_{slip}tick.xlsx"
        row=next(r for r in all_rows if r['file']==name)
        if sha(NATIVE/'native_runs'/name)!=row['sha256']:raise ValueError('Native export changed')
        # Recalculate net and monthly values from every signed exported fill.
        for t in row['trades']:
            pnl=(t['exit_price']-t['entry_price'])*(1 if t['side']=='long' else -1)*2*t['quantity']-t['commission']
            if abs(pnl-t['net_usd'])>.005:raise ValueError('Native fill arithmetic mismatch')
        if abs(sum(t['net_usd'] for t in row['trades'])-row['verified_net_usd'])>.005:raise ValueError('Native total mismatch')
        runs[str(slip)]=row
    return {'status':'REUSED_VERIFIED_NATIVE_RESULT','runs':runs,
            'net_profit':runs['1']['verified_net_usd'], 'trades':runs['1']['trades'],
            'funded_status':'NOT_ESTABLISHED', 'initial_stop_r':'Unavailable in native trade exports',
            'limitations':['Native continuous contract; no independent tick-path verification',
                           'Native MAE floor bound is not funded-account survival certification'],
            'native_source':str(NATIVE.relative_to(ROOT))}


def local_result(config, info):
    minute=pd.read_pickle(ROOT/info['snapshot'])
    if set(minute.session_end_date.astype(str))!=set(info['admitted_sessions']):raise ValueError('Snapshot session allowlist mismatch')
    if minute.bar_start_utc.duplicated().any():raise ValueError('Duplicate minutes')
    frame=features(minute,config['tf']);sig=signals(config,minute,frame,info)
    # One base scenario only. Cost stress requires another explicit operator run.
    trades,decisions,sessions,equity,account=execution.run_config('MNQ',config,minute,sig,info,1)
    metrics=execution.metrics(trades,sessions,equity,account)
    metrics['win_rate']=sum(t['net_pnl']>0 for t in trades)/len(trades) if trades else None
    return {'status':'COMPLETED_LOCAL_REPLAY','metrics':metrics,'net_profit':metrics['net_profit'],
            'trades':trades,'decisions':decisions,'sessions':sessions,
            'funded_status': 'MODELED_'+account.status,
            'limitations':['Conservative next-minute IOC fill, not native resting-limit execution parity',
                           'Stop before target for ambiguous minutes; minute OHLC cannot establish actual funded survival',
                           'Complete 60m RTH bars only; final 30m stub excluded, unlike native Pine hourly state',
                           'Cost stress and regime robustness not run; no independent validation'],
            'equity_ranges':equity}


def run(body):
    config=config_for(body)
    if not LOCK.acquire(blocking=False):raise RuntimeError('A research run is already active; retry after completion')
    OUTPUT.mkdir(parents=True,exist_ok=True)
    process_lock=(OUTPUT/'.execution.lock').open('a')
    try:
        try:fcntl.flock(process_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise RuntimeError('Another process owns the research engine; retry after completion')
        info=binding()
        identity={'request':body,'data_sha256':info['sha256'],'spec_sha256':sha(STUDY/'STRATEGY_SPECIFICATIONS.md'),
                  'code_sha256':sha(__file__),'execution_sha256':sha(execution.__file__),
                  'resampling_sha256':sha(ROOT/'src/research/advanced_price_action/stage1_analysis.py'),
                  'native_receipt_sha256':sha(NATIVE/'VERIFICATION_RECEIPT.json')}
        key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()[:24]
        folder=OUTPUT/key
        if (folder/'result.json').exists():
            if sha(folder/'result.json') != (folder/'result.sha256').read_text().strip():
                raise ValueError('Saved result integrity check failed')
            if body['mode']=='reuse_verified':native_result(config)
            return {**load_saved(folder/'result.json'),'cache_hit':True}
        # Persist registration before opening any price data or calculating outcomes.
        registration={'registered_at':datetime.now(timezone.utc).isoformat(),'id':key,'identity':identity,
                      'config':config,'partition':'reused_development_only','broker_execution_enabled':False,
                      'native_questions':'Existing registered TradingView results are reused with hash and fill checks',
                      'external_questions':'Local replay uses only the admitted licensed MNQ development snapshot',
                      'unsupported':'Tick-exact parity, independent profitability, actual funded qualification',
                      'local_execution_policy':'Existing trade-first next-minute IOC, 1 adverse tick, $1.22 round-turn per contract; fixed 2R/3R; 15:45 flat; $250 risk, $500 research daily cap, $2000 EOD trailing floor; at most two trades/day. Different from native resting-limit model. Local hourly state uses six complete 60-minute RTH candles/day, omitting the final 30-minute stub; native Pine includes that stub. No native signal-parity claim.'}
        write(folder/'registration.json',registration)
        result=native_result(config) if body['mode']=='reuse_verified' else local_result(config,info)
        result.update(id=key,config=config,request=body,provenance=identity,created_at=datetime.now(timezone.utc).isoformat(),
                      data_window={'start':info['evaluation_sessions'][0],'end':info['evaluation_sessions'][-1],
                                   'sessions':len(info['evaluation_sessions'])},broker_execution_enabled=False,cache_hit=False)
        monthly={day[:7]:0.0 for day in info['evaluation_sessions']}
        for t in result['trades']:
            day=t.get('entry',t.get('entry_time'))
            if not isinstance(day,str):day=t['entry_time']
            month=day[:7];monthly[month]=monthly.get(month,0)+t.get('net_usd',t.get('net_pnl',0))
        result['monthly_net']=monthly
        result['evidence']=classification(result)
        # Preserve exact executable sources for future reproduction, including uncommitted code.
        for source in (__file__, execution.__file__, ROOT/'src/research/advanced_price_action/stage1_analysis.py'):
            source=Path(source); target=folder/'source'/source.relative_to(ROOT)
            target.parent.mkdir(parents=True,exist_ok=True)
            if target.exists():
                if sha(target)!=sha(source):raise ValueError('Interrupted run source snapshot mismatch')
            else:
                with target.open('xb') as archive:archive.write(source.read_bytes())
        write(folder/'result.json',result)
        (folder/'result.sha256').write_text(sha(folder/'result.json')+'\n')
        return result
    finally:
        process_lock.close()
        LOCK.release()


def saved():
    rows=[]
    for p in OUTPUT.glob('*/result.json'):
        r=load_saved(p);rows.append({k:r[k] for k in ('id','config','status','net_profit','funded_status','created_at','request','evidence')})
    return sorted(rows,key=lambda r:r['net_profit'],reverse=True)
