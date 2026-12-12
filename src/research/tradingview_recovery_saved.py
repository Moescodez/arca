"""Saved-job lock recovery (v1, owner-approved 2026-11-16). Separate from, and stricter than, tradingview_recovery.

tradingview_recovery releases a lock only for a job that changed nothing. A native run that got as far as saving
creates its own layout and script by design, so it can never pass that check. This module releases such a lock
only when every one of the following is proven from the job's own evidence and the live app:

  1. checkpoint_owned_by_job: the live checkpoint equals this job's saved copy.
  2. every_action_accounted: every non-read operator request in actions/ is a known workflow step, on an allowed
     label, and every typed text is one of the job's own values (layout name, approved symbol, registered Pine
     source, the owner's prior editor text read back earlier, the job's script name).
  3. owner_editor_restored: if the job read the owner's Pine editor, its restore_editor step is verified.
  4. tradingview_observed, tradingview_restarted, original_windows_present: as in tradingview_recovery.
  5. single_tab_present: the tab bar holds exactly one tab again (structure only; the observer reads no text).

The release receipt names every artifact the job saved. Nothing is deleted, closed, opened or edited here.
"""
import glob
import hashlib
import json
import os
import re
import time

from src.research import tradingview_desktop as observer
from src.research import tradingview_workflow as native
from src.research.tradingview_recovery import window_titles

VERSION = 'saved-job-recovery-v10'  # v10 (owner 2026-11-21 "build Operator v20 so it ignores the button"): the tab count skips one nameless, text-free, button-free AXButton before the first tab entry, the same rule as Operator v20; v9 (owner-approved 2026-11-19 "approve auditor v9"): table presets also accept AXPress on the legend-row 'Remove' button (workflow v45: hover-only button); v8 (owner-approved 2026-11-19 "approve auditor v8"): table presets only: the legend toggles 'Show indicators legend'/'Show indicator legend', the UI probe's own legend menu 'More options for ARCA VOLMAN ui probe v1' (click, escape) and its 'Remove' item (workflow v38/v39); never the study's; v7 (owner-approved 2026-11-19 "approve auditor v7"): workflow v36 table presets only, scoped to the job's own preset: Create new > preset.script_type, the estimator dropdown and its option (modes W1 + the preset's shot modes; never E2), escape on that dropdown, results-page numbers typed into an AXTextField, and the Indicator menu item counts as the job creating its own script; v6 (owner-approved 2026-11-19 "approve auditor v6"): + daily-interval labels 'Year to day in 1 day intervals' (workflow v25 range button) and '1 day' (workflow v35 interval menu row, click or AXPress; run 4a9b0054); v5 (owner-approved 2026-11-19 "approve auditor changes"): + workflow v31/v33 labels; the job's own Pine source accepted by its run-time binding in tool-bindings.json (job d48fc7a5 ran before the preset was re-pinned); v4: + editor script menu showing another registered ARCA run's own script (66a74543); v3: + owner-reopened editor path, proven by request order (3a24ba60 never reached restore_editor)
EDITOR = 'Editor content;Press Alt+F1 for Accessibility Options.'
PROBE_MORE = 'More options for ARCA VOLMAN ui probe v1'   # v8: the only legend menu a table job may open
STATIC_LABELS = {
    'click': {'Create new layout', 'Create', 'Chart interval', '15 minutes', 'Electronic trading hours', 'Regular trading hours',
              'Create new', 'Strategy', "Don't save", 'Add to chart', 'Save script', 'Save', 'Custom date range', 'Download .csv',
              'Execute registered study', 'Inputs', 'Maximize panel', 'Ok', 'Cancel', 'Properties', 'Select', 'Update report',
              'Coverage receipt only: no orders', 'Untitled script', 'Close', 'Restore panel', '5 minutes', 'Change symbol',
              'Save all charts for all symbols and intervals on your layout',   # workflow v12 save_own_layout
              'Collapse strategy report', 'Collapse panel',                      # workflow v33 session_popup clears the way
              'Year to day in 1 day intervals', '1 day'},                        # v6: daily interval (workflow v25 / v35)
    'visual_click': {'Pine Editor', 'Inputs', 'Properties', 'Ok', 'Cancel', 'Select', 'Execute registered study',
                     'Coverage receipt only: no orders', 'Maximize panel', 'Restore panel', 'Update report',
                     'Change symbol'},                                                  # workflow v31 symbol-search ladder
}
# Workflow-defined actions whose label is not a constant, each tied to its control type.
REGISTERED_DATES = {'2025-03-17': 'registered start date', '2026-01-02': 'registered end date'}   # tradingview_workflow.date_range
DATE_RANGE_LABEL = re.compile(r'^[A-Z][a-z]{2} \d{1,2}, \d{4} — [A-Z][a-z]{2} \d{1,2}, \d{4}$')        # testing-range button
ROLE_LABELS = {('AXButton', 'Settings'), ('AXRadioButton', '')}                                       # strategy settings; trade-list tab


def _tree(nodes):
    root, stack = None, []
    for n in nodes:
        n = dict(n, kids=[], parent=None)
        while stack and stack[-1]['depth'] >= n['depth']:
            stack.pop()
        if stack:
            n['parent'] = stack[-1]
            stack[-1]['kids'].append(n)
        else:
            root = n
        stack.append(n)
    return root


def _walk(e):
    yield e
    for k in e['kids']:
        yield from _walk(k)


def tab_count(observed):
    """Tab entries before the in-window New tab group (Operator v13/v14 rule); None if not identifiable."""
    nodes = observed.get('nodes') or []
    if not nodes or not all('depth' in n for n in nodes):
        return None
    named = lambda e, l: l in (e.get('AXDescription'), e.get('AXTitle'))
    buttons = [e for e in _walk(_tree(nodes)) if e.get('AXRole') == 'AXButton' and named(e, 'New tab')]
    if len(buttons) != 1 or not buttons[0]['parent'] or not buttons[0]['parent']['parent']:
        return None
    holder = buttons[0]['parent']
    kids = holder['parent']['kids']
    entries = kids[:kids.index(holder)]
    if entries and inert_tab_bar_button(entries[0]):
        entries = entries[1:]     # Operator v20 rule: one such button, first only, is not a tab
    return len(entries)


def inert_tab_bar_button(e):
    """A nameless AXButton with no text and no other button inside (Operator v20's inertTabBarButton)."""
    inner = list(_walk(e))[1:]
    return (e.get('AXRole') == 'AXButton' and not e.get('AXTitle') and not e.get('AXDescription')
            and not any(x.get('AXRole') in ('AXButton', 'AXStaticText') for x in inner))


def other_run_scripts(folder):
    """Script names that other registered native jobs created (run names start with 'ARCA · ')."""
    names = set()
    for reg in folder.parent.glob('*/registration.json'):
        if reg.parent == folder:
            continue
        try:
            n = json.loads(reg.read_text()).get('script_name')
        except ValueError:
            continue
        if n and n.startswith('ARCA · '):
            names.add(n)
    return names


def account(folder):
    """Return (problems, artifacts, counts) for every non-read request the job sent."""
    ident = folder.name
    _reg = json.loads((folder/'registration.json').read_text()) if (folder/'registration.json').exists() else {}
    layout = _reg.get('layout_name') or 'ThesisIQ Research ' + ident[:10]
    script = _reg.get('script_name') or 'ThesisIQ Native ' + ident[:10]
    steps = json.loads((folder/'steps.json').read_text()) if (folder/'steps.json').exists() else []
    prior = json.loads((folder/'prior-editor.json').read_text()) if (folder/'prior-editor.json').exists() else None
    tickers = {s['from_symbol'].split(',')[0].split(':')[-1] for s in steps if s.get('operation') == 'switch_symbol' and s.get('from_symbol')}
    from src.research import tradingview_presets as presets
    reg = json.loads((folder/'registration.json').read_text()) if (folder/'registration.json').exists() else {}
    preset = presets.PRESETS.get(reg.get('preset') or 'TV-MNQ-OR_RETEST-15-2R-demo-v1')
    texts = {layout: 'layout name', script: 'script name', **REGISTERED_DATES}
    if preset:   # the job's own registered preset: its symbol, Pine source and Strategy Tester window
        texts.update({preset.symbol: 'approved symbol', preset.source.read_text(): 'registered Pine source',
                      preset.date_from: 'registered start date', preset.date_to: 'registered end date'})
    # v5: the sha256 of this preset's own Pine source as bound when the job ran (workflow code_bindings -> tool-bindings.json),
    # so re-pinning the preset afterwards cannot make the job's own typed source look foreign. Only that one path counts.
    bindings = json.loads((folder/'tool-bindings.json').read_text()) if (folder/'tool-bindings.json').exists() else {}
    bound_source = bindings.get(str(preset.source.relative_to(native.w.ROOT))) if preset else None
    if prior:
        texts[prior['source']] = "owner's prior editor text (restored)"
    dynamic = {script, layout, 'Untitled script'} | ({prior['title']} if prior else set())
    # v7: workflow v36 table presets (indicator results as chart tables), accepted only for the job's own table preset.
    table = bool(preset and getattr(preset, 'table_shots', ()))
    tmodes = ({'W1'} | {m for _, m, _ in preset.table_shots}) - {'E2'} if table else set()
    tpages = {str(pg) for _, _, pg in preset.table_shots} if table else set()
    if preset:
        dynamic.add(preset.symbol_short)      # the header symbol button on a repeated switch (workflow v18)
        if preset.search_result:
            dynamic.add(preset.search_result)  # the exact symbol-search result row (workflow v22)
    problems, artifacts, counts = [], {}, {}
    for p in sorted(glob.glob(str(folder/'actions'/'request-*[0-9].json')), key=lambda q: int(re.search(r'request-(\d+)', q).group(1))):
        rq = json.loads(open(p).read())
        op, label = rq.get('operation'), rq.get('label', '')
        counts[op] = counts.get(op, 0)+1
        if op in ('inspect', 'tab_begin', 'tab_restore', 'list_tabs'):
            continue
        if op == 'tidy_tabs':   # workflow v14 restore fallback: closes only this job's own tab (Don't save on its layout)
            spec = json.loads(rq.get('text') or '{}')
            if spec.get('own') != [layout] or len(spec.get('close', [])) != 1:
                problems.append(f'tidy_tabs beyond this job\'s own tab: {spec}')
            continue
        if op in ('click', 'visual_click', 'press'):
            role = rq.get('role')
            if table and op == 'click' and role == 'AXMenuItem' and label == preset.script_type:
                continue   # v7: Pine editor Create new > Indicator
            if table and op == 'click' and role == 'AXButton' and label in ('Show indicators legend', 'Show indicator legend', PROBE_MORE):
                continue   # v8: expand the legend; the UI probe's own legend menu (never the study's)
            if table and op == 'click' and role in ('AXMenuItem', 'AXStaticText', 'AXButton', 'AXRow') and label == 'Remove':
                continue   # v8: remove an earlier UI-probe instance
            if table and op == 'press' and role == 'AXButton' and label == 'Remove':
                continue   # v9: the same Remove button pressed with AXPress (hover-only button)
            if table and op == 'click' and role in ('AXComboBox', 'AXPopUpButton') and label in tmodes:
                continue   # v7: the estimator dropdown, labelled by its current value
            if table and op in ('click', 'press') and role in ('AXMenuItem', 'AXRow', 'AXStaticText') and label in tmodes:
                continue   # v7: the chosen estimator option
            if (role, label) in ROLE_LABELS or (role == 'AXButton' and DATE_RANGE_LABEL.match(label)):
                continue
            if op == 'click' and role == 'AXPopUpButton' and label in other_run_scripts(folder):
                continue   # the Pine editor's script menu, titled with a script an earlier ARCA run created and left open
            if label not in STATIC_LABELS.get(op, STATIC_LABELS['click']) | dynamic | tickers:
                problems.append(f'{op} on unaccounted label {label!r}')
        elif op == 'copy':
            if label != EDITOR:
                problems.append(f'copy outside the Pine editor: {label!r}')
        elif op == 'key':
            if (rq.get('key'), label) == ('escape', 'Chart interval'):    # workflow v17: close the interval menu before the fallback
                continue
            if table and rq.get('key') == 'escape' and rq.get('role') in ('AXComboBox', 'AXPopUpButton') and label in tmodes:
                continue   # v7: close the estimator dropdown after a failed selection
            if table and rq.get('key') == 'escape' and rq.get('role') == 'AXButton' and label == PROBE_MORE:
                continue   # v8: close the probe's legend menu after a failed removal
            if rq.get('key') != 'enter' or label != (preset.symbol if preset else native.SYMBOL):
                problems.append(f'key {rq.get("key")!r} on {label!r}')
        elif op == 'text':
            what = texts.get(rq.get('text'))
            if what is None and table and rq.get('role') == 'AXTextField' and rq.get('text') in tpages:
                what = 'table results page (v7)'
            if what is None and bound_source and hashlib.sha256(rq.get('text', '').encode()).hexdigest() == bound_source:
                what = 'registered Pine source (as bound when the job ran)'
            if what is None:
                problems.append(f'unaccounted text typed into {label!r} ({len(rq.get("text", ""))} chars, sha256 '
                                f'{hashlib.sha256(rq.get("text", "").encode()).hexdigest()[:12]})')
            elif what in ('layout name', 'script name'):
                artifacts[what] = rq['text']
        else:
            problems.append(f'unknown operation {op!r}')
    return problems, artifacts, counts


def editor_never_saved(folder):
    """True when the job's requests prove the owner's script was never saved and no edits were discarded:
    no "Don't save" click, and every Save click came after the job created its own new script (Strategy or Indicator)."""
    created, problems = False, []
    for p in sorted(glob.glob(str(folder/'actions'/'request-*[0-9].json')), key=lambda q: int(re.search(r'request-(\d+)', q).group(1))):
        rq = json.loads(open(p).read())
        if rq.get('operation') not in ('click', 'visual_click'):
            continue
        if rq.get('label') == "Don't save":
            problems.append("Don't save was clicked")
        if rq.get('label') in ('Strategy', 'Indicator') and rq.get('role') == 'AXMenuItem':   # v7: Indicator (table presets)
            created = True
        if rq.get('label') in ('Save', 'Save script') and not created:
            problems.append('Save clicked before the job created its own script')
    return not problems, problems


def assess(identity, observed=None, owner_reopened_editor=False):
    if not identity.isalnum() or len(identity) > 40:
        raise ValueError('Invalid job identity')
    folder = native.HOME/identity
    observed = observer.invoke('observe') if observed is None else observed
    checks = []

    def check(name, passed, detail):
        checks.append({'check': name, 'passed': bool(passed), 'detail': detail})

    state = json.loads(native.STATE.read_text()) if native.STATE.exists() else None
    saved = folder/'original-session.json'
    original = json.loads(saved.read_text()) if saved.exists() else None
    check('checkpoint_owned_by_job', state is not None and state == original, "Live checkpoint must equal this job's saved copy")
    problems, artifacts, counts = account(folder) if folder.is_dir() else (['job folder missing'], {}, {})
    check('every_action_accounted', not problems and counts, f'{sum(counts.values())} requests {counts}; problems: {problems or "none"}')
    steps = json.loads((folder/'steps.json').read_text()) if (folder/'steps.json').exists() else []
    read_editor = (folder/'prior-editor.json').exists()
    restored = any(s.get('operation') == 'restore_editor' and s.get('outcome') == 'verified' for s in steps)
    unsaved, why = editor_never_saved(folder) if folder.is_dir() else (False, ['job folder missing'])
    if restored or not read_editor:
        check('owner_editor_restored', True, 'restore_editor verified' if restored else 'job never read the owner editor')
    elif owner_reopened_editor:
        title = json.loads((folder/'prior-editor.json').read_text())['title']
        check('owner_editor_restored', unsaved, f'owner attests {title!r} is reopened in Pine Editor; job never saved it: '
              + ('proven (no Don\'t save; every Save after the job created its own script)' if unsaved else f'NOT proven: {why}'))
    else:
        check('owner_editor_restored', False, 'restore_editor NOT verified; reopen your script in Pine Editor, then confirm')
    pid = observed.get('pid')
    running = bool(observed.get('running')) and isinstance(pid, int)
    check('tradingview_observed', running, f'Observed process {pid}' if running else observed.get('error') or 'TradingView is not running')
    check('tradingview_restarted', isinstance(pid, int) and state is not None and pid != state.get('pid'),
          f'Checkpoint process {state.get("pid") if state else None}, current process {pid}')
    titles = window_titles(observed)
    expected = sorted(state['original_titles']) if state else None
    check('original_windows_present', expected is not None and sorted(titles) == expected, f'Expected exactly {expected}; observed {titles}')
    tabs = tab_count(observed)
    check('single_tab_present', tabs == 1, f'Tabs observed: {tabs}')
    return {'job': identity, 'version': VERSION, 'checks': checks, 'can_release': all(c['passed'] for c in checks),
            'saved_artifacts': artifacts, 'observed_titles': titles}


def release(identity, observed=None, owner_reopened_editor=False):
    report = assess(identity, observed, owner_reopened_editor)
    if not report['can_release']:
        return {**report, 'released': False}
    target = native.STATE.with_name(f'restored-workflow-{identity}-saved-release.json')
    if target.exists():
        raise ValueError('Release receipt already exists')
    folder = native.HOME/identity
    receipt = {**report, 'owner_reopened_editor': owner_reopened_editor, 'released': True, 'released_at': time.time(), 'research_rerun': False, 'workspace_modified': False,
               'job_outcome_unchanged': True, 'autonomous_native_success': False,
               'note': 'Saved artifacts remain in the TradingView account; nothing was deleted'}
    native.w.write(folder/'lock-release-saved.json', receipt)
    (folder/'lock-release-saved.sha256').write_text(native.w.sha(folder/'lock-release-saved.json'))
    native.STATE.rename(target)
    with (native.HOME/'engineering-interventions.jsonl').open('a') as log:
        log.write(json.dumps({'at': receipt['released_at'], 'job': identity, 'kind': 'saved_job_lock_release', 'version': VERSION,
                              'saved_artifacts': report['saved_artifacts'],
                              'action': 'Owner closed the extra tab and restarted TradingView; lock archived after all saved-job checks passed'})+'\n')
    return receipt
