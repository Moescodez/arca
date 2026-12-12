import json
import subprocess
import sys
from fractions import Fraction
from pathlib import Path

from src.research.evidence_gate import discovery_gate, multiplicity, validation_gate

ROOT = Path(__file__).resolve().parents[1]


def test_discovery_gate_uses_fair_increment_when_biased():
    tw = {'status': 'BIAS_SUSPECT', 'increment_paired': .10, 'increment_fair': -.01}
    g = discovery_gate(n=100, mean_r=.05, min_n=60, twins=tw)
    assert g['verdict'] == 'NOT_PROMOTED' and g['basis'].startswith('fair') and g['increment_paired_reported'] == .10
    assert discovery_gate(n=100, mean_r=.05, min_n=60, twins={**tw, 'status': 'COMPLETE'})['verdict'] == 'PROMOTE'
    assert discovery_gate(n=100, mean_r=.05, min_n=60, gross_mean_r=-.01, kill_on_gross=True)['verdict'] == 'KILL'
    assert discovery_gate(n=100, mean_r=.05, min_n=60, twins={**tw, 'status': 'COMPLETE'}, checks={'extra': False})['verdict'] == 'NOT_PROMOTED'


def test_validation_gate_holm_and_inconclusive():
    g = validation_gate(n=150, ps={'H1': .02, 'H2': .03}, positive_years=6, years_needed=5, cost_2x_mean_r=.05)
    assert g['verdict'] == 'SUPPORTED_FOR_FORWARD_PAPER' and abs(g['holm']['H1'] - .04) < 1e-12
    assert validation_gate(n=150, ps={'H1': .054, 'H2': .18}, positive_years=5, years_needed=5, cost_2x_mean_r=.1)['verdict'] == 'NOT_VALIDATED'
    assert validation_gate(n=90, ps={'H1': .001}, positive_years=9, years_needed=5, cost_2x_mean_r=.1)['verdict'] == 'INCONCLUSIVE'


def test_multiplicity_counts_registered_trials():
    rows = [{'family': 'f', 'kind': 'trial', 'counted_trials': 7}, {'family': 'f', 'kind': 'trial', 'counted_trials': 1}, {'family': 'g', 'kind': 'trial'}]
    m = multiplicity(rows, 'f')
    assert m['family_trials'] == 8 and abs(m['bonferroni_alpha'] - .05 / 8) < 1e-12


def test_monitor_nothing_to_compare_and_synthetic(tmp_path):
    out = subprocess.run([sys.executable, str(ROOT/'scripts/paper/c1_expectation_monitor.py'), '--folder', str(tmp_path)], capture_output=True, text=True, cwd=ROOT)
    assert 'Nothing to compare' in out.stdout
    sys.path.insert(0, str(ROOT))
    from src.paper_execution.runner import reward_label
    d = tmp_path/'c1_s1'
    d.mkdir()
    sess = ['20261123', '20261124', '20261125']
    (d/'journal.jsonl').write_text(''.join(json.dumps({'event': {'type': 'SESSION', 'session': s, 'role': 'EVALUATION'}}) + '\n' for s in sess))
    (d/'report.json').write_text(json.dumps({'arms': {f'x:{reward_label(Fraction(2))}': {'trades': [{'net_cents': 5000, 'r_multiple_float': .2}, {'net_cents': -2500, 'r_multiple_float': -1.0}]}}}))
    subprocess.run([sys.executable, str(ROOT/'scripts/paper/c1_expectation_monitor.py'), '--folder', str(tmp_path)], check=True, capture_output=True, cwd=ROOT)
    m = json.loads((tmp_path/'_expectation_monitor/monitor.json').read_text())
    a = m['runs']['c1_s1']['arms'][reward_label(Fraction(2))]
    assert m['status'] == 'COMPARED' and a['trades'] == 2 and a['sessions'] == 3 and abs(a['net_usd'] - 25.0) < 1e-9
