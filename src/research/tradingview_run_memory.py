"""Run memory for native TradingView runs: classify every attempt, remember fixes, propose (never apply) aliases.

The operator never invents an action inside a run. Learning happens between runs:
  * every job folder under reports/futures/native_workflow/ is classified against a catalogue of failure signatures
    observed since 2026-11-16, each with the fix that resolved it and the version it shipped in;
  * a failure that matches no signature is reported as NEW, for Claude to diagnose from the evidence;
  * when a step could not find a control, the job's last screen record is searched for the closest labels and a
    proposed alias is written to the ledger. A proposal only takes effect after the owner approves it
    (scripts/tradingview_run_memory.py approve ...), which writes config/tradingview_label_aliases.json; the
    workflow reads that file (approved aliases only) when a label is not found.
Read-only over evidence; writes only the ledger and, on approval, the alias file.
"""
from __future__ import annotations

import difflib
import glob
import json
import os
import re
import time
from pathlib import Path

from src.backtest import research_workbench as w

HOME = w.ROOT/'reports/futures/native_workflow'
LEDGER = HOME/'run-memory.json'
ALIASES = w.ROOT/'config/tradingview_label_aliases.json'

# (id, test on the job's text, what happened, the fix, version)
SIGNATURES = [
    ('accessibility_not_granted', r'Invalid request or permission|permission is not granted|has no Accessibility',
     'Operator lacked Accessibility permission', 'Grant permission; setup now waits for it', 'setup scripts'),
    ('native_menu_press_ignored', r'ax_menu_new_window_v11.*"new_windows": 0|"new_windows": 0.*ax_menu_new_window_v11',
     'TradingView ignored an Accessibility press on its New window menu', 'Disposable tab instead of window', 'operator v12+'),
    ('tab_strip_needs_close_buttons', r'No tab entries found', 'A single tab has no Close button',
     'Tabs found by position before New tab', 'operator v13'),
    ('ax_press_ignored_on_web_button', r'ax_in_window_tab_v1[23].*"new_tabs": 0|"new_tabs": 0.*ax_in_window_tab_v1[23]',
     'TradingView ignored an Accessibility press on its New tab button', 'One hit-tested pointer click', 'operator v14'),
    ('content_not_attached_yet', r'Disposable tab content missing or ambiguous \(0\)', 'Inspected before the new tab page attached',
     'Read-only wait up to 15 s', 'workflow v5'),
    ('wrong_symbol_on_new_layout', r'Approved MNQ symbol is not active', 'New layout opened on the last-used symbol',
     'Verified switch through symbol search', 'workflow v6'),
    ('selector_changed_while_rendering', r'Selector changed', 'Page re-rendered between observing and acting',
     'Settle before first click; re-observe (never re-click) on pre-input refusal', 'workflow v7'),
    ('pine_editor_panel_scope', r'Existing Pine ownership cannot be safely restored',
     'Pine editor panel scope too wide: TradingView added one wrapper level on 2026-11-21, so the first-10-steps prefix took in the whole chart toolbar (15 titled pop-ups, not 1) and the editor\'s More menu gained a title (runs 40ef08e0, daaa6427)',
     'Editor panel found relative to the editor text area; More menu ignored', 'workflow v51'),
    ('caps_lock_indicator_window', r'Capslock Enabled',
     'Caps Lock was on: macOS showed its Caps Lock indicator when the Pine editor took focus, and TradingView listed it as a second window (runs a77f2b28, 71e87a10)',
     'Turn Caps Lock off; the launcher now checks it (read-only) before starting', 'launcher 2026-11-21'),
    ('extra_window_after_export', r'window count changed \(2\)', 'A second TradingView window appeared after Download .csv',
     'Read-only wait up to 15 s for it to close', 'workflow v9'),
    ('tab_close_held', r'"restore_workspace", "outcome": "blocked".*"restored_tabs": \[[^\]]*,[^\]]*\]',
     'Tab close click did not close the tab: the job layout had unsaved changes (header "Save all charts..." from the symbol switch on; the v8 re-paste theory was refuted by 500e7edc)',
     'Restore closes the run tab with Don\'t save on that run\'s layout (v16 tidy), then verifies; expected on every run, handled (PASS 65e2216c)', 'workflow v14'),
    ('pine_translation_transient', r'compile_retry|could not be translated from: null|Pine translation failed twice',
     'TradingView answered "Script could not be translated from: null" for an exactly read-back source',
     'Retry Add to chart once on that exact error', 'workflow v14'),
    ('save_button_no_effect', r'"save_own_layout", "outcome": "blocked"', 'Clicking the layout save button did not save',
     'Restore closes the run tab with Don\'t save (v16 tidy) instead', 'workflow v14'),
    ('c1_guard_substring', r'Protected or duplicate tab title', 'The C1 protection matched "C1" inside "MGC1!" and refused the run\'s own tab',
     'C1 matched as a separate word only', 'operator v17'),
    ('interval_not_applied', r'"set_interval", "outcome": "not_applied"|"label": "\d+ minutes"(?:(?!verify_chart).)*"operation": "restore',
     'A verified click on the interval menu row did not change the chart interval',
     'Header interval button first, menu once as fallback, confirmed by the chart description', 'workflow v17'),
    ('symbol_reported_invalid', r"switch_symbol\", \"outcome\": \"retry|does not exist, twice|This symbol doesn't exist",
     'TradingView answered "This symbol doesn\'t exist" for a symbol that resolved in an earlier run',
     'Re-check after 3 s, then repeat the switch once', 'workflow v18'),
    ('accessibility_tree_dropped', r'window count changed \(0\)|Tab bar missing or ambiguous \(0\)',
     'Chromium exposed no windows or no tab bar (accessibility tree not built or dropped), e.g. after a restart',
     'Operator v18 pins AXManualAccessibility and waits up to 6 s', 'operator v18'),
    ('symbol_button_untitled', r"Symbol button for '[^']+' missing or ambiguous \(0\)",
     'The header symbol button was not titled with the ticker (seen on OANDA:XAUUSD)', 'Use the legend\'s single "Change symbol" button', 'workflow v21'),
    ('symbol_alias_not_accepted', r'"label": "Micro Gold Futures"(?:(?!switch_symbol\", \"outcome\": \"verified).)*Observable postcondition timed out|Observable postcondition timed out(?:(?!switch_symbol\", \"outcome\": \"verified).)*"label": "Micro Gold Futures"',
     'The switch worked but TradingView named the chart COMEX_MINI_DL:MGC1!, which the preset did not accept', 'Preset accepts COMEX_MINI_DL / COMEX_MINI ids', 'workflow v23'),
    ('symbol_search_ladder_exhausted', r'Symbol search did not open by click, press or visual click',
     'No route opened the symbol search: exact click (4 looks), AXPress and coarse visual click, on the header and legend buttons',
     'Send Claude a screenshot of the chart header during the run; the manual census is the fallback', 'workflow v31'),
    ('symbol_button_covered_by_label', r'expected AXButton[^"]*hit AXStaticText(?:(?!symbol_button\", \"outcome\": \"opened).)*$',
     'The symbol button\'s centre hit its own text label on the shared layout (runs 11e9f29b, 97a944a9), so the exact click was refused',
     'Verified ladder: exact click, then AXPress, then coarse visual click; header then legend button', 'workflow v31'),
    ('window_moved_during_run', r'Original window moved or resized',
     'The TradingView window frame changed after the run began (run b6ad2066, ~8 s in), so Operator v19 refused every later step',
     'Workflow v32 waits for a stable window frame before beginning; the launcher retries once after recovery', 'workflow v32'),
    ('window_never_stable', r'window kept moving or resizing for 30 s',
     'The TradingView window kept moving for 30 s before the run (nothing was opened)',
     'Leave TradingView on one display, not minimised or full-screen animating, then rerun', 'workflow v32'),
    ('session_toggle_covered', r'expected AXPopUpButton\s+hit AXGroup|Session toggle covered',
     'The session (RTH/ETH) toggle was covered by the Strategy Tester panel the shared layout kept open (runs 7a607a73, 6c3773ec)',
     'Workflow v33 collapses the strategy report, then the panel, and repeats the exact click', 'workflow v33'),
    ('daily_range_button_covered', r"expected AXButton\s+hit AXGroup.*Year to day|Daily range button covered|label.: .Year to day in 1 day intervals",
     'The daily-chart range button (bottom bar) was covered by the Strategy Tester panel the shared layout kept open (run e8d84d81)',
     'Workflow v35: no clearing for this button (collapsing hid it and a news headline was clicked, run 4a9b0054); go to the interval menu, exact click or AXPress on the 1 day row', 'workflow v35'),
    ('tab_bar_unnamed_button', r'Unexpected element among tab entries: AXButton',
     'After TradingView relaunches on 2026-11-20 a nameless button sat before the first tab, so Operator v19 refused every tab read',
     'Operator v20 skips one first, nameless, text-free, button-free AXButton (never clicks it); anything else still stops', 'operator v20'),
    ('postcondition_timeout', r'Observable postcondition timed out', 'An expected control never appeared',
     'See alias proposals for this job; e.g. "Collapse strategy report" (workflow v8)', 'workflow v8 (one case)'),
]


def _read(p):
    try:
        return json.loads(Path(p).read_text())
    except (OSError, ValueError):
        return None


def job_text(folder: Path) -> str:
    parts = []
    for name in ('outcome.json', 'steps.json', 'window-snapshot-at-failure.json'):
        v = _read(folder/name)
        if v is not None:
            parts.append(json.dumps(v, ensure_ascii=False))
    return '\n'.join(parts)


def classify(folder: Path) -> dict:
    outcome = _read(folder/'outcome.json') or {}
    text = job_text(folder)
    kind = 'lifecycle_test' if 'lifecycle' in folder.name else 'native_run'
    passed = outcome.get('passed') is True or outcome.get('state') == 'completed'
    hits = [s for s in SIGNATURES if re.search(s[1], text, re.S)]
    version = (_read(folder/'registration.json') or {}).get('version')
    legacy = version == 'native-development-v1'   # window-based operators v9/v10, retired by the v14 tab lifecycle
    steps = _read(folder/'steps.json') or []
    verified = [s['operation'] for s in steps if s.get('outcome') == 'verified' and s.get('operation') != 'control']
    return {'job': folder.name, 'kind': kind, 'at': os.path.getmtime(folder/'outcome.json') if (folder/'outcome.json').exists() else None,
            'passed': passed, 'restored': outcome.get('restored', outcome.get('passed')), 'verified_steps': verified,
            'signatures': [h[0] for h in hits], 'legacy': legacy, 'version': version,
            'new_failure': (not passed) and bool(outcome) and not hits and not legacy,
            'error': (outcome.get('error') or (outcome.get('begin') or {}).get('error') or '')[:300]}


def screen_labels(folder: Path) -> set:
    """Every (role, label) the job's operator observed, across all its recorded screens."""
    labels = set()
    for p in sorted(glob.glob(str(folder/'actions'/'response-*.json'))):
        r = _read(p) or {}
        out = r.get('stdout', '') if isinstance(r, dict) else ''
        for line in reversed(out.strip().splitlines()):
            try:
                j = json.loads(line)
            except ValueError:
                continue
            if isinstance(j, dict) and 'nodes' in j:
                labels |= {(n.get('role'), (n.get('title') or n.get('description') or '').strip()) for n in j['nodes']}
            break
    return labels


def missing_labels(folder: Path) -> list[str]:
    """Labels a run waited for and never saw, from its error text."""
    text = job_text(folder)
    found = re.findall(r"Observed selector '([^']+)' is missing", text)
    if 'Observable postcondition timed out' in text:
        steps = _read(folder/'steps.json') or []
        cut = next((i for i, s in enumerate(steps) if s.get('operation') in ('restore_editor', 'restore_workspace')), len(steps))
        controls = [s.get('label') for s in steps[:cut] if s.get('operation') == 'control']   # before restore began
        prior = (_read(folder/'prior-editor.json') or {}).get('title')
        while controls and controls[-1] in {prior, 'Pine Editor', "Don't save"}:            # restore_editor's own clicks
            controls.pop()
        if controls and controls[-1] in ('Save', 'Add to chart'):
            found.append('Close strategy report')
    return sorted(set(found))


def propose(folder: Path) -> list[dict]:
    labels = [(r, l) for r, l in screen_labels(folder) if l and len(l) < 80]
    if not labels:
        return []
    out = []
    for want in missing_labels(folder):
        if any(l == want for _, l in labels):
            continue
        scored = sorted(((difflib.SequenceMatcher(None, want.lower(), l.lower()).ratio(), r, l) for r, l in labels), reverse=True)[:3]
        for score, role, label in scored:
            if score >= 0.7:
                out.append({'job': folder.name, 'wanted': want, 'candidate': label, 'role': role, 'similarity': round(score, 2)})
    return out


def approved_aliases() -> dict:
    v = _read(ALIASES)
    return v.get('aliases', {}) if isinstance(v, dict) else {}


def approve(wanted: str, candidate: str, by: str = 'owner') -> dict:
    data = _read(ALIASES) or {'note': 'Approved label aliases for tradingview_workflow; edited only by approve()', 'aliases': {}, 'history': []}
    data['aliases'].setdefault(wanted, [])
    if candidate not in data['aliases'][wanted]:
        data['aliases'][wanted].append(candidate)
    data['history'].append({'at': time.time(), 'wanted': wanted, 'candidate': candidate, 'approved_by': by})
    ALIASES.parent.mkdir(parents=True, exist_ok=True)
    ALIASES.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    return data


def build() -> dict:
    jobs = [Path(p) for p in glob.glob(str(HOME/'*')) if Path(p).is_dir() and (Path(p)/'outcome.json').exists()]
    rows = sorted((classify(f) for f in jobs), key=lambda r: r['at'] or 0)
    proposals = [p for f in jobs for p in propose(f)]
    approved = approved_aliases()
    proposals = [p for p in proposals if p['candidate'] not in approved.get(p['wanted'], [])]
    counts = {}
    for r in rows:
        for s in r['signatures']:
            c = counts.setdefault(s, {'count': 0, 'first': r['job'], 'last': r['job']})
            c['count'] += 1
            c['last'] = r['job']
    ledger = {'built_at': time.time(), 'jobs': rows, 'signatures': {s[0]: {'what': s[2], 'fix': s[3], 'shipped_in': s[4], **counts.get(s[0], {'count': 0})}
                                                                    for s in SIGNATURES},
              'new_failures': [r['job'] for r in rows if r['new_failure']], 'alias_proposals': proposals, 'approved_aliases': approved}
    w.write(LEDGER, ledger)
    return ledger
