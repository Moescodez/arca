"""Separate provenance, reproducibility, parity and scientific validation status."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
PARITY=ROOT/'reports/futures/execution_parity/mnq_or_retest_5m_2r_v1/comparison.json'


def digest(path):return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def classification(result, result_sha256=None):
    native=result.get('status')=='REUSED_VERIFIED_NATIVE_RESULT'
    evidence={'origin':'VERIFIED_NATIVE_TRADINGVIEW_RESULT' if native else 'LOCAL_REPLAY_RESULT',
              'reproducibility':'NOT_ASSESSED','parity':'NOT_ASSESSED',
              'research_stage':'EXPLORATORY_STRATEGY','independent_validation':'NOT_ESTABLISHED',
              'independent_validation_label':'Independently validated strategy: no qualifying evidence',
              'meaning':'Native export verification, local reproducibility and independent strategy validation are separate claims.'}
    if PARITY.exists():
        if digest(PARITY)!=PARITY.with_suffix('.sha256').read_text().strip():raise ValueError('Parity receipt integrity check failed')
        comparison=json.loads(PARITY.read_text())
        local_match=(result.get('id')==comparison['local_result_id'] and result_sha256==comparison['local_result_sha256'])
        native_match=native and result.get('runs',{}).get('1',{}).get('sha256')==comparison['native_export_sha256']
        if local_match or native_match:
            evidence.update(parity='LOCAL_NATIVE_DISCREPANCY',comparison='/api/futures-research/parity',comparison_sha256=digest(PARITY))
        if local_match:
            evidence.update(origin='REPRODUCED_LOCAL_RESULT',reproducibility='EXACT_SAVED_SOURCE_REPRODUCED')
    return evidence


def load_saved(path):
    """Read immutable originals and a result-hash-bound annotation; never migrate in place."""
    path=Path(path);actual=digest(path)
    if actual!=path.with_suffix('.sha256').read_text().strip():raise ValueError('Saved result integrity check failed')
    result=json.loads(path.read_text())
    sidecar=path.parent/'evidence.json'
    if sidecar.exists():
        annotation=json.loads(sidecar.read_text())
        if annotation['result_sha256']!=actual or digest(sidecar)!=sidecar.with_suffix('.sha256').read_text().strip():raise ValueError('Evidence annotation integrity check failed')
        result['evidence']=annotation['evidence']
    else:result['evidence']=classification(result,actual)
    return result


def annotate(path):
    path=Path(path);actual=digest(path)
    if actual!=path.with_suffix('.sha256').read_text().strip():raise ValueError('Result integrity check failed')
    target=path.parent/'evidence.json'
    with target.open('x') as f:json.dump({'result_sha256':actual,'evidence':classification(json.loads(path.read_text()),actual)},f,indent=2)
    with target.with_suffix('.sha256').open('x') as f:f.write(digest(target)+'\n')
