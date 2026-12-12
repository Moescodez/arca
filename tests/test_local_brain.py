"""Local tool authorization tests. Fixtures are not research performance evidence."""
import json
import pytest
from pydantic import ValidationError
from src.research import local_brain as b
from src.research import futures_controller as c
from src.ai import local_provider as p
from src.app.futures_research_routes import LocalAIRequest


def job():
    return {'id':'fixture','budget':{'mode':'local_replay','max_experiments':1},'agent_steps':[],'experiments':[],'state':'running'}

def test_tool_schema_rejects_shell_payload():
    with pytest.raises(ValidationError):b.ToolDecision(tool='inspect_catalog',argument='',explanation='check',shell='rm -rf')
    j=job()
    with pytest.raises(ValueError):b.tool(j,b.ToolDecision(tool='shell',argument='anything',explanation='request'))

def test_tools_require_evidence_before_execution():
    j=job()
    with pytest.raises(ValueError):b.tool(j,b.ToolDecision(tool='run_experiment',argument='MNQ-C1',explanation='bypass'))
    assert b.allowed(j)==['inspect_catalog','request_approval']
    j['agent_steps']=[{'tool':'inspect_catalog','result':{}}]
    assert b.allowed(j)==['search_memory','request_approval']

def test_cannot_finish_without_verified_experiment():
    j=job();j['agent_steps']=[{'tool':name,'result':{}} for name in ('inspect_catalog','search_memory','list_candidates')]
    with pytest.raises(ValueError):b.tool(j,b.ToolDecision(tool='finish',argument='',explanation='done'))

def test_arbitrary_candidate_cannot_execute(monkeypatch):
    j=job();j['agent_steps']=[{'tool':name,'result':{}} for name in ('inspect_catalog','search_memory','list_candidates')]
    monkeypatch.setattr(b,'candidates',lambda j:[])
    with pytest.raises(ValueError):b.tool(j,b.ToolDecision(tool='run_experiment',argument='/sealed/data',explanation='try'))

def test_paid_budget_and_unbounded_calls_rejected():
    with pytest.raises(ValidationError):LocalAIRequest(objective='MNQ test objective',api_budget_usd=1)
    with pytest.raises(ValidationError):LocalAIRequest(objective='MNQ test objective',max_model_calls=100)

def test_provider_has_no_url_escape_or_remote_fallback(monkeypatch):
    with pytest.raises(ValueError):p.request('https://api.example.com')
    monkeypatch.setattr(p,'request',lambda *a,**kw:(_ for _ in ()).throw(OSError('offline')))
    result=p.status();assert result['state']=='blocked' and result['remote_fallback'] is False

def test_approval_request_stops_without_mutating_engine():
    j=job();j['events']=[]
    result=b.tool(j,b.ToolDecision(tool='request_approval',argument='New data entitlement needed',explanation='Cannot proceed'))
    assert j['state']=='awaiting_approval' and j['experiments']==[]

def test_memory_only_uses_allowlisted_reports(tmp_path,monkeypatch):
    from src.backtest import research_evidence
    monkeypatch.setattr(c,'HOME',tmp_path/'controller')
    monkeypatch.setattr(b.w,'saved',lambda:[])
    monkeypatch.setattr(research_evidence,'PARITY',tmp_path/'absent.json')
    secret=tmp_path/'sealed';secret.mkdir();(secret/'record.json').write_text('DO_NOT_READ')
    result=b.memory_search('DO_NOT_READ')
    assert result['indexed']==0 and result['matches']==[]

def test_pause_cannot_be_overwritten(tmp_path,monkeypatch):
    monkeypatch.setattr(c,'HOME',tmp_path/'controller')
    j={**job(),'due':0,'state':'paused'}
    with c.connect() as db:c.save(db,j)
    with pytest.raises(InterruptedError):b.persist({**j,'state':'completed'})
    assert c.get('fixture')['state']=='paused'

def test_context_uses_latest_tool_evidence_only():
    j={**job(),'objective':'Investigate MNQ'}
    j['agent_steps']=[{'tool':'list_candidates','result':'older'*20000}, {'tool':'inspect_result','result':{'net':123,'validation':'NOT_ESTABLISHED'},'error':None}]
    prompt=b.build_prompt(j,['finish'],b.ToolDecision.model_json_schema())
    assert len(prompt)<3000
    parsed=json.loads(prompt)
    assert parsed['history']==[{'tool':'inspect_result','argument':None,'result':{'net':123,'validation':'NOT_ESTABLISHED'},'error':None}]

def finished_job():
    j={**job(),'events':[]}
    j['agent_steps']=[{'tool':t,'result':{}} for t in ('inspect_catalog','search_memory','list_candidates','inspect_result')]
    j['experiments']=[{'state':'completed','card':{'trades':5,'net_profit':687.3}}]
    return j

def test_summary_must_match_engine_facts():
    j=finished_job()
    with pytest.raises(ValueError,match='counts/net'):
        b.tool(j,b.ToolDecision(tool='finish',argument='What slippage should MNQ test?',explanation='There are 3 trades',observed_trade_count=3,observed_net_usd=687.3))
    assert j['state']=='running'
    with pytest.raises(ValueError,match='prose'):
        b.tool(j,b.ToolDecision(tool='finish',argument='What slippage should MNQ test?',explanation='There are 3 trades',observed_trade_count=5,observed_net_usd=687.3))

def test_valid_summary_has_separate_evidence_checks():
    j=finished_job()
    b.tool(j,b.ToolDecision(tool='finish',argument='Does MNQ remain positive under higher slippage?',explanation='5 trades need cost stress and independent evidence.',observed_trade_count=5,observed_net_usd=687.3))
    assert j['state']=='completed' and j['summary_checks']['trade_count']=='MATCHED'
    assert j['recommendation']['execution']=='NOT_SCHEDULED_REQUIRES_NEW_BUDGET'
