"""Observed counts with explicit denominators; no synthetic autonomy percentage."""
import json
from src.research import futures_controller as c
from src.research import tradingview_workflow as native
from src.research import tradingview_desktop as desktop
from src.backtest import research_workbench as w

def finding_card(job,experiment):
    card={**experiment['card'],'config_id':experiment['config']['id']}
    stress=c.HOME/job['id']/'stress/cost-stress.json'
    if stress.exists():
        if w.sha(stress)!=stress.with_suffix('.sha256').read_text():raise ValueError('Stress evidence integrity mismatch')
        scenario=w.read(stress)
        card['stress_trade_count']=scenario['trade_count']
        card['stress_interpretation']='Full execution scenario; changed fills are possible. Zero trades does not establish losing trade expectancy.'
    return card

def scorecard():
    jobs=c.jobs();measured=sorted([j for j in jobs if j.get('autonomy_measurement_version')==1],key=lambda j:j.get('events',[{}])[0].get('at',j.get('started_at',0)),reverse=True)
    steps=[s for j in measured for s in j.get('agent_steps',[])]
    native_runs=[]
    for p in native.HOME.glob('*/outcome.json'):
        if p.with_suffix('.sha256').exists() and w.sha(p)==p.with_suffix('.sha256').read_text():native_runs.append({**w.read(p),'job_id':p.parent.name})
    repairs=native.HOME/'engineering-interventions.jsonl'
    engineering=[json.loads(line) for line in repairs.read_text().splitlines() if line] if repairs.exists() else []
    completed=[j for j in measured if j['state']=='completed']
    successful=sum('result' in s and 'error' not in s and not (isinstance(s.get('result'),dict) and s['result'].get('blocked')) for s in steps)
    completed_ids={j['id'] for j in completed}
    native_completed=sum(r.get('autonomous',False) and r['state']=='completed' and r['job_id'] in completed_ids for r in native_runs)
    native_steps=[s for r in native_runs for s in r.get('steps',[]) if s['operation']!='control']
    owned_runs=[r for r in native_runs if any(s['operation'] in ('disposable_window','restore_workspace') for s in r.get('steps',[]))]
    return {'measurement_version':1,'scope':'Instrumented ThesisIQ jobs only; historical uninstrumented interventions unknown',
        'instrumented_jobs':len(measured),'uninstrumented_jobs':len(jobs)-len(measured),
        'research_steps_completed_without_codex_actions':successful,'tool_attempts':len(steps),
        'tool_success':{'successful':successful,'attempted':len(steps)},
        'workspace_recovery':{'verified':sum(r.get('restored',False) for r in owned_runs),'attempted':len(owned_runs),'scope':'Automatic original-attempt outcomes; later explicit recovery does not rewrite failures'},
        'native_tool_completions':sum(r.get('autonomous',False) and r['state']=='completed' for r in native_runs),
        'end_to_end_native_experiments':native_completed,
        'completed_research_jobs':len(completed),'human_interventions':sum(j.get('human_interventions',0) for j in measured)+len(engineering),'engineering_repairs':len(engineering),
        'reused_results':sum(e.get('cache_hit',False) for j in measured for e in j['experiments']),
        'native_local_discrepancies':sum(e.get('native_comparison',{}).get('status')=='DISCREPANCY' for j in measured for e in j['experiments']),
        'failed_or_unsupported_actions':sum('error' in s for s in steps)+sum(bool(e.get('native_failure')) for j in measured for e in j['experiments']),
        'average_completed_job_seconds':sum(j['elapsed_seconds'] for j in completed)/len(completed) if completed else None,
        'native_operations':{name:{'verified':sum(s['operation']==name and s['outcome']=='verified' for s in native_steps),'blocked':sum(s['operation']==name and s['outcome']=='blocked' for s in native_steps)} for name in sorted({s['operation'] for s in native_steps})},
        'capabilities':{'observation':'SUPERVISED_VERIFIED','source_readback':'SUPERVISED_VERIFIED',
            'native_workflow':'AUTONOMOUS_VERIFIED_IN_AUTHORIZED_HOST' if native_completed else 'IMPLEMENTED_UNVERIFIED',
            'dashboard_native_authorization':'CHECK_CURRENT_HOST','local_research':'AUTONOMOUS_VERIFIED' if completed else 'IMPLEMENTED_UNVERIFIED',
            'independent_validation':'BLOCKED','strategy_promotion':'BLOCKED'},
        'latest_findings':[{'job':j['id'],'objective':j['objective'],'state':j['state'],'summary':j.get('decision_summary'),
           'cards':[finding_card(j,e) for e in j['experiments'] if e.get('card')]} for j in measured[:6]],
        'next_action':'Run one budgeted MNQ objective; native mode requires an authorized desktop host. Resolve native callback ambiguity before promotion.'}
