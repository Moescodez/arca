import importlib.util
import json
from pathlib import Path
import pandas as pd
import pytest
from src.backtest import research_evidence as ev
from src.backtest import research_execution as ex
from src.backtest import research_workbench as w


def test_comparison_reconciles_every_trade_and_retains_native_time():
    p=json.loads(ev.PARITY.read_text())
    assert p['status']=='LOCAL_NATIVE_DISCREPANCY'
    assert p['local_reproduction']=='REPRODUCED_LOCAL_RESULT'
    assert sum(r['delta_net_usd'] for r in p['rows'])==pytest.approx(p['delta_net_usd'])
    assert p['rows'][0]['native']['exit'].endswith('15:40:00')
    assert p['rows'][0]['local']['exit_time'].endswith('15:45:00-04:00')
    assert p['rows'][2]['match']=='NATIVE_ONLY'
    assert p['rows'][2]['local'] is None


def test_scientific_status_is_not_inferred_from_positive_profit():
    result={'status':'REUSED_VERIFIED_NATIVE_RESULT','net_profit':100000}
    c=ev.classification(result)
    assert c['origin']=='VERIFIED_NATIVE_TRADINGVIEW_RESULT'
    assert c['independent_validation']=='NOT_ESTABLISHED'
    assert c['research_stage']=='EXPLORATORY_STRATEGY'
    assert c['parity']=='NOT_ASSESSED'


def test_reproduction_claim_binds_exact_result_digest():
    result={'id':'c5dd7941cb263526c7b9a3f8','status':'COMPLETED_LOCAL_REPLAY'}
    assert ev.classification(result,'wrong')['origin']=='LOCAL_REPLAY_RESULT'
    digest=json.loads(ev.PARITY.read_text())['local_result_sha256']
    assert ev.classification(result,digest)['origin']=='REPRODUCED_LOCAL_RESULT'


def test_saved_report_tamper_and_annotation_tamper_fail(tmp_path):
    p=tmp_path/'result.json';p.write_text('{"status":"COMPLETED_LOCAL_REPLAY"}')
    p.with_suffix('.sha256').write_text(ev.digest(p))
    ev.annotate(p);assert ev.load_saved(p)['evidence']['independent_validation']=='NOT_ESTABLISHED'
    side=tmp_path/'evidence.json';side.write_text(side.read_text().replace('NOT_ESTABLISHED','VALIDATED'))
    with pytest.raises(ValueError,match='annotation'):ev.load_saved(p)
    p.write_text('{}')
    with pytest.raises(ValueError,match='result integrity'):ev.load_saved(p)


def test_liquidity_gate_rejects_instead_of_changing_registered_size(monkeypatch):
    stamps=pd.date_range('2025-06-03 09:30',periods=390,freq='min',tz='America/New_York')
    minutes=pd.DataFrame({'session_end_date':'2025-06-03','selected_contract':'MNQM5','bar_start_et':stamps})
    signal={'session':'2025-06-03','signal_time':stamps[30].isoformat(),'direction':1,'limit':100,'stop':90,'prior5_volume':150,'signal_eligible':True}
    def forbidden(*args):raise AssertionError('Volume-rejected plan must not execute')
    monkeypatch.setattr(ex,'execute',forbidden)
    trades,decisions,*_=ex.run_config('MNQ',{'id':'test','tf':5},minutes,[signal],{'evaluation_sessions':['2025-06-03']},1)
    assert not trades and decisions[0]['planned_quantity']==10
    assert decisions[0]['disposition']=='LIQUIDITY_CAP_REJECTED'


def test_backup_is_scoped_additive_and_detects_tampering(tmp_path):
    spec=importlib.util.spec_from_file_location('backup',Path('scripts/backup_thesisforge.py'))
    b=importlib.util.module_from_spec(spec);spec.loader.exec_module(b)
    root=tmp_path/'source';(root/'src').mkdir(parents=True);(root/'src/a.py').write_text('print(1)')
    (root/'data/sealed').mkdir(parents=True);(root/'data/sealed/no.csv').write_text('do not copy')
    (root/'.env').write_text('secret');(root/'src/.env').write_text('secret')
    dest=b.backup(root,tmp_path/'backups');assert b.verify(dest)['files']==1
    assert not (dest/'files/data').exists() and not (dest/'files/.env').exists()
    assert (root/'data/sealed/no.csv').read_text()=='do not copy'
    (dest/'files/src/a.py').write_text('corrupt')
    with pytest.raises(ValueError,match='Backup mismatch'):b.verify(dest)
