import hashlib
import json
import pytest
from pydantic import ValidationError
from src.research import tradingview_desktop as tv

@pytest.mark.parametrize('payload', [{'action':'click'}, {'action':'open','url':'https://example.com'}, {'action':'order'}, {'action':'observe','path':'/private'}])
def test_action_scope(payload):
    with pytest.raises(ValidationError): tv.DesktopAction.model_validate(payload)

def test_missing_helper(monkeypatch,tmp_path):
    monkeypatch.setattr(tv,'BRIDGE',tmp_path/'missing')
    result=tv.invoke('observe')
    assert result['native_execution_connected'] is False
    assert result['error']

def test_blocked_receipt(monkeypatch,tmp_path):
    monkeypatch.setattr(tv,'HOME',tmp_path)
    monkeypatch.setattr(tv,'invoke',lambda _: {'error':'Accessibility required','running':True})
    receipt=tv.execute(tv.DesktopAction(action='observe'))
    assert receipt['outcome']=='blocked'
    assert not receipt['research_execution_performed']
    path=tmp_path/receipt['id']/'receipt.json'
    assert hashlib.sha256(path.read_bytes()).hexdigest()==path.with_suffix('.sha256').read_text().strip()
    assert (path.parent/'registration.json').is_file()

def test_open_requires_postcondition(monkeypatch,tmp_path):
    monkeypatch.setattr(tv,'HOME',tmp_path)
    calls=[]
    def invoke(action):
        calls.append(action)
        return {'running':False} if action=='observe' else {'requested':'open'}
    monkeypatch.setattr(tv,'invoke',invoke)
    receipt=tv.execute(tv.DesktopAction(action='open'))
    assert calls==['open','observe']
    assert receipt['outcome']=='blocked'

def test_ai_rejects_out_of_scope(monkeypatch):
    from src.ai import local_provider
    monkeypatch.setattr(local_provider,'generate',lambda *a,**k: ({'action':'open'},{}))
    with pytest.raises(ValueError,match='unauthorized'): tv.ai_observe()

def test_ai_dispatches_observation(monkeypatch,tmp_path):
    from src.ai import local_provider
    monkeypatch.setattr(tv,'HOME',tmp_path)
    monkeypatch.setattr(local_provider,'generate',lambda *a,**k: ({'action':'observe'},{'eval_count':4}))
    monkeypatch.setattr(tv,'invoke',lambda _: {'running':True,'accessibility':True})
    result=tv.ai_observe()
    assert result['actor']=='local_ai'
    assert result['outcome']=='observed'
    assert result['parity_established'] is False

def test_capture_saves_hashed_image(monkeypatch,tmp_path):
    import base64
    monkeypatch.setattr(tv,'HOME',tmp_path)
    monkeypatch.setattr(tv,'invoke',lambda _: {'captures':[{'title':'TradingView','png_base64':base64.b64encode(b'png-test').decode()}],'verified':True})
    result=tv.execute(tv.DesktopAction(action='capture'))
    capture=result['observed']['captures'][0]
    from pathlib import Path
    assert Path(capture['path']).read_bytes()==b'png-test'
    assert capture['sha256']==hashlib.sha256(b'png-test').hexdigest()
    assert 'png_base64' not in capture

def test_observer_manifest_rejects_change(monkeypatch,tmp_path):
    app=tmp_path/'Observer.app'; executable=app/'Contents/MacOS/bridge'
    executable.parent.mkdir(parents=True);executable.write_bytes(b'original')
    manifest=tmp_path/'manifest.json'
    manifest.write_text(json.dumps({'Contents/MacOS/bridge':hashlib.sha256(b'original').hexdigest()}))
    monkeypatch.setattr(tv,'BRIDGE',executable);monkeypatch.setattr(tv,'MANIFEST',manifest)
    tv.verify_bridge()
    executable.write_bytes(b'changed')
    with pytest.raises(ValueError,match='integrity'):tv.verify_bridge()

def test_empty_capture_is_blocked(monkeypatch,tmp_path):
    monkeypatch.setattr(tv,'HOME',tmp_path)
    monkeypatch.setattr(tv,'invoke',lambda _: {'captures':[],'verified':False})
    assert tv.execute(tv.DesktopAction(action='capture'))['outcome']=='blocked'

def test_capture_download_rejects_tampering(monkeypatch,tmp_path):
    import base64
    monkeypatch.setattr(tv,'HOME',tmp_path)
    monkeypatch.setattr(tv,'invoke',lambda _: {'captures':[{'png_base64':base64.b64encode(b'png').decode()}],'verified':True})
    result=tv.execute(tv.DesktopAction(action='capture'))
    path=tv.capture_path(result['id'],0)
    path.write_bytes(b'tampered')
    with pytest.raises(ValueError,match='Image integrity'):tv.capture_path(result['id'],0)
    with pytest.raises(ValueError):tv.capture_path('../private',0)


def test_demo_evidence_tampering_cannot_claim_verified_result(monkeypatch, tmp_path):
    monkeypatch.setattr(tv, 'ROOT', tmp_path)
    monkeypatch.setattr(tv, 'DEMO_HOME', tmp_path/'demo')
    evidence=tmp_path/'trade.csv'; evidence.write_text('real native export')
    folder=tmp_path/'demo'/'one'; folder.mkdir(parents=True)
    data={'status':'verified_native_demo','artifacts':[{'path':'trade.csv','sha256':hashlib.sha256(evidence.read_bytes()).hexdigest()}]}
    raw=json.dumps(data).encode()
    (folder/'receipt.json').write_bytes(raw)
    (folder/'receipt.sha256').write_text(hashlib.sha256(raw).hexdigest())
    assert tv.verified_demo()==data
    evidence.write_text('changed')
    assert tv.verified_demo() is None


def test_supervised_evidence_never_enables_automation(monkeypatch,tmp_path):
    monkeypatch.setattr(tv,'HOME',tmp_path)
    monkeypatch.setattr(tv,'invoke',lambda _: {'accessibility':True,'native_execution_connected':False})
    monkeypatch.setattr(tv,'verified_demo',lambda: {'status':'verified_native_demo','trades':1})
    result=tv.status()
    assert result['supervised_demo']['trades']==1
    assert result['native_execution_connected'] is False
    assert result['research_actions']['pine_compile']=='unverified'
