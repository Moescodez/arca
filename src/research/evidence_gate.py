"""Shared evidence gate (M5, owner approved 2026-11-17). Pure functions; no registry writes, no data access.

One place for the promotion and validation logic that every study script so far re-implemented. Frozen study scripts
keep their own logic (their hashes key saved results); new studies call these functions. Plan:
docs/research/ALPHA_RESEARCH_FACTORY_PLAN_2026-11-17.md (M5).

- `discovery_gate`: the common discovery checks (optional kill rule, minimum trades, mean net R > 0, beats random
  twins) plus any study-specific named checks. The twin check uses the paired increment when twin coverage is
  COMPLETE or INCOMPLETE and the FAIR increment (all trades minus all twins) when M2 flags BIAS_SUSPECT, and reports
  both, so a biased benchmark can no longer carry a promotion.
- `validation_gate`: minimum trades (else INCONCLUSIVE), Holm-adjusted p below alpha for every test, positive years,
  positive at 2x cost, plus named checks.
- `multiplicity`: how many trials the same family has already spent (from the research index), with the Bonferroni
  reference alpha. Descriptive: it does not change a preregistered verdict, it says how much the result should be
  discounted when reading it.
"""
from __future__ import annotations


def _increment(twins):
    if not twins or twins.get('status') == 'NO_TWINS':
        return None, 'none'
    if twins.get('status') == 'BIAS_SUSPECT':
        return twins.get('increment_fair'), 'fair (benchmark coverage biased)'
    return twins.get('increment_paired'), 'paired'


def discovery_gate(*, n, mean_r, min_n, twins=None, gross_mean_r=None, kill_on_gross=False, require_twins=True, checks=None):
    """Returns {'verdict': KILL | PROMOTE | NOT_PROMOTED, 'checks': {...}, 'increment': ..., 'basis': ...}."""
    res = {'checks': {}}
    if kill_on_gross and (gross_mean_r is None or gross_mean_r <= 0):
        res['checks']['kill_gross_le_0'] = False
        res['verdict'] = 'KILL'
        return res
    inc, basis = _increment(twins)
    res['increment'], res['basis'] = inc, basis
    if twins and twins.get('status') == 'BIAS_SUSPECT':
        res['increment_paired_reported'] = twins.get('increment_paired')
    c = res['checks']
    c['n_ge_min'] = n >= min_n
    c['mean_net_r_gt_0'] = mean_r is not None and mean_r > 0
    if require_twins:
        c['beats_twins'] = inc is not None and inc > 0
    for k, v in (checks or {}).items():
        c[k] = bool(v)
    res['verdict'] = 'PROMOTE' if all(c.values()) else 'NOT_PROMOTED'
    return res


def holm(ps):
    items = sorted(ps.items(), key=lambda kv: kv[1])
    out, run = {}, 0.0
    for i, (k, p) in enumerate(items):
        run = max(run, min(1.0, p * (len(items) - i)))
        out[k] = run
    return out


def validation_gate(*, n, ps, positive_years, years_needed, cost_2x_mean_r, min_trades=100, alpha=.05, checks=None):
    """ps: raw one-sided p-values by test name. Returns {'verdict': SUPPORTED_FOR_FORWARD_PAPER | NOT_VALIDATED | INCONCLUSIVE}."""
    hp = holm(ps)
    c = {f'holm_{k}_lt_alpha': hp[k] < alpha for k in hp}
    c['positive_years'] = positive_years >= years_needed
    c['positive_at_2x_cost'] = cost_2x_mean_r is not None and cost_2x_mean_r > 0
    for k, v in (checks or {}).items():
        c[k] = bool(v)
    if n < min_trades:
        return {'verdict': 'INCONCLUSIVE', 'holm': hp, 'checks': c}
    return {'verdict': 'SUPPORTED_FOR_FORWARD_PAPER' if all(c.values()) else 'NOT_VALIDATED', 'holm': hp, 'checks': c}


def multiplicity(index_rows, family, *, alpha=.05):
    regs = [r for r in index_rows if r.get('family') == family and r.get('kind') == 'trial']
    k = max(sum(r.get('counted_trials', 1) for r in regs), 1)
    return {'family': family, 'registrations': len(regs), 'family_trials': k, 'bonferroni_alpha': alpha / k,
            'note': f'{k} trials already spent in this family; a single nominal p-value is weak evidence unless below {alpha / k:.2g}.'}


def programme_multiplicity(rows, experiment_id, *, alpha=.05, _account=None):
    """REPORTING ONLY (validation step 3, owner approved 2026-11-18). Programme-wide context for one registered trial from
    `registry_multiplicity.account`: its spec family, raw p (CURRENT result only), Holm within that family, the programme
    Bonferroni value and the programme denominator. Returns no verdict and is never an input to `discovery_gate` or
    `validation_gate`; a preregistered verdict is read beside it, not changed by it."""
    from src.research.registry_multiplicity import account
    acc = _account or account(rows)
    t = next((x for x in acc['trials'] if x['experiment_id'] == experiment_id), None)
    if t is None:
        return {'reporting_only': True, 'experiment_id': experiment_id, 'found': False}
    fam = [x for x in acc['trials'] if x['family'] == t['family']]
    M = acc['registered_trials']
    return {'reporting_only': True, 'policy': acc['policy'], 'experiment_id': experiment_id, 'found': True,
            'family': t['family'], 'family_trials': len(fam), 'family_trials_with_raw_p': sum(x['raw_p'] is not None for x in fam),
            'raw_p': t['raw_p'], 'raw_p_field': t['raw_p_field'], 'holm_in_family': t['holm_in_family'] if t['raw_p'] is not None else None,
            'programme_trials': M, 'bonferroni_programme': t['bonferroni_programme'], 'programme_bonferroni_alpha': alpha / M,
            'note': ('Context only. Holm-in-family assumes the family\'s trials test one question; programme Bonferroni treats all '
                     f'{M} registered trials as one family and is very conservative for dependent tests.')}
