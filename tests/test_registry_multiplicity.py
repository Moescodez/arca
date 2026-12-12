from src.research.registry_multiplicity import _find_raw_p, account


def reg(eid, spec):
    return {"event_type": "experiment_registration", "experiment_id": eid, "strategy_id": eid.upper(), "spec_sha256": spec}


def out(eid, sha, outcome):
    return {"event_type": "experiment_outcome", "experiment_id": eid, "strategy_id": eid.upper(), "result_sha256": sha, "outcome": outcome}


def test_adjusted_values_quantiles_and_post_hoc_splits_are_never_raw():
    assert _find_raw_p({"holm_adjusted_p": .01, "holm_p": .02}) == (None, None)
    assert _find_raw_p({"summary": {"benchmarks": {"N1": {"p05": .01, "p95": .3}}}}) == (None, None)
    assert _find_raw_p({"p_long_side": .01}) == (None, None)
    assert _find_raw_p({"cmp": {"bootstrap_sign_p": .2, "holm_adjusted_p": .6}}) == (.2, "cmp.bootstrap_sign_p")
    assert _find_raw_p({"p_value": .04, "bootstrap_sign_p": .2})[0] == .04          # priority order


def test_families_holm_untested_trials_and_superseded_results():
    rows = [reg("a", "S1"), out("a", "h1", {"p_value": .01}),
            reg("b", "S1"), out("b", "h2", {"p_value": .04}),
            reg("c", "S1"),                                                         # registered, never run: still a look
            reg("d", "S2"), out("d", "old", {"p_value": .001}),
            {"event_type": "experiment_outcome_correction", "experiment_id": "d", "superseded_result_sha256": "old",
             "replacement_result_sha256": "new", "status": "SUPERSEDED_INVALID"},
            out("d", "new", {"p_value": .3})]
    r = account(rows)
    assert r["registered_trials"] == 4 and r["families"] == 2 and r["trials_with_raw_p"] == 3
    t = {x["experiment_id"]: x for x in r["trials"]}
    assert t["d"]["raw_p"] == .3                                                   # the superseded .001 is never used
    assert abs(t["a"]["holm_in_family"] - .03) < 1e-12                              # m = 3 in family S1 (c counts, p = 1)
    assert abs(t["b"]["holm_in_family"] - .08) < 1e-12
    assert t["c"]["raw_p"] is None and t["c"]["bonferroni_programme"] is None
    assert abs(t["a"]["bonferroni_programme"] - .04) < 1e-12                        # .01 x M = 4
    assert r["trials_surviving_holm_in_family_05"] == 1 and r["trials_surviving_programme_bonferroni_05"] == 1


# Validation step 3: reporting-only integration with the evidence gate.
def test_programme_multiplicity_is_reporting_only_and_never_changes_a_verdict():
    import inspect
    from src.research import evidence_gate as g
    acc = {"policy": "registry_multiplicity_v1", "registered_trials": 4,
           "trials": [{"experiment_id": "a", "family": "f", "raw_p": 0.01, "raw_p_field": "p", "holm_in_family": 0.02, "bonferroni_programme": 0.04},
                      {"experiment_id": "b", "family": "f", "raw_p": None, "raw_p_field": None, "holm_in_family": 1.0, "bonferroni_programme": None}]}
    out = g.programme_multiplicity([], "a", _account=acc)
    assert out["reporting_only"] and out["family_trials"] == 2 and out["holm_in_family"] == 0.02 and out["programme_bonferroni_alpha"] == 0.05 / 4
    assert "verdict" not in out
    assert not g.programme_multiplicity([], "zz", _account=acc)["found"]
    # the gates do not accept or read programme context
    for fn in (g.discovery_gate, g.validation_gate):
        assert "programme" not in inspect.signature(fn).parameters and "programme_multiplicity" not in inspect.getsource(fn)
    v1 = g.validation_gate(n=150, ps={"t": 0.01}, positive_years=5, years_needed=5, cost_2x_mean_r=0.1)
    g.programme_multiplicity([], "a", _account=acc)
    assert g.validation_gate(n=150, ps={"t": 0.01}, positive_years=5, years_needed=5, cost_2x_mean_r=0.1) == v1
