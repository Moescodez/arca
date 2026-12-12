"""The CYBORG record, freeze, amend and single-run scripts: refusals and the rows they write. Synthetic; an in-memory registry."""
import csv
import importlib.util
import json
from datetime import date, datetime, time, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pytest

from src.cyborg import app, data, exit_trial, journal as J, rules
from src.data_acquisition import forward_collection
from src.research import experiment_registry

ROOT = rules.ROOT
CFG = rules.load()


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts/cyborg" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


FREEZE, RUN, REC = load("exit_trial_freeze"), load("exit_trial_run"), load("cyborg_records")


class Registry:
    def __init__(self):
        self.rows = []

    def read_registry(self):
        return list(self.rows)

    def append_event(self, event):
        if any(r["event_id"] == event["event_id"] for r in self.rows):
            return False
        self.rows.append(dict(event))
        return True


@pytest.fixture
def reg(monkeypatch):
    r = Registry()
    for name in ("read_registry", "append_event"):
        monkeypatch.setattr(experiment_registry, name, getattr(r, name))
    return r


def authorize(reg, scope=f"screening, and the baseline leg of {exit_trial.TRIAL}", first="2026-11-02"):
    """The owner's data authorization and the exposure record, as scripts/cyborg/cyborg_records.py writes them."""
    p = {"instrument": CFG["data"]["authorization_instrument"], "source": CFG["data"]["source"], "partition": "forward", "first_session": first,
         "scope": scope, "research_use": "NOT_GRANTED", "owner_statement": "synthetic", "authorized_on": "2026-12-05"}
    reg.rows.append({"event_id": "auth", "event_type": forward_collection.AUTH_EVENT, "name": CFG["data"]["collection_authorization"],
                     "payload": p, "payload_sha256": forward_collection._hash(p)})
    reg.rows.append({"event_id": "exposure", "event_type": "research_decision", "name": data.EXPOSURE_RECORD,
                     "payload": {"families": list(data.EXPOSURE_FAMILIES), "from": first, "owner_statement_on_sealed_dates": None}})
    if exit_trial.TRIAL in scope:                       # the grant is a row of its own (cyborg_records.py --trial-use)
        reg.rows.append({"event_id": "grant", "event_type": "research_decision", "name": data.TRIAL_USE_RECORD,
                         "payload": {"trial": exit_trial.TRIAL, "authorization": CFG["data"]["collection_authorization"],
                                     "owner_statement": "synthetic: the baseline leg may read the bars"}})


@pytest.fixture
def frozen(tmp_path, monkeypatch, reg):
    """A spec written under tmp_path, with the red-team file in place, a store that has met real data and an empty journal."""
    for mod in (FREEZE, RUN):
        monkeypatch.setattr(mod, "SPEC", tmp_path / "SPEC.json")
    monkeypatch.setattr(FREEZE, "SHA", tmp_path / "SPEC.sha256")
    monkeypatch.setattr(FREEZE, "RED_TEAM", tmp_path / "RED_TEAM.md")
    monkeypatch.setattr(FREEZE, "collected", lambda: 24)
    monkeypatch.setattr(FREEZE, "uncommitted", lambda: [])     # the real check reads this repository's git state
    monkeypatch.setattr(RUN, "OUT", tmp_path / "out")
    monkeypatch.setattr(J, "PATH", tmp_path / "journal.jsonl")
    monkeypatch.setattr(J.read, "__defaults__", (tmp_path / "journal.jsonl",))
    (tmp_path / "RED_TEAM.md").write_text("synthetic review\n")
    assert FREEZE.main(["--write"]) == 0
    authorize(reg)
    return tmp_path


WORDS = "2026-12-05: 'register the forward trial'"
EXCEPTION = "2026-12-05: 'register it despite the checker flags and without an e-process'"
REGISTER = ["--register", "--approval", WORDS, "--exception", EXCEPTION]


def test_the_spec_pins_the_rule_set_and_every_file_the_trial_runs_on(frozen):
    spec = json.loads((frozen / "SPEC.json").read_text())
    assert spec["id"] == exit_trial.TRIAL and spec["sleeve"] == "A" and spec["trials"] == 1
    assert spec["rules_config"]["sha256"] == rules.sha() and spec["red_team"]["sha256"]
    assert set(spec["code_sha256"]) == set(FREEZE.PINNED) and {"src/cyborg/app.py", "scripts/cyborg/exit_trial_run.py"} <= set(spec["code_sha256"])
    assert spec["decision_rule"]["alpha"] == 0.10 and spec["population"]["max_trades"] == 50 and spec["population"]["min_trades"] == 30
    assert spec["population"]["min_entry_weeks"] == 15 and spec["population"]["entry_cutoff"] == "2027-11-12" and spec["population"]["min_coverage"] == 0.9
    assert set(spec["decision_rule"]["labels"]) == set(exit_trial.LABELS) and spec["evaluation_point"]["abandoned_after"] == "2028-01-31"
    assert spec["gates"]["proposal_checker"] == "NEEDS_WORK" and spec["legs"]["baseline"]["atr_multiple"] == 1.5
    assert spec["frozen_config"] == exit_trial.frozen_config(CFG) and set(spec["frozen_config"]) == {
        "baseline", "guardrails", "options", "screen", "calendar", "universe.extra_banned"}
    assert spec["amendment_rule"]["frozen_config_values"] == list(exit_trial.FROZEN_CONFIG) and "closure" in spec["amendment_rule"]["calendar_exception"]
    assert set(spec["decision_rule"]["flags"]) == {"TYPED_PRICE_SENSITIVE", "CORRECTION_SENSITIVE", "COST_FRAGILE", "COVERAGE_GAPS",
                                                   "DIRECTION_NOT_ROBUST_TO_UNSEEN"}
    rule = spec["decision_rule"]["unseen_trades_rule"]
    assert "lowest d" in rule["owner_exits_better"] and "no unseen trade was in the owner's control" in rule["owner_exits_better"]
    assert "highest d" in rule["baseline_better"] and "settled again" in spec["legs"]["verified_at_the_evaluation"]
    assert len(spec["unusable_trades_all_count_against_coverage"]) == 6 and spec["power"]["by_entry_weeks"] == {"25_weeks": 0.51, "15_weeks": 0.68}
    assert spec["amendment_rule"]["never_amended"] == ["src/cyborg/exit_trial.py", "scripts/cyborg/exit_trial_run.py"]
    assert spec["power"]["count_basis_g3"]["by_days_to_expiry_at_first_buy"]["21-45"] == 4 and spec["precedent_g1"]["matches"]
    assert (frozen / "SPEC.sha256").read_text().split()[0] == FREEZE.sha(frozen / "SPEC.json")


def test_the_freeze_waits_for_the_review_and_for_a_store_that_has_met_real_data(tmp_path, monkeypatch, reg):
    monkeypatch.setattr(FREEZE, "SPEC", tmp_path / "SPEC.json")
    monkeypatch.setattr(FREEZE, "SHA", tmp_path / "SPEC.sha256")
    monkeypatch.setattr(FREEZE, "RED_TEAM", tmp_path / "RED_TEAM.md")
    monkeypatch.setattr(FREEZE, "collected", lambda: 0)
    with pytest.raises(SystemExit, match="red-team review"):
        FREEZE.main(["--write"])
    (tmp_path / "RED_TEAM.md").write_text("synthetic review\n")
    with pytest.raises(SystemExit, match="never met a real response"):
        FREEZE.main(["--write"])
    assert not (tmp_path / "SPEC.json").exists()


def test_register_writes_the_approval_with_both_owner_statements_then_the_trial_once(frozen, reg):
    assert FREEZE.main(REGISTER) == 0
    assert [r["event_type"] for r in reg.rows[3:]] == ["research_decision", "experiment_registration"]   # after the authorization, the exposure and the grant
    approval, trial = reg.rows[3:]
    p = approval["payload"]
    assert approval["name"] == FREEZE.APPROVAL and approval["sleeve"] == "A" and p["owner_statement"] == WORDS
    assert p["owner_exception_statement"] == EXCEPTION and len(p["exception_covers"]) == 5 and "exception" not in p
    assert trial["strategy_id"] == exit_trial.TRIAL and trial["spec_sha256"] == FREEZE.sha(frozen / "SPEC.json")
    assert trial["parameters"]["sleeve"] == "A" and trial["parameters"]["approval_event_id"] == approval["event_id"]
    assert (trial["parameters"]["journal_rows_at_registration"], trial["parameters"]["journal_tip_at_registration"]) == (0, None)
    assert trial["broker_execution_enabled"] is False
    assert FREEZE.main(REGISTER) == 0 and len(reg.rows) == 5      # idempotent: authorization, exposure, grant, approval, trial


@pytest.mark.parametrize("case", ["short_words", "no_exception", "spec_edited", "red_team_edited", "pinned_file_changed",
                                  "other_spec_registered", "live_entry", "no_authorization", "screening_only_authorization"])
def test_register_refusals_write_nothing(frozen, reg, monkeypatch, case):
    argv = list(REGISTER)
    if case == "short_words":
        argv[2] = "ok"
    elif case == "no_exception":
        argv = argv[:3]
    elif case == "spec_edited":
        (frozen / "SPEC.json").write_text((frozen / "SPEC.json").read_text().replace('"trials": 1', '"trials": 2'))
    elif case == "red_team_edited":
        (frozen / "RED_TEAM.md").write_text("edited\n")
    elif case == "pinned_file_changed":
        real = FREEZE.sha
        monkeypatch.setattr(FREEZE, "sha", lambda p: "0" * 64 if str(p).endswith("guard.py") else real(p))
    elif case == "other_spec_registered":
        reg.rows.append({"event_id": "x", "event_type": "experiment_registration", "strategy_id": exit_trial.TRIAL, "spec_sha256": "other"})
    elif case == "live_entry":
        monkeypatch.setattr(J, "state", lambda rows, cfg=None: {"L-0001": {"mode": "LIVE", "entry": {"fill_time": "x"}}})
    elif case == "no_authorization":
        reg.rows.clear()
    elif case == "screening_only_authorization":
        reg.rows.clear()
        authorize(reg, scope="CYBORG-LEADER-v1 live screening only")
    n = len(reg.rows)
    with pytest.raises(SystemExit):
        FREEZE.main(argv)
    assert len(reg.rows) == n


def test_a_registered_spec_cannot_be_rewritten(frozen, reg, monkeypatch):
    assert FREEZE.main(REGISTER) == 0
    monkeypatch.setattr(FREEZE, "build", lambda: {"changed": True})
    with pytest.raises(SystemExit, match="new version"):
        FREEZE.main(["--write"])


def test_the_run_refuses_until_registered_unchanged_ready_and_unconsumed(frozen, reg, monkeypatch, capsys):
    with pytest.raises(SystemExit, match="not registered"):
        RUN.main(["--plan"])
    assert FREEZE.main(REGISTER) == 0
    assert RUN.main(["--plan"]) == 0 and '"ready": false' in capsys.readouterr().out
    assert RUN.main(["--approval", WORDS, "--broker-export", "x.csv"]) == 1           # not at the evaluation point: nothing computed
    assert not (frozen / "out").exists()
    real = RUN.sha
    monkeypatch.setattr(RUN, "sha", lambda p: "0" * 64 if str(p).endswith("exit_trial.py") else real(p))
    with pytest.raises(SystemExit, match="differ from the spec's pins"):
        RUN.main(["--plan"])
    monkeypatch.setattr(RUN, "sha", real)
    monkeypatch.setattr(RUN.rules, "load", lambda: {**CFG, "baseline": {**CFG["baseline"], "atr_multiple": 2.0}})
    with pytest.raises(SystemExit, match="rule blocks differ"):
        RUN.main(["--plan"])


def test_the_run_refuses_a_journal_that_does_not_begin_as_it_did_at_registration(frozen, reg, monkeypatch):
    assert FREEZE.main(REGISTER) == 0
    reg.rows[-1]["parameters"].update(journal_rows_at_registration=2, journal_tip_at_registration="f" * 64)
    with pytest.raises(SystemExit, match="does not begin with the lines"):
        RUN.main(["--plan"])


def test_an_outcome_or_a_result_file_closes_the_run_for_good(frozen, reg):
    assert FREEZE.main(REGISTER) == 0
    reg.rows.append({"event_id": "o", "event_type": "experiment_outcome", "strategy_id": exit_trial.TRIAL})
    with pytest.raises(SystemExit, match="never rerun"):
        RUN.main(["--plan"])
    with pytest.raises(SystemExit, match="has its result"):
        FREEZE.main(["--amend", "src/cyborg/data.py", "--reason", "a defect found after the evaluation", "--approval", WORDS])


def test_a_plumbing_defect_is_fixed_only_through_a_recorded_amendment_and_the_rule_files_never(frozen, reg, monkeypatch, capsys):
    assert FREEZE.main(REGISTER) == 0
    for mod in (FREEZE, RUN):                                                        # the collector was fixed after registration
        real = mod.sha
        monkeypatch.setattr(mod, "sha", lambda p, real=real: "d" * 64 if str(p).endswith("cyborg/data.py") else real(p))
    with pytest.raises(SystemExit, match="recorded amendments"):
        RUN.main(["--plan"])
    for argv, needle in ((["--amend", "src/cyborg/exit_trial.py", "--reason", "the test should use another statistic", "--approval", WORDS], "not an amendable"),
                         (["--amend", "src/cyborg/data.py", "--reason", "short", "--approval", WORDS], "needs --reason"),
                         (["--amend", "src/cyborg/guard.py", "--reason", "nothing changed in this file at all", "--approval", WORDS], "nothing to amend")):
        with pytest.raises(SystemExit, match=needle):
            FREEZE.main(argv)
    n = len(reg.rows)
    assert FREEZE.main(["--amend", "src/cyborg/data.py", "--reason", "Massive returned a field the parser did not expect", "--approval", WORDS]) == 0
    row = reg.rows[-1]
    assert len(reg.rows) == n + 1 and row["name"] == RUN.AMENDMENT + "-1" == FREEZE.AMENDMENT + "-1" and row["status"] == "OWNER_APPROVED_AMENDMENT"
    assert row["payload"]["to_sha256"] == "d" * 64 and row["payload"]["journal_rows_at_amendment"] == 0 and row["payload"]["owner_statement"] == WORDS
    assert RUN.main(["--plan"]) == 0                                                 # accepted at its amended hash
    reg.rows[-1] = {**row, "payload": {**row["payload"], "file": "src/cyborg/exit_trial.py"}}
    with pytest.raises(SystemExit, match="does not follow from the spec's pins"):
        RUN.main(["--plan"])


def test_the_run_needs_the_owners_words_and_the_broker_export_then_writes_one_result(frozen, reg, monkeypatch, capsys):
    assert FREEZE.main(REGISTER) == 0
    monkeypatch.setattr(exit_trial, "ready", lambda trades, today, after_seq=0: (True, "synthetic"))
    for argv in ([], ["--approval", WORDS], ["--broker-export", "x.csv"], ["--approval", "ok", "--broker-export", "x.csv"]):
        with pytest.raises(SystemExit, match="owner's words"):
            RUN.main(argv)
    bad = frozen / "raw.csv"
    bad.write_text("Activity Date,Description\n1/2/2027,x\n")
    with pytest.raises(SystemExit, match="not a normalized fills file"):
        RUN.main(["--approval", WORDS, "--broker-export", str(bad)])
    cols = "instrument_type,action,option_symbol,expiry,put_call,quantity,fill_date"
    old = frozen / "old.csv"
    old.write_text(cols + "\noption,BTO,NVDA  270115C00150000,2027-01-15,C,1,2026-01-05\n")
    with pytest.raises(SystemExit, match="before the last journaled exit"):
        RUN.main(["--approval", WORDS, "--broker-export", str(old)])
    assert not (frozen / "out").exists()
    good = frozen / "fills.csv"
    good.write_text(cols + "\noption,BTO,NVDA  270115C00150000,2099-02-19,C,1,2099-01-05\n")
    assert RUN.main(["--approval", WORDS, "--broker-export", str(good)]) == 0
    result = json.loads((frozen / "out" / "RESULT.json").read_text())
    assert result["label"] == "INSUFFICIENT_SAMPLE" and result["population"] == 0 and result["owner_approval"] == WORDS
    assert result["coverage"]["broker_match"]["matched"] == 0 and result["broker_export_sha256"] == RUN.sha(good) and result["amendments"] == []
    assert result["journal_rows_at_registration"] == 0 and result["sensitivity_report_only"] == {}
    with pytest.raises(SystemExit, match="never rerun"):
        RUN.main(["--approval", WORDS, "--broker-export", str(good)])


def test_records_need_the_owners_first_session_and_write_their_rows(reg, capsys, monkeypatch):
    with pytest.raises(SystemExit):
        REC.main([])                                                                 # no default: the first session is the owner's choice
    with pytest.raises(SystemExit, match="not a session"):
        REC.main(["--first-session", "2026-11-01"])
    assert REC.main(["--first-session", "2026-11-02"]) == 0 and reg.rows == [] and "DRY RUN" in capsys.readouterr().out
    assert REC.main(["--first-session", "2026-11-02", "--apply"]) == 0
    approval, decisions, exposure, auth, change = reg.rows
    assert decisions["name"] == REC.DECISIONS and decisions["status"] == "OWNER_DECIDED"
    assert approval["name"] == REC.APPROVAL and approval["payload"]["rules_sha256"] == REC.RULES_SHA256_2026_12_05 and approval["sleeve"] == "A"
    assert change["name"] == REC.RULE_CHANGE and change["payload"]["rules_sha256"] == rules.sha() == REC.RULES_SHA256_2026_12_07
    assert "Drop the $400" in approval["payload"]["owner_statement"]["2_risk_cap"] and approval["broker_execution_enabled"] is False
    assert exposure["name"] == REC.EXPOSURE == data.EXPOSURE_RECORD and exposure["payload"]["from"] == "2026-11-02"
    assert exposure["payload"]["families"] == ["index", "gold", "context"]
    assert exposure["payload"]["sealed_holdout_dates_included"] == [] and exposure["payload"]["research_use"] == "NOT_GRANTED"
    assert auth["event_type"] == forward_collection.AUTH_EVENT and auth["name"] == CFG["data"]["collection_authorization"]
    p = auth["payload"]
    assert (p["instrument"], p["source"], p["first_session"]) == ("US-COMMON-STOCKS", "massive", "2026-11-02")
    assert "never as research evidence" in p["owner_statement"] and p["research_use"].startswith("NOT_GRANTED")
    assert exit_trial.TRIAL not in p["scope"] and "sealed holdouts" not in p["scope"] and REC.EXPOSURE in p["scope"]
    assert REC.main(["--first-session", "2026-11-02", "--apply"]) == 0 and len(reg.rows) == 5          # idempotent
    with pytest.raises(SystemExit, match="fixed the first stored session"):
        REC.main(["--first-session", "2026-11-03", "--apply"])
    monkeypatch.setattr(REC, "DECIDED_FIRST_SESSION", "2026-11-03")                  # had the owner then chosen another date
    with pytest.raises(SystemExit, match="another first session"):
        REC.main(["--first-session", "2026-11-03", "--apply"])
    monkeypatch.setattr(REC, "DECIDED_FIRST_SESSION", "2026-11-02")
    monkeypatch.setattr(REC, "RULES_SHA256_2026_12_05", "e" * 64)                    # the approval row is for the rule set it was given for
    with pytest.raises(SystemExit, match="another rule-set hash"):
        REC.main(["--first-session", "2026-11-02", "--apply"])
    monkeypatch.setattr(REC, "RULES_SHA256_2026_12_05", approval["payload"]["rules_sha256"])
    monkeypatch.setattr(rules, "sha", lambda path=None: "f" * 64)                    # a rule set edited after the last record
    for argv in (["--first-session", "2026-11-02"], ["--first-session", "2026-11-02", "--apply"]):
        with pytest.raises(SystemExit, match="not the rule set recorded on 2026-12-07"):
            REC.main(argv)
    assert len(reg.rows) == 5


def test_the_interim_warm_up_rule_of_2026_12_07_is_recorded_with_the_owners_words_and_both_hashes(reg, monkeypatch, tmp_path):
    use = REC.OWNER_DECISIONS["3_baseline_bars"]
    monkeypatch.setattr(REC.journal, "PATH", tmp_path / "no_journal_yet.jsonl")
    assert REC.main(["--first-session", "2026-11-02", "--trial-use", use, "--apply"]) == 0
    assert [r["name"] for r in reg.rows][-2:] == [REC.GRANT, REC.RULE_CHANGE] and len(reg.rows) == 6
    row = reg.rows[-1]
    c = row["payload"]
    assert row["status"] == "OWNER_DECIDED_RULE_CHANGE" and row["sleeve"] == "A" and row["event_type"] == "research_decision"
    assert c["owner_statement"].startswith("Go with Option 3: add an interim warm-up ranking mode") and "`INTERIM_20D_WARMUP`" in c["owner_statement"]
    assert "Keep all sealed holdout dates untouched." in c["owner_statement"] and c["decided_on"] == "2026-12-07"
    assert (c["previous_rules_sha256"], c["rules_sha256"]) == (reg.rows[0]["payload"]["rules_sha256"], rules.sha())
    assert c["previous_rules_sha256"] != c["rules_sha256"] and reg.rows[1]["payload"]["rules_sha256"] == c["previous_rules_sha256"]
    assert c["ranking_label"] == CFG["screen"]["interim_warmup"]["label"] == "INTERIM_20D_WARMUP"
    assert c["interim_rule"] == {"used_while_stored_sessions": "20 to 63", "uptrend": "close > SMA10 > SMA20, no rising-average condition",
                                 "rank": "20-session price return, as a percentile among the liquid names",
                                 "first_ranked_store": "21 sessions: the return and the ATR need one close before the window"}
    assert c["full_rule_unchanged"]["from_stored_sessions"] == 64 and c["full_rule_unchanged"]["first_list_for"] == "2027-02-04"
    assert c["evidence_status"].startswith("RULE_SCREEN_UNTESTED") and "2026-11-02" in c["unchanged"] and c["journal_events_before_the_change"] == 0
    assert not [r for r in reg.rows if r.get("event_type") == "experiment_registration"]
    assert REC.main(["--first-session", "2026-11-02", "--trial-use", use, "--apply"]) == 0 and len(reg.rows) == 6      # idempotent


def test_sealed_holdout_dates_and_the_trial_use_need_the_owners_own_words(reg, monkeypatch):
    with pytest.raises(SystemExit, match="sealed holdout"):
        REC.main(["--first-session", "2026-08-27", "--apply"])
    with pytest.raises(SystemExit, match="sealed holdout"):
        REC.main(["--first-session", "2026-10-26", "--apply"])                       # after the M2K holdout, still inside the MGC one
    words = "store the warm-up from 2026-08-27, sealed dates included"
    for argv in (["--first-session", "2026-11-03"], ["--first-session", "2026-08-27", "--sealed-dates", words]):
        with pytest.raises(SystemExit, match="fixed the first stored session at 2026-11-02"):      # the owner's choice of 2026-12-06
            REC.main(argv + ["--apply"])
    with pytest.raises(SystemExit, match="--trial-use needs the owner's words"):
        REC.main(["--first-session", "2026-11-02", "--trial-use", "ok", "--apply"])
    assert reg.rows == [] and REC.sealed_overlap(date(2026, 11, 2)) == []
    # the sealed-date mechanism itself, had the owner chosen the earlier date
    use = "the exit comparison's baseline may read the screening bars"
    monkeypatch.setattr(REC, "DECIDED_FIRST_SESSION", "2026-08-27")
    assert REC.main(["--first-session", "2026-08-27", "--sealed-dates", words, "--trial-use", use, "--apply"]) == 0
    _, _, exposure, auth, grant, _ = reg.rows
    assert len(exposure["payload"]["sealed_holdout_dates_included"]) == 2 and exposure["payload"]["owner_statement_on_sealed_dates"] == words
    scope = auth["payload"]["scope"]
    assert data.TRIAL_USE_RECORD in scope and words in scope and "M2K" in scope and "MGC" in scope
    assert grant["payload"]["owner_statement"] == use and grant["payload"]["trial"] == exit_trial.TRIAL


def test_the_owners_decisions_of_2026_12_06_are_recorded_word_for_word_and_no_trial_is_registered(reg):
    use = REC.OWNER_DECISIONS["3_baseline_bars"]
    argv = ["--first-session", "2026-11-02", "--trial-use", use]
    assert REC.main(argv) == 0 and reg.rows == []                                    # the dry run writes nothing
    assert REC.main(argv + ["--apply"]) == 0
    assert [r["name"] for r in reg.rows] == [REC.APPROVAL, REC.DECISIONS, REC.EXPOSURE, CFG["data"]["collection_authorization"], REC.GRANT,
                                             REC.RULE_CHANGE]
    approval, decisions, exposure, auth, grant, _ = reg.rows
    d = decisions["payload"]
    assert d["owner_statement"]["4_registration"].endswith("no formal registry trial registration needed.") and d["decided_on"] == "2026-12-06"
    assert d["first_stored_session"] == "2026-11-02" and "**2026-11-02**" in d["owner_statement"]["1_first_stored_session"]
    assert exit_trial.TRIAL in d["replaces"] and "is not registered" in d["replaces"]
    assert d["comparison_status"].startswith("PERSONAL_DISCIPLINE_METRIC_NOT_EVIDENCE") and d["rules_sha256"] == approval["payload"]["rules_sha256"]
    e = exposure["payload"]
    assert (e["from"], e["sealed_holdout_dates_included"], e["owner_statement_on_sealed_dates"], e["research_use"]) == ("2026-11-02", [], None, "NOT_GRANTED")
    assert e["owner_statement_on_the_protected_entries"] == REC.OWNER_DECISIONS["2_protection_entries"]
    a = auth["payload"]
    assert (a["first_session"], a["authorized_on"], a["research_use"]) == ("2026-11-02", "2026-12-06", forward_collection.RESEARCH_USE)
    assert REC.OWNER_DECISIONS["1_first_stored_session"] in a["owner_statement"] and REC.OWNER_WORDS["3_daily_bars"] in a["owner_statement"]
    assert "no trial is registered" in a["scope"] and "Never research evidence" in a["scope"] and "sealed holdouts" not in a["scope"]
    g = grant["payload"]
    assert g["owner_statement"] == use and g["registration"].startswith("NOT_REGISTERED") and g["evidence_status"].startswith("PERSONAL_DISCIPLINE_METRIC")
    assert data.trial_use_granted(exit_trial.TRIAL, CFG, reg.rows) and app.trial_use(CFG, reg.rows)
    assert not [r for r in reg.rows if r.get("event_type") == "experiment_registration"]
    assert data.assert_authorized.__module__ == "src.cyborg.data" and len(reg.rows) == 6
    assert REC.main(argv + ["--apply"]) == 0 and len(reg.rows) == 6                  # idempotent: a second run writes nothing


# ------------------------------------------------------------------------------------------------ end to end
# A made-up store on disk, 36 live trades journaled through the real journal API, settled by the real morning run,
# then evaluated by the real run script. No network and no market data.

ET = rules.ET
REF = {"NVDA": {"type": "CS", "locale": "us", "name": "Nvidia Corp", "active": True},
       "AMD": {"type": "CS", "locale": "us", "name": "Advanced Micro Devices Inc", "active": True}}
SESSIONS = rules.sessions(date(2026, 11, 2), date(2027, 5, 21), CFG)
ENTRY_DAYS = [date(2026, 12, 8) + timedelta(days=7 * w + k) for w in range(18) for k in (0, 2)]      # Tuesdays and Thursdays, 18 weeks
MORNINGS = [datetime(2027, 2, 13, 14, 0, tzinfo=timezone.utc), datetime(2027, 5, 22, 13, 0, tzinfo=timezone.utc)]   # two Saturdays
REGISTERED = date(2026, 12, 5)
FAR = date(2028, 6, 30)
PASSIVE = exit_trial.LABELS[1]
# what an owner who wanted a kinder result could try, by trade number
TAMPER = {"fix_1": 4, "misdated_exit": 7, "forged_line": 9, "late_correction": 2, "early_correction": 11, "future_exit": 13}


def clock(*ymd):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(*ymd, 15, 0, tzinfo=timezone.utc)
    return Clock


def at(day, hh, mm):
    return datetime.combine(day, time(hh, mm), tzinfo=ET)


def made_up_bars():
    """Two stocks that rise steadily with a little noise and fall hard once, so that both kinds of baseline exit occur."""
    out = {}
    for sym, seed, start in (("NVDA", 7, 150.0), ("AMD", 8, 120.0)):
        rng, c = np.random.default_rng(seed), start
        out[sym] = {}
        for i, d in enumerate(SESSIONS):
            o = c * 1.001
            c = c * (1.004 + 0.003 * float(rng.uniform(-1, 1))) * (0.93 if i == 60 else 1.0)
            out[sym][d] = {"T": sym, "o": round(o, 4), "h": round(max(o, c) * 1.006, 4), "l": round(min(o, c) * 0.994, 4), "c": round(c, 4), "v": 3e7}
    return out


@pytest.fixture
def world(frozen, reg, monkeypatch):
    """The trial registered on 2026-12-05, a made-up store on disk, and the evaluation's clock just past the deadline."""
    root, bars = frozen / "store", made_up_bars()
    for d in SESSIONS:
        data._write(data.bars_path(d, root), {"session": d.isoformat(), "source": "synthetic", "rows": [bars[s][d] for s in bars]})
    data._write(root / "reference" / "common_stocks.json.gz", {"fetched_utc": "2026-12-05T00:00:00+00:00", "count": len(REF), "tickers": REF})
    panel, splits, sessions = data.load_panel, data.load_splits, data.stored_sessions
    monkeypatch.setattr(data, "load_panel", lambda days, cfg, *, root=root, today=None, rows=None: panel(days, cfg, root=root, today=today or FAR, rows=rows))
    monkeypatch.setattr(data, "load_splits", lambda r=root: splits(r))
    monkeypatch.setattr(data, "stored_sessions", lambda r=root: sessions(r))
    monkeypatch.setattr(data, "exposures_missing", lambda *a: [])                    # the owner-approved protected.py entries, assumed here
    monkeypatch.setattr(FREEZE, "datetime", clock(2026, 12, 5))
    monkeypatch.setattr(RUN, "datetime", clock(2028, 1, 5))
    assert FREEZE.main(REGISTER) == 0
    reg.rows[-1]["recorded_at"] = datetime(2026, 12, 5, 15, 0, tzinfo=timezone.utc).isoformat()   # register_experiment stamps the real clock
    return SimpleNamespace(tmp=frozen, root=root, bars=bars, rows=reg.rows, journal=frozen / "journal.jsonl")


def listed_expiry(day):
    """A made-up expiry on a session, 36 to 40 days out: the journal refuses an expiry that is not a trading session."""
    return next(d for d in (day + timedelta(days=k) for k in (39, 38, 37, 36, 40)) if rules.is_session(d, CFG))


def fill_row(action, occ, day, qty=2):
    return {"instrument_type": "option", "action": action, "option_symbol": occ, "expiry": "", "put_call": "C", "quantity": str(qty),
            "fill_date": day.isoformat()}


def build(w, path, tamper=False):
    """Journal 36 trades as they happen and run the morning command twice. Returns ({trade number: id}, the broker's fills)."""
    t = TAMPER if tamper else {}
    kw = dict(path=path, cfg=CFG)
    ids, entry_event, exit_event, typed, export = {}, {}, {}, {}, []
    events = [(m, "morning", -1, None) for m in MORNINGS]
    for j, day in enumerate(ENTRY_DAYS):
        events += [(at(day, 10, 5), "enter", j, day), (at(SESSIONS[SESSIONS.index(day) + 2 + j % 6], 11, 0), "exit", j, None)]
    for when, what, j, day in sorted(events, key=lambda e: (e[0], e[2])):
        if what == "morning":
            app.morning(CFG, when, root=w.root, journal_path=path, out_dir=w.tmp / "reports", network=False, rows=w.rows)
            if tamper and when == MORNINGS[0]:                                       # both trades are frozen by now
                a, d = ids[t["fix_1"]], ids[t["late_correction"]]
                J.correct(trade_id=a, event_id=entry_event[a], fields={"fill_time": at(ENTRY_DAYS[t["fix_1"]], 10, 6).isoformat()},
                          why="back to the day it was really filled", now=when + timedelta(hours=1), **kw)
                J.correct(trade_id=d, event_id=exit_event[d], fields={"underlying_at_exit": typed[d] + 30.0},
                          why="a kinder exit price, typed after the trade was frozen", now=when + timedelta(hours=1), **kw)
            continue
        sym = ("NVDA", "AMD")[j % 2]
        if what == "enter":
            px, prev = w.bars[sym][day]["o"], SESSIONS[SESSIONS.index(day) - 1]
            quote = {"source": "MANUAL_OBSERVATION", "quote_time": at(day, 10, 3).isoformat(), "bid": 6.1, "ask": 6.3, "open_interest": 900,
                     "volume": 60, "delta": 0.5}
            row = J.plan(mode="LIVE", underlying=sym, expiry=listed_expiry(day).isoformat(), strike=100 + j, quote=quote,
                         underlying_price=px, invalidation_level=round(px * 0.9, 2), opening_range={"high": px + 1, "low": px - 1, "minutes": 15},
                         thesis="A made-up trade for the end-to-end test.", reference=REF, earnings={"warning": False},
                         levels={"as_of_session": prev.isoformat(), "close": px, "prior_day_high": px + 1, "prior_day_low": px - 1, "atr20": 3.0},
                         now=when, **kw)
            assert row["event_type"] == "PLAN", row["payload"]
            tid = ids[j] = row["trade_id"]
            entry_event[tid] = J.enter(trade_id=tid, quantity=2, avg_price=6.2, fill_time=at(day, 10, 6).isoformat(), underlying_at_entry=px,
                                       now=at(day, 10, 7), **kw)["event_id"]
            export.append(fill_row("BTO", row["payload"]["contract"]["occ_symbol"], day))
            continue
        tid, day = ids[j], when.date()
        occ, px = J.state(J.read(path), CFG)[tid]["plan"]["contract"]["occ_symbol"], w.bars[sym][day]["c"]
        export.append(fill_row("STC", occ, day))                                    # what the broker shows, whatever the journal says
        sold = dict(trade_id=tid, quantity=2, avg_price=7.0, reason="reversal_sign", now=at(day, 11, 1), **kw)
        if j == t.get("future_exit"):                                               # a fill that has not happened yet is refused
            with pytest.raises(J.JournalError, match="in the future"):
                J.exit(fill_time=at(day + timedelta(days=7), 11, 0).isoformat(), underlying_at_exit=px + 9.0, **sold)
        if j == t.get("misdated_exit"):                                             # journaled a session early, at that session's high
            prev = SESSIONS[SESSIONS.index(day) - 1]
            px = w.bars[sym][prev]["h"]
            exit_event[tid] = J.exit(fill_time=at(prev, 15, 0).isoformat(), underlying_at_exit=px, **sold)["event_id"]
        else:
            exit_event[tid] = J.exit(fill_time=at(day, 11, 0).isoformat(), underlying_at_exit=px, **sold)["event_id"]
        typed[tid] = px
        later = dict(now=at(day, 11, 5), **kw)
        if j == t.get("fix_1"):                                                     # the entry moved to before the store, to be frozen as NO_DATA
            J.correct(trade_id=tid, event_id=entry_event[tid], fields={"fill_time": at(date(2026, 10, 30), 10, 6).isoformat()},
                      why="typed the wrong day", **later)
        if j == t.get("early_correction"):                                          # a kinder exit price before the trade is frozen
            J.correct(trade_id=tid, event_id=exit_event[tid], fields={"underlying_at_exit": px + 5.0}, why="read the price again", **later)
        if j == t.get("forged_line"):                                               # a frozen line written by hand: the baseline 'stopped out' 10% down
            entry = J.state(J.read(path), CFG)[tid]["entry"]
            J.baseline_exit(trade_id=tid, payload={
                "computed_as_of_session": day.isoformat(), "entry_session": entry["entry_session"], "exit_by": entry["exit_by"],
                "entry_price": entry["underlying_at_entry"], "atr_multiple": 1.5, "plan_atr20": 3.0, "plan_atr_as_of_session": entry["entry_session"],
                "manual": [{"event_id": exit_event[tid], "session": day.isoformat(), "quantity": 2, "reason": "reversal_sign",
                            "underlying_typed": px, "stored_close": px}],
                "atr20": 3.0, "atr_as_of_session": entry["entry_session"], "status": "EXITED", "kind": "TRAIL_STOP",
                "trigger_session": day.isoformat(), "exit_session": day.isoformat(),
                "exit_price": round(entry["underlying_at_entry"] * 0.9, 4), "stop": round(entry["underlying_at_entry"] * 0.95, 4)}, **later)
    return ids, export


def evaluate(w, path, export):
    """The run script's own steps on one journal: the broker match, the re-derivation and the report."""
    lines = J.read(path)
    trades = J.state(lines, CFG)
    trips, unparsed = exit_trial.round_trips(export)
    cover = exit_trial.coverage(trades, trips, CFG, REGISTERED, 0, unparsed)
    bad, first = RUN.rederive(lines, trades, 0, CFG, w.rows)
    report = exit_trial.report(trades, float(CFG["baseline"]["slippage_bps"]), 0, cover=cover, not_reproduced=bad, first_typed=first)
    return report, bad, cover, first


def write_export(path, rows):
    with path.open("w", newline="") as handle:
        out = csv.DictWriter(handle, fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)
    return path


def test_an_honest_journal_runs_end_to_end_and_every_frozen_line_is_settled_again_the_same_way(world, capsys):
    w = world
    ids, export = build(w, w.journal)
    assert len(J.read(w.journal)) == 144 and RUN.main(["--plan"]) == 0              # 36 x (plan, entry, exit, frozen line)
    assert "deadline 2027-12-31 passed with 36 population trades; 0 still open" in capsys.readouterr().out
    fills = write_export(w.tmp / "fills.csv", export)
    assert RUN.main(["--approval", WORDS, "--broker-export", str(fills)]) == 0
    r = json.loads((w.tmp / "out" / "RESULT.json").read_text())
    assert r["label"] == r["statistical_label"] == PASSIVE and r["flags"] == [] and r["dropped"] == {} and r["population"] == 36
    assert (r["primary"]["n"], r["primary"]["clusters"]) == (36, 18) and r["primary"]["p_two_sided_cluster_sign_flip"] < 0.01
    c = r["coverage"]
    assert (c["usable"], c["unseen"], c["share"], c["frozen_lines_not_reproduced"], c["label_survives_unseen_trades"]) == (36, 0, 1.0, [], None)
    assert c["broker_match"]["matched"] == c["broker_match"]["broker_round_trips_in_band"] == 36 and c["broker_match"]["exclude"] == {}
    assert c["broker_match"]["period"] == ["2026-12-05", "2027-11-12"]
    assert r["on_first_typed_values"]["label"] == PASSIVE and r["on_first_typed_values"]["mean_d_atr"] == r["primary"]["mean_d_atr"]
    assert set(r["report_only"]["by_baseline_exit"]) == {"TIME_CAP", "TRAIL_STOP"}   # both kinds of baseline exit were settled again
    assert r["report_only"]["corrections_before_settlement"] == r["report_only"]["corrections_after_settlement_ignored"] == 0
    # the report-only blocks ran on the same store and none of them failed
    assert set(r["sensitivity_report_only"]) == {"atr_multiple_0.75", "atr_multiple_3.0"}
    assert all(v["n"] == 36 and v["dropped"] == {} for v in r["sensitivity_report_only"].values())
    assert r["hold_to_exit_by_report_only"]["n"] == 36 and r["typed_price_checks_report_only"] == [] and r["scorecard"]["live"]["closed"] == 36
    assert r["broker_export_span"] == ["2026-12-08", max(x["fill_date"] for x in export)] and r["calendar_closures_added_after_registration"] == {}
    assert r["journal_rows_at_registration"] == 0 and r["ready"].startswith("deadline 2027-12-31 passed")
    with pytest.raises(SystemExit, match="never rerun"):
        RUN.main(["--approval", WORDS, "--broker-export", str(fills)])


def test_a_tampered_journal_ends_with_each_trade_unseen_once_and_the_label_unchanged_or_integrity_limited(world):
    w = world
    honest_path = w.tmp / "honest.jsonl"
    _, honest_export = build(w, honest_path)
    honest, bad, cover, _ = evaluate(w, honest_path, honest_export)
    assert honest["label"] == PASSIVE and bad == {} and cover["exclude"] == {}

    ids, export = build(w, w.journal, tamper=True)
    assert export == honest_export                                                  # the broker saw the same trades both times
    a, b, c, d, e = (ids[TAMPER[k]] for k in ("fix_1", "misdated_exit", "forged_line", "late_correction", "early_correction"))
    r, bad, cover, first = evaluate(w, w.journal, export)
    frozen_a = J.state(J.read(w.journal), CFG)[a]["baseline_exit"]
    assert (frozen_a["status"], frozen_a["entry_session"]) == ("NO_DATA", "2026-10-30")       # the fix-1 sequence did freeze it that way
    assert bad == {c: "FROZEN_LINE_NOT_REPRODUCED"}
    assert cover["exclude"] == {a: "ENTRY_DAY_DIFFERS_FROM_BROKER", b: "EXITS_DIFFER_FROM_BROKER"} and cover["matched"] == 35
    assert r["dropped"] == {"ENTRY_DAY_DIFFERS_FROM_BROKER": 1, "EXITS_DIFFER_FROM_BROKER": 1, "FROZEN_LINE_NOT_REPRODUCED": 1}
    assert (r["coverage"]["usable"], r["coverage"]["unseen"], r["coverage"]["share"]) == (33, 3, round(33 / 36, 4))
    # three trades unseen: the label is the honest one, and it holds up under the unseen-trades rule
    assert r["label"] == r["statistical_label"] == honest["label"] and r["flags"] == ["COVERAGE_GAPS"]
    assert r["coverage"]["label_survives_unseen_trades"] is True
    was, now = ({x["trade_id"]: x["d"] for x in rep["rows"]} for rep in (honest, r))
    assert set(was) - set(now) == {a, b, c}
    assert all(now[k] == was[k] for k in now if k != e)                             # the late correction (trade d) moved nothing
    assert now[e] > was[e]                                                          # a correction before the freeze is inside the line...
    assert first[e]["manual"][0]["underlying_typed"] == pytest.approx(J.state(J.read(honest_path), CFG)[e]["exits"][0]["underlying_at_exit"])
    assert r["on_first_typed_values"]["mean_d_atr"] < r["primary"]["mean_d_atr"]    # ...and the cross-check shows the result without it
    assert r["on_first_typed_values"]["label"] == PASSIVE and "CORRECTION_SENSITIVE" not in r["flags"]
    assert r["report_only"]["corrections_before_settlement"] == 2 and r["report_only"]["corrections_after_settlement_ignored"] == 2
    assert r["report_only"]["population_trades_with_a_correction"] == 3

    # one more trade the journal never saw takes coverage under 90%: the single registered run says so
    hidden = exit_trial.universe.occ_call("NVDA", "2027-03-12", 300)
    extra = [fill_row("BTO", hidden, date(2027, 2, 2)), fill_row("STC", hidden, date(2027, 2, 5))]
    fills = write_export(w.tmp / "fills.csv", export + extra)
    assert RUN.main(["--approval", WORDS, "--broker-export", str(fills)]) == 0
    out = json.loads((w.tmp / "out" / "RESULT.json").read_text())
    assert out["label"] == "INTEGRITY_LIMITED" and out["statistical_label"] == PASSIVE and out["primary"] == json.loads(json.dumps(r["primary"]))
    assert (out["coverage"]["unseen"], out["coverage"]["share"]) == (4, round(33 / 37, 4)) and out["coverage"]["frozen_lines_not_reproduced"] == [c]
    assert [u["occ"] for u in out["coverage"]["broker_match"]["unjournaled"]] == [hidden]
    assert [(x["trade_id"], x["what"], x["problem"]) for x in out["typed_price_checks_report_only"]] == [(e, "exit", "outside the session's range")]
    assert all("error" not in out[k] for k in ("sensitivity_report_only", "hold_to_exit_by_report_only", "scorecard"))
    assert out["hold_to_exit_by_report_only"]["n"] == 33 and all(v["n"] == 33 for v in out["sensitivity_report_only"].values())


def test_after_the_abandon_date_the_run_writes_abandoned_and_computes_nothing(frozen, reg, monkeypatch, capsys):
    assert FREEZE.main(REGISTER) == 0
    monkeypatch.setattr(RUN, "datetime", clock(2028, 2, 1))
    assert RUN.main(["--plan"]) == 0 and "ABANDONED" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="ABANDONED outcome needs --approval"):
        RUN.main([])
    assert not (frozen / "out").exists()
    assert RUN.main(["--approval", WORDS]) == 0                                      # no broker export: nothing is computed
    r = json.loads((frozen / "out" / "RESULT.json").read_text())
    assert r["label"] == "ABANDONED" and r["primary"] is None and r["statistical_label"] is None and r["owner_approval"] == WORDS
    assert (r["population"], r["settled"]) == (0, 0) and r["ready"].startswith("ABANDONED")
    with pytest.raises(SystemExit, match="never rerun"):
        RUN.main(["--approval", WORDS])


def test_the_calendar_may_gain_a_closure_after_registration_and_nothing_else_in_the_frozen_values_may_move(frozen, reg, monkeypatch):
    assert FREEZE.main(REGISTER) == 0
    cal = CFG["calendar"]
    closed = {**CFG, "calendar": {**cal, "nyse_full_holidays": cal["nyse_full_holidays"] + ["2027-04-09"]}}
    monkeypatch.setattr(RUN.rules, "load", lambda: closed)
    assert RUN.gate(reg.rows)[2] == {"nyse_full_holidays": ["2027-04-09"]}           # accepted, and handed on for the result to list
    for changed in ({"calendar": {**cal, "nyse_full_holidays": cal["nyse_full_holidays"][1:]}},              # a holiday taken out
                    {"calendar": {**cal, "covered_to": "2028-06-30"}},
                    {"universe": {**CFG["universe"], "extra_banned": CFG["universe"]["extra_banned"] + ["IBIT"]}},
                    {"options": {**CFG["options"], "dte_max": 60}}):
        monkeypatch.setattr(RUN.rules, "load", lambda changed=changed: {**CFG, **changed})
        with pytest.raises(SystemExit, match="rule blocks differ"):
            RUN.gate(reg.rows)
