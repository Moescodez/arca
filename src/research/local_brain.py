"""Local model chooses schema-limited tools; deterministic engine owns all economics."""
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import uuid
from pydantic import BaseModel,ConfigDict,Field
from src.research import futures_controller as c
from src.backtest import research_workbench as w
from src.ai import local_provider as model

class ToolDecision(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    tool:str=Field(max_length=40)
    argument:str=Field(default='',max_length=300)
    explanation:str=Field(max_length=600)
    observed_trade_count:int|None=None
    observed_net_usd:float|None=None

TOOLS={
 'inspect_catalog':'Inspect the admitted MNQ dataset, eligibility and data exclusions.',
 'search_memory':'Search prior results, failure history, native rankings and parity evidence. Argument: short query.',
 'list_candidates':'List exact permitted experiment IDs; local scope includes native prior evidence. No new strategy rules.',
 'run_experiment':'Register then execute exactly one candidate ID from list_candidates. Argument: exact ID.',
 'inspect_result':'Read trade examples, deterministic cost/risk review and limitations for the last executed result.',
 'finish':'Save evidence-grounded outcome and a next-question recommendation. Argument: next question, not a tool command.',
 'request_approval':'Stop for unsupported data, strategy, code or permission changes. Argument: concise requirement.'}

def memory_search(query='MNQ'):
    # Explicit sources only. Never crawl arbitrary report trees or sealed partitions.
    documents=[]
    for row in w.saved():documents.append({'id':row['id'],'kind':'result','text':json.dumps(row)})
    from src.backtest.research_evidence import PARITY,digest
    if PARITY.exists():
        if digest(PARITY)!=PARITY.with_suffix('.sha256').read_text().strip():raise ValueError('Parity integrity mismatch')
        p=w.read(PARITY);documents.append({'id':'execution_parity','kind':'discrepancy','text':json.dumps({'status':p['status'],'checks':p['checks'],'root_cause_limit':p['root_cause_limit']})})
    for job in c.jobs():
        documents.append({'id':job['id'],'kind':'research_history','text':json.dumps({'objective':job['objective'],'state':job['state'],'experiments':[{'config':e['config'],'state':e['state'],'card':e.get('card')} for e in job['experiments']]})})
    with c.connect() as db:
        db.execute('CREATE TABLE IF NOT EXISTS knowledge (id TEXT PRIMARY KEY, kind TEXT, text TEXT)')
        for d in documents:db.execute('INSERT OR REPLACE INTO knowledge VALUES (?,?,?)',(d['id'],d['kind'],d['text']))
        terms=re.findall(r'[a-zA-Z0-9_]+',query.lower())[:8]
        # Bound retrieval and snippets; no filesystem paths accepted as queries.
        rows=[dict(r) for r in db.execute('SELECT * FROM knowledge')]
    rows.sort(key=lambda r:sum(r['text'].lower().count(t) for t in terms),reverse=True)
    return {'indexed':len(rows),'matches':[{'id':r['id'],'kind':r['kind'],'excerpt':r['text'][:650]} for r in rows[:3]],'scope':'Existing admitted-development evidence only; original reports unchanged'}

def candidates(job):
    if job['budget']['mode']=='native_development':
        from src.research import tradingview_workflow as native
        return [{'id':native.PRESET,'request':{'instrument':'MNQ','timeframe':15,'htf':60,'family':'OR_RETEST','exit':'2R','dataset':w.DATASET,'mode':'local_replay'},'unanswered':'Bounded native tool-transfer demonstration; warning retained, promotion prohibited; local fallback if native preflight fails'}]
    if job.get('review_result_id'):
        result=w.load_saved(w.OUTPUT/job['review_result_id']/'result.json')
        return [{'id':result['config']['id'],'request':result['request'],'saved_result_id':result['id'],'unanswered':'Complete a factual interpretation of already executed research; no new backtest or new evidence'}]
    consumed=set()
    for previous in c.jobs():
        for e in previous['experiments']:
            if e['request']['mode']==job['budget']['mode']:
                consumed.add((e['request']['family'],e['request']['timeframe'],e['request']['exit']))
    rows=[]
    for tf in (5,15):
        for family in w.FAMILIES:
            for exit_name in ('2R','3R'):
                if (family,tf,exit_name) in consumed:continue
                request={'instrument':'MNQ','timeframe':tf,'htf':60,'family':family,'exit':exit_name,'dataset':w.DATASET,'mode':job['budget']['mode']}
                native=w.native_result(w.config_for({**request,'mode':'reuse_verified'}))
                rows.append({'id':w.config_for(request)['id'],'request':request,'native_prior_net':native['net_profit'],'native_prior_stress':native['runs']['3']['verified_net_usd'],
                             'unanswered':'Local implementation economics/risk remain unreviewed by controller' if request['mode']=='local_replay' else 'Controller evidence review not yet registered',
                             'caveat':'Known development evidence, not fresh validation; no parity claim'})
    return rows

def persist(job):
    with c.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        old=json.loads(db.execute('SELECT payload FROM jobs WHERE id=?',(job['id'],)).fetchone()[0])
        if old['state'] in ('paused','cancelled'):raise InterruptedError(old['state'])
        c.save(db,job)
    w.write(c.HOME/job['id']/'agent_checkpoint.json',job)

def submit(body):
    if not body['approved']:raise ValueError('Approve bounded local model and experiment budget first')
    if 'mnq' not in body['objective'].lower():raise ValueError('Only registered MNQ scope is available; other markets require approval and engineering')
    info=w.binding();runtime=model.status()
    if runtime['state']!='local_ready':raise ValueError('Local model unavailable; no paid fallback')
    review=body.get('review_result_id')
    if review:
        if not re.fullmatch(r'[a-f0-9]{24}',review):raise ValueError('Invalid saved result')
        saved=w.load_saved(w.OUTPUT/review/'result.json')
        if saved['request']['mode']!=body['mode']:raise ValueError('Saved result mode must match approved scope')
    identity=uuid.uuid4().hex
    job={'id':identity,'state':'waiting','due':time.time()+body['delay_minutes']*60,'objective':body['objective'],'budget':body,
         'backend':'local_ai','autonomy_measurement_version':1,'human_interventions':0,'launch_context':body.get('launch_context','dashboard'),'review_result_id':review,'events':[],'experiments':[],'cursor':0,'elapsed_seconds':0,'agent_steps':[],
         'dataset_sha256':info['sha256'],'controller_sha256':w.sha(c.__file__),'brain_sha256':w.sha(__file__),
         'provider_sha256':w.sha(model.__file__),'model_digest':runtime['installed']['digest'],
         'api_spend_usd':0,'broker_execution_enabled':False,'independent_validation':'NOT_ESTABLISHED'}
    from src.research import candidate_intelligence
    job['evaluation_sha256']=w.sha(candidate_intelligence.__file__)
    if body['mode']=='native_development':
        from src.research import tradingview_workflow as native
        job['native_workflow_sha256']=w.sha(native.__file__)
        job['native_tool_bindings']=native.code_bindings()
    c.event(job,'waiting','Approved local AI loop; no inference has run yet')
    folder=c.HOME/identity;folder.mkdir(parents=True)
    w.write(folder/'registration.json',job);(folder/'registration.sha256').write_text(w.sha(folder/'registration.json'))
    for source in (Path(__file__),Path(c.__file__),Path(model.__file__)):(folder/source.name).write_bytes(source.read_bytes())
    with c.connect() as db:c.save(db,job)
    return job

def allowed(job):
    done={s['tool'] for s in job['agent_steps'] if 'result' in s}
    if 'inspect_catalog' not in done:return ['inspect_catalog','request_approval']
    if 'search_memory' not in done:return ['search_memory','request_approval']
    if 'list_candidates' not in done:return ['list_candidates','request_approval']
    if job['experiments'] and job['experiments'][-1]['state']=='completed':
        if 'inspect_result' not in done:return ['inspect_result','request_approval']
        return ['finish','request_approval']
    return ['run_experiment','request_approval']

def tool(job,decision):
    name=decision.tool
    if name not in allowed(job):raise ValueError('Tool not authorized at this checkpoint')
    if name=='inspect_catalog':return w.catalog()
    if name=='search_memory':return memory_search(decision.argument or 'MNQ')
    if name=='list_candidates':return [{k:v for k,v in x.items() if k!='request'} for x in candidates(job)]
    if name=='run_experiment':
        if job['budget']['mode']=='native_development':return native_experiment(job,decision)
        if len(job['experiments'])>=job['budget']['max_experiments']:raise ValueError('Experiment budget exhausted')
        options=candidates(job);selected=next((x for x in options if x['id']==decision.argument),None)
        if not selected:raise ValueError('Candidate not permitted or already attempted')
        exp={'config':w.config_for(selected['request']),'request':selected['request'],'state':'registered',
             'hypothesis':f"Test {selected['id']} net economics on admitted development evidence after configured costs; independent validation is not established",
             'model_selection_explanation_unverified':decision.explanation,'acceptance':'Positive net and predefined stress evidence required for exploratory priority; never independent validation',
             'identity':{'data_sha256':job['dataset_sha256'],'spec_sha256':w.sha(w.STUDY/'STRATEGY_SPECIFICATIONS.md'),'source_sha256':w.sha(w.__file__),'execution_sha256':w.sha(w.execution.__file__)},
             'routing':{'native':'Reuse verified native prior results','external':'Existing admitted MNQ development snapshot only','unsupported':'Native parity and independent funded survival'}}
        job['experiments'].append(exp);persist(job)
        path=c.HOME/job['id']/f'experiment-{len(job["experiments"])-1}.json'
        w.write(path,exp);path.with_suffix('.sha256').write_text(w.sha(path))
        # Model unloaded during numerical work, reducing simultaneous memory demand.
        model.unload()
        result=w.load_saved(w.OUTPUT/job['review_result_id']/'result.json') if job.get('review_result_id') else w.run(selected['request']);card=c.make_card(result,selected['request']['mode']=='reuse_verified')
        exp.update(state='completed',card=card,cache_hit=bool(job.get('review_result_id')) or result.get('cache_hit',False));job['cursor']+=1;persist(job)
        return card
    if name=='inspect_result':
        exp=job['experiments'][-1];result=w.load_saved(w.OUTPUT/exp['card']['result_id']/'result.json')
        if result['request']['mode']=='local_replay' and job['budget'].get('adverse_cost_scenario',False):
            from src.research.candidate_intelligence import stress_review,evaluate
            stress=stress_review(result,c.HOME/job['id']/'stress')
            exp['card']['stress_net']=stress['net_profit']
            exp['card']['candidate_review']=evaluate(result,stress['net_profit'],native_warning=bool(exp.get('native_comparison')))
            exp['card']['disposition']=exp['card']['candidate_review']['disposition']
            exp['card']['checks']['cost_stress']='LOCAL_3_TICK_ADVERSE_RUN'
            exp['card']['reasoning']=f"Observed net {result['net_profit']:.2f} across {len(result['trades'])} trades; registered 3-tick stress net {stress['net_profit']:.2f}. No independent validation. Closed-trade drawdown is not intratrade survival."
            persist(job)
        return {'card':exp['card'],'trade_examples':result['trades'][:3],'monthly_net':result['monthly_net'],'native_comparison':exp.get('native_comparison'),'candidate_review':exp['card'].get('candidate_review')}
    if name=='request_approval':
        c.event(job,'awaiting_approval',decision.argument or decision.explanation);job['approval_required']=decision.argument
        return {'action':'Stopped; model has no authority to change scope or code'}
    if name=='finish':
        if not job['experiments'] or any(e['state']!='completed' for e in job['experiments']):raise ValueError('No verified completed experiment')
        card=job['experiments'][-1]['card']
        if decision.observed_trade_count!=card['trades'] or decision.observed_net_usd is None or abs(decision.observed_net_usd-card['net_profit'])>.005:raise ValueError('Reported counts/net must equal deterministic card; correct your summary')
        counts=re.findall(r'(\d+)\s+trades',decision.explanation.lower())
        if any(int(n)!=card['trades'] for n in counts):raise ValueError('Trade count in prose contradicts engine evidence')
        if '?' not in decision.argument or not any(t in decision.argument.lower() for t in ('mnq','slippage','cost','parity','risk','stress','drawdown','contract')):raise ValueError('Recommend a specific research question tied to evidence, not generic tool instructions')
        job['model_interpretation_unverified']=decision.explanation
        job['decision_summary']=(f"Observed net ${card['net_profit']:.2f} across {card['trades']} trades; adverse-cost net {card.get('stress_net')}. "
                                 f"Disposition: {card.get('candidate_review',{}).get('disposition','INCONCLUSIVE')}. Exploratory only; independent validation and parity are not established.")
        comparison=job['experiments'][-1].get('native_comparison')
        if comparison:job['decision_summary']+=f" Native: {comparison['native_trades']} trades, ${comparison['native_net']:.2f}; {comparison['status']}. Native look-ahead warning remains potentially contaminated."
        job['decision_summary_origin']='DETERMINISTIC_EVIDENCE; model prose retained separately as unverified'
        job['summary_checks']={'trade_count':'MATCHED','net_profit':'MATCHED','prose':'MODEL_INTERPRETATION_OTHER_CLAIMS_UNVERIFIED'}
        job['recommendation']={'question':decision.argument,'execution':'NOT_SCHEDULED_REQUIRES_NEW_BUDGET','classification':'MODEL_SUGGESTION_NOT_EVIDENCE'}
        c.event(job,'completed','Model interpreted deterministic results; report saved with evidence and next question')
        return {'saved':True,'authoritative_findings':[e['card'] for e in job['experiments']]}

def native_experiment(job,decision):
    from src.research import tradingview_workflow as native
    from src.research.candidate_intelligence import evaluate
    if job['experiments']:raise ValueError('One native attempt per approved job; never retry blindly')
    if decision.argument!=native.PRESET:raise ValueError('Native preset not registered')
    selected=candidates(job)[0]
    exp={'config':w.config_for(selected['request']),'request':selected['request'],'state':'registered',
         'native_preset':native.PRESET,'native_source_sha256':native.SOURCE_SHA,
         'acceptance':'Development evidence only; unresolved warning prohibits promotion',
         'routing':{'native':'Bounded native development operation','external':'Admitted local snapshot only','unsupported':'Independent validation, precise parity and actual funded survival'}}
    job['experiments'].append(exp);persist(job)
    path=c.HOME/job['id']/'experiment-0.json';w.write(path,exp);path.with_suffix('.sha256').write_text(w.sha(path))
    model.unload();native_result=None
    try:native_result=native.run(job['id'])
    except native.NativeBlocked as exc:
        exp['native_failure']=str(exc)
        outcome=native.HOME/job['id']/'outcome.json'
        detail=w.read(outcome) if outcome.exists() else {}
        if not detail.get('restored',False):
            c.event(job,'blocked','Native restoration not verified; local fallback withheld');persist(job);return {'blocked':str(exc)}
        exp['fallback']='AUTHORIZED_LOCAL_REPLAY'
    if c.get(job['id'])['state'] in ('paused','cancelled'):raise InterruptedError('Research stopped; restoration retained')
    local=w.run(selected['request']);card=c.make_card(local,False)
    if native_result:
        actual=native_result['result']
        exp['native_comparison']={'native_net':actual['net_profit'],'native_trades':len(actual['trades']),
            'local_net':local['net_profit'],'local_trades':len(local['trades']),
            'status':'DISCREPANCY' if actual['net_profit']!=local['net_profit'] or len(actual['trades'])!=len(local['trades']) else 'AGGREGATES_MATCH_ONLY_NOT_PARITY',
            'known_differences':['continuous versus explicit contracts','native resting limit versus local IOC','native final 30-minute hourly stub versus full local hours','intrabar modeling differences'],
            'native_trade_examples':actual['trades'][:3],'source':str(native.HOME/job['id']/'outcome.json')}
        card.update(native_result=actual,native_assessment=native_result['assessment'],native_restored=True)
    card['candidate_review']=evaluate(local,stress_net=None,native_warning=bool(native_result))
    exp.update(state='completed',card=card,cache_hit=local.get('cache_hit',False));job['cursor']+=1;persist(job)
    return card


def build_prompt(job,choices,schema):
    recent=job['agent_steps'][-1:]
    if recent and recent[0].get('error'):
        prior=next((s for s in reversed(job['agent_steps'][:-1]) if 'result' in s),None)
        if prior:recent=[prior,*recent]
    history=[{'tool':s['tool'],'argument':s.get('argument'),'result':s.get('result'),'error':s.get('error')} for s in recent]
    prompt=json.dumps({'objective':job['objective'],'scope':job['budget']['mode'],'policy':'Use only listed tools. This is reused development research. Never claim parity or independent validation. Choose exactly one permitted candidate. Brief explanations, no hidden reasoning. At finish fill observed_trade_count and observed_net_usd exactly from the deterministic card and recommend a specific evidence-linked research question ending in a question mark. Correct any prior tool error. Do not execute recommendations.',
                       'available_tools':{x:TOOLS[x] for x in choices},'schema':schema,'history':history},default=str)
    return prompt

def run(identity):
    parent=os.getppid()
    def guard():
        while True:
            time.sleep(.5)
            if os.getppid()!=parent:os._exit(75)
    threading.Thread(target=guard,daemon=True).start()
    job=c.get(identity);folder=c.HOME/identity
    registered=folder/'registration.json'
    if w.sha(registered)!=registered.with_suffix('.sha256').read_text():raise ValueError('Registration integrity mismatch')
    original=w.read(registered)
    if job['budget']!=original['budget']:raise ValueError('Approved budget changed')
    if any(w.sha(path)!=job[key] for path,key in [(c.__file__,'controller_sha256'),(__file__,'brain_sha256'),(model.__file__,'provider_sha256')]):raise ValueError('Agent code changed; new approval required')
    from src.research import candidate_intelligence
    if job.get('evaluation_sha256') and w.sha(candidate_intelligence.__file__)!=job['evaluation_sha256']:raise ValueError('Candidate evaluation changed since registration')
    if job['budget']['mode']=='native_development':
        from src.research import tradingview_workflow as native
        if job.get('native_tool_bindings') and job['native_tool_bindings']!=native.code_bindings():raise ValueError('Native helper changed since registration')
        if w.sha(native.__file__)!=job['native_workflow_sha256']:raise ValueError('Native tool changed since registration')
    if model.status()['installed']['digest']!=job['model_digest']:raise ValueError('Model changed since approval')
    info=w.binding()
    if info['sha256']!=job['dataset_sha256']:raise ValueError('Data changed')
    if (w.ROOT/info['snapshot']).stat().st_size>job['budget']['max_data_mb']*1024**2:raise ValueError('Input data budget exceeded')
    # Interrupted registered execution resumes exact preset, never substitutes another.
    if job['experiments'] and job['experiments'][-1]['state']=='registered':
        exp=job['experiments'][-1]
        registered_exp=folder/f'experiment-{len(job["experiments"])-1}.json'
        if w.sha(registered_exp)!=registered_exp.with_suffix('.sha256').read_text() or w.read(registered_exp)!=exp:raise ValueError('Experiment checkpoint integrity mismatch')
        if w.sha(w.__file__)!=exp['identity']['source_sha256'] or w.sha(w.execution.__file__)!=exp['identity']['execution_sha256']:raise ValueError('Registered execution source changed')
        if job['budget']['mode']=='native_development':raise ValueError('Interrupted native workflow requires recovery inspection; automatic replay forbidden')
        result=w.run(exp['request']);exp.update(state='completed',card=c.make_card(result,exp['request']['mode']=='reuse_verified'));job['cursor']+=1;persist(job)
    for _ in range(len(job['agent_steps']),job['budget']['max_model_calls']):
        choices=allowed(job);schema=ToolDecision.model_json_schema();schema['properties']['tool']['enum']=choices
        schema['required']=['tool','argument','explanation']
        if 'finish' in choices:
            schema['required']+=['observed_trade_count','observed_net_usd']
            schema['properties']['observed_trade_count']={'type':'integer'}
            schema['properties']['observed_net_usd']={'type':'number'}
            schema['properties']['argument']['enum']=['Does the MNQ preset remain positive under higher commission and slippage costs?', 'Which contract, hourly-signal and fill differences explain local versus native MNQ results?', 'What independent MNQ evidence is required before any validation claim?']
        else:
            schema['properties'].pop('observed_trade_count',None);schema['properties'].pop('observed_net_usd',None)
        if 'run_experiment' in choices:
            schema['properties']['argument']['enum']=[x['id'] for x in candidates(job)]+['APPROVAL_REQUIRED']
        prompt=build_prompt(job,choices,schema)
        if len(prompt)>12000:raise ValueError('Retrieved context exceeds safe budget')
        response,stats=model.generate(prompt,schema,job['budget']['max_output_tokens'])
        decision=ToolDecision.model_validate(response)
        signature=(decision.tool,decision.argument)
        if sum((s['tool'],s.get('argument',''))==signature for s in job['agent_steps'])>=2:raise ValueError('Repeated tool loop detected')
        step={**decision.model_dump(),'stats':stats,'at':time.time()}
        try:step['result']=tool(job,decision)
        except ValueError as exc:step['error']=str(exc)
        job['agent_steps'].append(step);persist(job)
        if job['state'] in ('completed','awaiting_approval','blocked'):return
    c.event(job,'blocked','Model call budget exhausted; no fabricated completion');persist(job)

if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--desktop-objective':
        import argparse
        parser=argparse.ArgumentParser(description='Bounded local-AI native research from an already-authorized desktop host')
        parser.add_argument('--desktop-objective',required=True);parser.add_argument('--approved',action='store_true')
        args=parser.parse_args()
        body={'objective':args.desktop_objective,'approved':args.approved,'mode':'native_development','max_experiments':1,'max_seconds':600,
              'max_model_calls':8,'max_output_tokens':384,'max_memory_mb':512,'max_data_mb':32,'delay_minutes':10080,
              'api_budget_usd':0,'adverse_cost_scenario':True,'launch_context':'authorized_desktop_cli'}
        job=submit(body);print(job['id'],flush=True);c.tick(job['id']);print(c.get(job['id'])['state'],flush=True)
    else:run(sys.argv[1])
