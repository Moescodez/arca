import json
import math
from pathlib import Path
import pytest
from pydantic import ValidationError
from src.research import tradingview_workflow as native
from src.research.candidate_intelligence import evaluate
from src.research import local_brain as brain

CSV='Trade number,Type,Date and time,Signal,Price USD,Size (qty),Net PnL USD,Commission USD\n1,Entry long,2025-08-11 10:15,Entry,23746.25,1,-142.72,1.22\n1,Exit long,2025-08-11 14:00,Protect,23675.5,1,-142.72,1.22\n'

@pytest.fixture(autouse=True)
def isolated_freeze_flag(monkeypatch,tmp_path):
    # These tests use fakes for TradingView, so the owner's live freeze file is not their input.
    monkeypatch.setattr(native,'FREEZE',tmp_path/'absent-freeze-flag')

def test_owner_freeze_refuses_before_any_ui_or_evidence(monkeypatch,tmp_path):
    flag=tmp_path/'frozen';flag.touch();home=tmp_path/'jobs';home.mkdir()
    monkeypatch.setattr(native,'FREEZE',flag);monkeypatch.setattr(native,'HOME',home)
    monkeypatch.setattr(native,'Session',lambda *_:pytest.fail('Must not touch workspace'))
    with pytest.raises(native.NativeBlocked,match='frozen'):native.run('frozen')
    assert not list(home.iterdir())

def test_native_export_cost_arithmetic():
    result=native.parse_export(CSV)
    assert result['net_profit']==-142.72
    assert result['commission_usd']==1.22
    with pytest.raises(ValueError,match='arithmetic'):native.parse_export(CSV.replace('-142.72','140'))

def test_native_export_rejects_nan_and_missing_pair():
    with pytest.raises(ValueError):native.parse_export(CSV.replace('-142.72','nan'))
    with pytest.raises(ValueError):native.parse_export('\n'.join(CSV.splitlines()[:2]))

def test_unregistered_native_preset_never_reaches_ui(monkeypatch,tmp_path):
    monkeypatch.setattr(native,'HOME',tmp_path)
    with pytest.raises(ValueError,match='Unregistered'):native.run('test','shell:rm')
    assert not list(tmp_path.iterdir())

def test_missing_host_authorization_records_block_without_ui(monkeypatch,tmp_path):
    monkeypatch.setattr(native,'HOME',tmp_path)
    monkeypatch.setattr(native,'preflight',lambda:{'available':False,'reason':'Host authorization missing'})
    monkeypatch.setattr(native.w,'binding',lambda:{'sha256':'data'})
    monkeypatch.setattr(native,'Session',lambda *_:pytest.fail('Must not touch workspace'))
    with pytest.raises(native.NativeBlocked):native.run('test')
    outcome=json.loads((tmp_path/'test/outcome.json').read_text())
    assert outcome['restored'] is True
    assert outcome['state']=='blocked'

def test_native_failure_restores_without_claiming_success(monkeypatch,tmp_path):
    monkeypatch.setattr(native,'HOME',tmp_path)
    monkeypatch.setattr(native,'preflight',lambda:{'available':True})
    monkeypatch.setattr(native.w,'binding',lambda:{'sha256':'data'})
    events=[]
    class Session:
        steps=[]
        def __init__(self,*args,**kwargs):pass      # the workflow passes preset= since bac7f65e
        def begin(self):events.append('begin')
        def open_layout(self):raise RuntimeError('Stale selector')
        def restore_editor(self):events.append('restore_editor')
        def restore(self):events.append('restore');return True
    monkeypatch.setattr(native,'Session',Session)
    with pytest.raises(native.NativeBlocked):native.run('test')
    assert events==['begin','restore_editor','restore']
    assert json.loads((tmp_path/'test/outcome.json').read_text())['autonomous'] is False

def test_lookahead_warning_cannot_promote():
    assessment=native.lookahead_assessment()
    assert assessment['status']=='POTENTIALLY_CONTAMINATED'
    assert assessment['promotion_allowed'] is False
    result={'net_profit':100,'trades':[{'net_usd':100}],'monthly_net':{},'funded_status':'NOT_ESTABLISHED'}
    review=evaluate(result,90,native_warning=True)
    assert review['disposition']=='INCONCLUSIVE'
    assert review['promotion_allowed'] is False
    assert review['win_rate_wilson_95'][0]<.5

def test_nonfinite_model_metrics_rejected():
    with pytest.raises(ValidationError):brain.ToolDecision(tool='finish',explanation='test',observed_net_usd=math.nan)


def test_no_trades_is_inconclusive_not_a_failed_trading_sample():
    result={'net_profit':0,'trades':[],'monthly_net':{}}
    review=evaluate(result,0)
    assert review['disposition']=='INCONCLUSIVE'
    assert review['win_rate'] is None
    assert review['expectancy_usd'] is None


def test_positive_base_with_negative_cost_stress_fails_economics():
    result={'net_profit':100,'trades':[{'net_usd':100}],'monthly_net':{'2025-01':100}}
    review=evaluate(result,-10)
    assert review['disposition']=='FAILED_ECONOMICS'
    assert review['promotion_allowed'] is False

def test_blocked_native_restores_signal_handler_and_seals_evidence(monkeypatch,tmp_path):
    import signal
    monkeypatch.setattr(native,'HOME',tmp_path)
    monkeypatch.setattr(native,'preflight',lambda:{'available':False,'reason':'Host authorization missing'})
    monkeypatch.setattr(native.w,'binding',lambda:{'sha256':'data'})
    before=signal.getsignal(signal.SIGTERM)
    with pytest.raises(native.NativeBlocked):native.run('sealed')
    assert signal.getsignal(signal.SIGTERM)==before
    folder=tmp_path/'sealed'
    manifest=json.loads((folder/'evidence-inventory.json').read_text())
    assert manifest['outcome.json']==native.w.sha(folder/'outcome.json')
    assert manifest['registration.json']==native.w.sha(folder/'registration.json')
    assert any(name.startswith('tool-source/') for name in manifest)

def test_scorecard_does_not_count_partial_native_job_as_end_to_end(monkeypatch,tmp_path):
    from src.research import autonomy_scorecard as score
    monkeypatch.setattr(native,'HOME',tmp_path)
    job={'id':'job','state':'failed','autonomy_measurement_version':1,'objective':'MNQ fixture',
         'agent_steps':[{'tool':'run_experiment','result':{'blocked':'restoration'}}],
         'experiments':[],'elapsed_seconds':1}
    monkeypatch.setattr(score.c,'jobs',lambda:[job])
    folder=tmp_path/'job';folder.mkdir()
    native.w.write(folder/'outcome.json',{'state':'completed','autonomous':True,'restored':True,
        'steps':[{'operation':'disposable_window','outcome':'verified'}]})
    (folder/'outcome.sha256').write_text(native.w.sha(folder/'outcome.json'))
    result=score.scorecard()
    assert result['native_tool_completions']==1
    assert result['end_to_end_native_experiments']==0
    assert result['tool_success']=={'successful':0,'attempted':1}
    assert result['capabilities']['native_workflow']=='IMPLEMENTED_UNVERIFIED'


def test_scorecard_restoration_failure_is_in_denominator(monkeypatch,tmp_path):
    from src.research import autonomy_scorecard as score
    monkeypatch.setattr(native,'HOME',tmp_path)
    monkeypatch.setattr(score.c,'jobs',lambda:[])
    folder=tmp_path/'job';folder.mkdir()
    native.w.write(folder/'outcome.json',{'state':'blocked','autonomous':False,'restored':False,
        'steps':[{'operation':'disposable_window','outcome':'verified'},{'operation':'restore_editor','outcome':'blocked'}]})
    (folder/'outcome.sha256').write_text(native.w.sha(folder/'outcome.json'))
    result=score.scorecard()['workspace_recovery']
    assert result['attempted']==1 and result['verified']==0

def test_native_exit_position_must_match_entry():
    with pytest.raises(ValueError,match='side/quantity'):
        native.parse_export(CSV.replace('23675.5,1,','23675.5,2,'))
    with pytest.raises(ValueError,match='side/quantity'):
        native.parse_export(CSV.replace('Exit long','Exit short'))


def test_pending_prior_restoration_is_not_reported_as_restored(monkeypatch,tmp_path):
    monkeypatch.setattr(native,'HOME',tmp_path)
    monkeypatch.setattr(native,'preflight',lambda:{'available':False,'pending_restoration':True,'reason':'Restore prior session first'})
    monkeypatch.setattr(native.w,'binding',lambda:{'sha256':'data'})
    with pytest.raises(native.NativeBlocked):native.run('pending')
    result=json.loads((tmp_path/'pending/outcome.json').read_text())
    assert result['restored'] is False and result['ui_mutated'] is False
