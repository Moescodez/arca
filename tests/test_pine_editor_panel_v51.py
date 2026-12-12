"""Workflow v51: the Pine editor panel is found relative to the editor, in both TradingView layouts (fixture from runs
12c6ccf7, before the 2026-11-21 change, and daaa6427, after it; account name redacted)."""
import json
from pathlib import Path
from src.research import tradingview_workflow as W
from src.research import tradingview_run_memory as M

FIX = json.loads((Path(__file__).parent/'fixtures/tradingview_tabstrip/pine-editor-panel.json').read_text())

def _edit(nodes):
    return [n for n in nodes if n['role']=='AXTextArea'][0]

def test_script_title_found_in_both_layouts():
    for k in ('before_2026_11_21','after_2026_11_21'):
        r={'nodes':FIX[k]['nodes']}
        pops=W.script_title_popups(r,_edit(r['nodes']))
        assert [p['title'] for p in pops]==['ARCA · VOLMAN · ui probe v1 · 19 Nov · 2'],k

def test_panel_equals_old_prefix_before_change():
    e=_edit(FIX['before_2026_11_21']['nodes'])
    assert W.editor_panel(e)==e['path'][:10]

def test_old_prefix_is_too_wide_after_change():
    r={'nodes':FIX['after_2026_11_21']['nodes']};e=_edit(r['nodes'])
    old=[n for n in r['nodes'] if n['role']=='AXPopUpButton' and n.get('title') and n['path'][:10]==e['path'][:10]]
    assert len(old)==15   # as recorded by editor_settled in daaa6427

def test_single_close_button_in_both_layouts():
    for k in ('before_2026_11_21','after_2026_11_21'):
        r={'nodes':FIX[k]['nodes']};e=_edit(r['nodes'])
        close=[n for n in r['nodes'] if n['role']=='AXButton' and n.get('description')=='Close' and W.in_editor_panel(n,e)]
        assert len(close)==1,k

def test_more_menu_is_never_a_script_title():
    r={'nodes':FIX['after_2026_11_21']['nodes']};e=_edit(r['nodes'])
    assert any(n.get('title')=='More' and W.in_editor_panel(n,e) for n in r['nodes'])
    assert all(p['title']!='More' for p in W.script_title_popups(r,e))

def test_fixture_has_no_account_name():
    assert 'maroo' not in json.dumps(FIX)

def test_old_prefix_rule_gone_and_version():
    src=Path(W.__file__).read_text()
    assert "['path'][:10]" not in src and W.TOOL_VERSION=='native-development-v51'

def test_run_memory_names_the_cause():
    ids=[s[0] for s in M.SIGNATURES]
    assert 'pine_editor_panel_scope' in ids
