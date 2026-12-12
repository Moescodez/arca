"""Saved-job lock recovery: every check, on a synthetic job (no TradingView)."""
import json
import pytest
from src.research import tradingview_recovery_saved as r
from src.research import tradingview_workflow as native
from pathlib import Path

FIX = Path(__file__).resolve().parent / "fixtures/tradingview_tabstrip"
JOB = "f42bb605a3f44d1ab2e62da3abd905d0"
STATE = {"mode": "tab_v14", "original_titles": ["NVDA / SKH"], "pid": 7752}


def observed(tabs="one-tab.json", pid=9000, titles=("NVDA / SKH",)):
    nodes = json.loads((FIX / tabs).read_text())["nodes"]
    for n in nodes:
        if n.get("AXRole") == "AXWindow":
            n["AXTitle"] = titles[0]
    return {"running": True, "pid": pid, "nodes": nodes}


@pytest.fixture
def job(tmp_path, monkeypatch):
    home = tmp_path / "native"; folder = home / JOB; (folder / "actions").mkdir(parents=True)
    state = tmp_path / "session.json"; state.write_text(json.dumps(STATE))
    monkeypatch.setattr(native, "HOME", home); monkeypatch.setattr(native, "STATE", state)
    (folder / "original-session.json").write_text(json.dumps(STATE))
    (folder / "prior-editor.json").write_text(json.dumps({"title": "Owner script", "source": "owner source"}))
    (folder / "steps.json").write_text(json.dumps([
        {"operation": "switch_symbol", "outcome": "verified", "from_symbol": "BATS:NVDA, 1 hour"},
        {"operation": "restore_editor", "outcome": "verified"}]))
    requests = [
        {"operation": "tab_begin"}, {"operation": "click", "label": "Create new layout"},
        {"operation": "text", "label": "", "text": "ThesisIQ Research f42bb605a3"}, {"operation": "click", "label": "NVDA"},
        {"operation": "text", "label": "NVDA", "text": native.SYMBOL}, {"operation": "key", "label": native.SYMBOL, "key": "enter"},
        {"operation": "click", "label": "Owner script"}, {"operation": "copy", "label": r.EDITOR},
        {"operation": "text", "label": r.EDITOR, "text": native.SOURCE.read_text()},
        {"operation": "text", "label": "ThesisForge Research Demo v5", "text": "ThesisIQ Native f42bb605a3"},
        {"operation": "text", "label": r.EDITOR, "text": "owner source"}, {"operation": "tab_restore"}]
    for i, rq in enumerate(requests):
        (folder / "actions" / f"request-{1000 + i}.json").write_text(json.dumps(rq))
    return folder


def test_all_checks_pass_and_release_archives_the_lock_with_artifacts_named(job):
    report = r.assess(JOB, observed())
    assert report["can_release"], report["checks"]
    assert report["saved_artifacts"] == {"layout name": "ThesisIQ Research f42bb605a3", "script name": "ThesisIQ Native f42bb605a3"}
    receipt = r.release(JOB, observed())
    assert receipt["released"] and not native.STATE.exists()
    assert native.STATE.with_name(f"restored-workflow-{JOB}-saved-release.json").exists()
    assert (job / "lock-release-saved.json").exists()


def test_unaccounted_text_or_label_keeps_the_lock(job):
    (job / "actions" / "request-2000.json").write_text(json.dumps({"operation": "text", "label": "x", "text": "something else"}))
    (job / "actions" / "request-2001.json").write_text(json.dumps({"operation": "click", "label": "Delete layout"}))
    report = r.release(JOB, observed())
    assert not report["released"] and native.STATE.exists()
    detail = [c for c in report["checks"] if c["check"] == "every_action_accounted"][0]["detail"]
    assert "unaccounted text" in detail and "Delete layout" in detail


@pytest.mark.parametrize("change,failing", [
    (dict(tabs="two-tabs.json"), "single_tab_present"),
    (dict(pid=7752), "tradingview_restarted"),
    (dict(titles=("MNQ1! / ThesisIQ Research f42bb605a3",)), "original_windows_present"),
])
def test_live_state_checks_keep_the_lock(job, change, failing):
    report = r.assess(JOB, observed(**change))
    assert not report["can_release"] and [c["check"] for c in report["checks"] if not c["passed"]] == [failing]


def test_unverified_editor_restore_or_foreign_checkpoint_keeps_the_lock(job):
    (job / "steps.json").write_text(json.dumps([{"operation": "switch_symbol", "outcome": "verified", "from_symbol": "BATS:NVDA, 1 hour"}]))
    native.STATE.write_text(json.dumps(dict(STATE, pid=1)))
    failed = {c["check"] for c in r.assess(JOB, observed())["checks"] if not c["passed"]}
    assert {"owner_editor_restored", "checkpoint_owned_by_job"} <= failed


def test_existing_five_check_tool_is_unchanged():
    src = (Path(__file__).resolve().parents[1] / "src/research/tradingview_recovery.py").read_text()
    assert "job_changed_nothing_saved" in src and "saved" not in src.split("def release")[0].split("job_changed_nothing_saved")[0][-200:]


def test_v2_accounts_the_workflows_own_settings_date_and_trade_tab_steps(job):
    extra = [{"operation": "click", "role": "AXButton", "label": "Settings"},
             {"operation": "click", "role": "AXButton", "label": "Nov 1, 2023 — Nov 16, 2026"},
             {"operation": "click", "role": "AXRadioButton", "label": ""},
             {"operation": "text", "role": "AXTextField", "label": "2023-11-01", "text": "2025-03-17"},
             {"operation": "text", "role": "AXTextField", "label": "2026-11-16", "text": "2026-01-02"}]
    for i, rq in enumerate(extra):
        (job / "actions" / f"request-{3000 + i}.json").write_text(json.dumps(rq))
    assert r.assess(JOB, observed())["can_release"]
    for i, rq in enumerate([{"operation": "click", "role": "AXButton", "label": ""},          # empty label only on a radio
                            {"operation": "click", "role": "AXStaticText", "label": "Settings"},
                            {"operation": "text", "role": "AXTextField", "label": "", "text": "2027-01-01"}]):
        (job / "actions" / f"request-{4000 + i}.json").write_text(json.dumps(rq))
    detail = [c for c in r.assess(JOB, observed())["checks"] if c["check"] == "every_action_accounted"][0]["detail"]
    assert detail.count("unaccounted") == 3


def test_registered_dates_match_the_demo_preset():
    from src.research import tradingview_presets as presets
    demo = presets.PRESETS["TV-MNQ-OR_RETEST-15-2R-demo-v1"]
    assert set(r.REGISTERED_DATES) == {demo.date_from, demo.date_to}


def _no_editor_restore(job):
    (job / "steps.json").write_text(json.dumps([{"operation": "switch_symbol", "outcome": "verified", "from_symbol": "BATS:NVDA, 1 hour"}]))


def test_owner_reopened_editor_passes_only_when_the_job_never_saved_the_owner_script(job):
    _no_editor_restore(job)
    for i, rq in enumerate([{"operation": "click", "role": "AXMenuItem", "label": "Strategy"},
                            {"operation": "click", "role": "AXButton", "label": "Save"}]):
        (job / "actions" / f"request-{5000 + i}.json").write_text(json.dumps(rq))
    assert not r.assess(JOB, observed())["can_release"]                                   # needs the owner's confirmation
    report = r.release(JOB, observed(), owner_reopened_editor=True)
    assert report["released"] and report["owner_reopened_editor"]


@pytest.mark.parametrize("bad", [
    [{"operation": "click", "role": "AXButton", "label": "Save"}],                       # Save before the job's own script
    [{"operation": "click", "role": "AXMenuItem", "label": "Strategy"}, {"operation": "click", "role": "AXButton", "label": "Don't save"}],
])
def test_owner_confirmation_cannot_override_evidence_of_a_save_or_discard(job, bad):
    _no_editor_restore(job)
    for i, rq in enumerate(bad):
        (job / "actions" / f"request-{6000 + i}.json").write_text(json.dumps(rq))
    report = r.release(JOB, observed(), owner_reopened_editor=True)
    assert not report["released"] and native.STATE.exists()


def test_editor_menu_titled_with_another_runs_script_is_accounted(tmp_path):
    import json
    from src.research import tradingview_recovery_saved as r
    other = tmp_path/'aaaa'
    other.mkdir()
    (other/'registration.json').write_text(json.dumps({'script_name': 'ARCA · History Probe · XAUUSD · 17 Nov'}))
    job = tmp_path/'bbbb'
    (job/'actions').mkdir(parents=True)
    (job/'registration.json').write_text(json.dumps({'layout_name': 'ARCA · Job · 17 Nov', 'script_name': 'ARCA · Job · 17 Nov'}))
    (job/'actions'/'request-1.json').write_text(json.dumps({'operation': 'click', 'role': 'AXPopUpButton', 'label': 'ARCA · History Probe · XAUUSD · 17 Nov'}))
    (job/'actions'/'request-2.json').write_text(json.dumps({'operation': 'click', 'role': 'AXButton', 'label': 'ARCA · History Probe · XAUUSD · 17 Nov'}))
    problems, _, _ = r.account(job)
    assert problems == ["click on unaccounted label 'ARCA · History Probe · XAUUSD · 17 Nov'"]   # only the menu (AXPopUpButton) is allowed
