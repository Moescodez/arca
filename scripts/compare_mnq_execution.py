"""One registered saved-source reproduction; no sweeps or native execution."""
import importlib.util
import json
import csv
import sys
from pathlib import Path
import hashlib
from datetime import datetime, timezone

ROOT=Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:sys.path.insert(0,str(ROOT))
from src.backtest import research_workbench as current
OUT=ROOT/'reports/futures/execution_parity/mnq_or_retest_5m_2r_v1'
OLD=current.OUTPUT/'c5dd7941cb263526c7b9a3f8'


def module(name,path):
    spec=importlib.util.spec_from_file_location(name,path);mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod


def build():
    if (OUT/'comparison.json').exists():raise RuntimeError('Comparison already exists; preserve and reuse it')
    protocol=current.read(OUT/'PROTOCOL.json')
    old=current.read(OLD/'result.json')
    if current.sha(OLD/'result.json')!=(OLD/'result.sha256').read_text().strip():raise ValueError('Saved result changed')
    wpath=OLD/'source/src/backtest/research_workbench.py';epath=OLD/'source/src/backtest/research_execution.py'
    if current.sha(wpath)!=old['provenance']['code_sha256'] or current.sha(epath)!=old['provenance']['execution_sha256']:raise ValueError('Archived source mismatch')
    w=module('original_workbench',wpath);w.ROOT=ROOT;w.STUDY=current.STUDY;w.NATIVE=current.NATIVE;w.OUTPUT=current.OUTPUT
    w.execution=module('original_execution',epath)
    info=w.binding()
    if info['sha256']!=old['provenance']['data_sha256']:raise ValueError('Data changed')
    if current.sha(ROOT/'src/research/advanced_price_action/stage1_analysis.py')!=old['provenance']['resampling_sha256']:raise ValueError('Resampler changed')
    reproduced=w.local_result(old['config'],info)
    for key in ('trades','decisions','sessions','equity_ranges','metrics'):
        if reproduced[key]!=old[key]:raise ValueError('Reproduction mismatch: '+key)
    native=current.native_result(old['config'])['runs']['1']
    import pandas as pd
    minute=pd.read_pickle(ROOT/info['snapshot'])
    features=w.features(minute,5)
    diagnostics=features[(features.session_end_date=='2025-08-01') & (features.bar_end_et.dt.strftime('%H:%M').between('11:15','11:35'))]
    cols=['bar_start_et','bar_end_et','open','high','low','close','trend','support','resistance','structure_short']
    diagnostics[cols].to_csv(OUT/'native_only_session_state.csv',index=False)
    # Exact-session/direction chronological pairing. Never pair by profitability.
    local_groups={};native_groups={}
    for t in old['trades']:local_groups.setdefault((t['session'],'long' if t['direction']==1 else 'short'),[]).append(t)
    for t in native['trades']:native_groups.setdefault((t['entry'][:10],t['side']),[]).append(t)
    rows=[]
    for key in sorted(set(local_groups)|set(native_groups)):
        left=local_groups.get(key,[]);right=native_groups.get(key,[])
        for i in range(max(len(left),len(right))):
            l=left[i] if i<len(left) else None;n=right[i] if i<len(right) else None
            classes=[]
            if l is None:classes=['NATIVE_ONLY_SIGNAL_OR_DATA_DISCREPANCY']
            elif n is None:classes=['LOCAL_ONLY_SIGNAL_OR_DATA_DISCREPANCY']
            else:
                if abs(l['entry']-n['entry_price'])>1e-8:classes.append('ENTRY_FILL_MODEL')
                if l['exit_time'][:19]!=n['exit']:classes.append('EXIT_TIMESTAMP_LABEL_UNRESOLVED')
                if l['exit']!=n['exit_price']:classes.append('EXIT_FILL')
                if l['quantity']!=n['quantity']:classes.append('POSITION_SIZE')
                if l['fees']!=n['commission']:classes.append('COMMISSION')
            rows.append({'session':key[0],'side':key[1],'match':'PAIRED' if l and n else 'NATIVE_ONLY' if n else 'LOCAL_ONLY',
                         'local':l,'native':n,'native_contract':'NOT_EXPORTED',
                         'delta_net_usd':round((l['net_pnl'] if l else 0)-(n['net_usd'] if n else 0),2),
                         'discrepancies':classes})
    checks=[
      {'dimension':'Contract and rollover','status':'NOT_ESTABLISHED','detail':'Local MNQH5/MNQM5/MNQU5/MNQZ5/MNQH6 are identified per admitted minute; native MNQ1! continuous exports omit constituent contract/roll mapping. Recorded roll-entry exclusions agree, but identical underlying market data is unproved.'},
      {'dimension':'Session coverage','status':'MATCHED_ALLOWLIST','detail':'199 admitted dates, 20 warm-up + 179 evaluation; 77,610 local minute bars and native 15,522 5m bars per bound coverage receipt. This establishes slots/dates, not equal prices.'},
      {'dimension':'Chart and hourly signals','status':'DISCREPANCY','detail':'Both use 5m entry and completed RTH trend state. Local drops 15:30–16:00 stub; native feeds it into hourly EMA20/EMA50 and slope. Exact hourly states cannot be equated.'},
      {'dimension':'Parameters/windows','status':'PARTIAL_MATCH','detail':'OR 09:30–09:45; signals 09:50–11:30; 45-minute arm; 2R target; same risk budgets, 2 trades/day. Local quantity clips to volume cap whereas native rejects oversized planned quantities; corrected for future versioned runs.'},
      {'dimension':'Entry and exit triggers','status':'DISCREPANCY','detail':'Local next-minute IOC versus native one-entry-bar resting limit. Local historical stop-first minute path versus native broker emulator/Bar Magnifier. Original stop distances are not exported by native trades.'},
      {'dimension':'Costs','status':'PARTIAL_MATCH','detail':'$1.22 round-turn/MNQ, same $2 point value, 0.25 tick. Local charges one tick to market-like IOC entry; native resting limit entry has no slippage charge. Three matched entries differ +0.25 points, costing local $0.50 each.'},
      {'dimension':'Forced flat','status':'SAME_INTENT_DIFFERENT_TIMESTAMP','detail':'Both intend 15:45 ET. June 3 native export labels 15:40 with reason 15:45 forced flat; local fills at 15:45 minute open. Same exit price, but exact native execution instant is not exported; no silent timestamp shift.'},
      {'dimension':'Account risk','status':'DIFFERENT_MODEL','detail':'Local checks minute intratrade floors and can liquidate; native source uses close-level monitoring and disclaims intrabar survival. Neither proves actual funded qualification.'}]
    result={'schema_version':1,'status':'LOCAL_NATIVE_DISCREPANCY','research_stage':'EXPLORATORY','independent_validation':'NOT_ESTABLISHED',
            'configuration':protocol['configuration'],'local_result_id':old['id'],'local_result_sha256':current.sha(OLD/'result.json'),
            'local_reproduction':'REPRODUCED_LOCAL_RESULT','reproduction_checks':['trades','decisions','sessions','equity_ranges','metrics'],
            'native_result':'VERIFIED_NATIVE_TRADINGVIEW_RESULT','native_export_sha256':native['sha256'],
            'local_net_usd':old['net_profit'],'native_net_usd':native['verified_net_usd'],
            'delta_net_usd':round(old['net_profit']-native['verified_net_usd'],2),'paired_trades':sum(r['match']=='PAIRED' for r in rows),
            'rows':rows,'checks':checks,'root_cause_limit':'Native-only Aug 1 has no local eligible signal. Local state diagnostics are preserved; absent native price/state export prevents attributing it uniquely to hourly stub versus provider/continuous prices.',
            'source_hashes':old['provenance'],'protocol_sha256':current.sha(OUT/'PROTOCOL.json'),
            'recorded_at':datetime.now(timezone.utc).isoformat(),'broker_execution_enabled':False}
    current.write(OUT/'comparison.json',result)
    (OUT/'comparison.sha256').write_text(current.sha(OUT/'comparison.json')+'\n')
    flat=[]
    for r in rows:
        l=r['local'] or {};n=r['native'] or {}
        flat.append({'session':r['session'],'side':r['side'],'match':r['match'],'local_contract':l.get('contract'),'native_contract':'NOT_EXPORTED',
                     'local_entry':l.get('entry_time'),'native_entry':n.get('entry'),'local_exit':l.get('exit_time'),'native_exit':n.get('exit'),
                     'local_qty':l.get('quantity'),'native_qty':n.get('quantity'),'local_entry_price':l.get('entry'),'native_entry_price':n.get('entry_price'),
                     'local_exit_price':l.get('exit'),'native_exit_price':n.get('exit_price'),'local_fees':l.get('fees'),'native_fees':n.get('commission'),
                     'local_net':l.get('net_pnl'),'native_net':n.get('net_usd'),'delta_net':r['delta_net_usd'],'classification':'|'.join(r['discrepancies'])})
    with (OUT/'trade_comparison.csv').open('x',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=flat[0]);writer.writeheader();writer.writerows(flat)
    print(json.dumps({k:result[k] for k in ('status','local_reproduction','local_net_usd','native_net_usd','delta_net_usd','paired_trades')},indent=2))

if __name__=='__main__':build()
