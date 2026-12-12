"""Versioned whole-operation TradingView tool. No model-supplied UI instructions.

Uses the existing guarded host input implementation and immutable Observer/v9.
Unresolved native callback warning blocks promotion, not diagnostic development.
"""
import csv
import fcntl
import hashlib
import importlib
import io
import json
from pathlib import Path
import shutil
import signal
import math
import re
import subprocess
import sys
import time
from src.backtest import research_workbench as w
from src.research import tradingview_desktop as observer
from src.research import tradingview_presets as presets
from src.research import pine_lookahead

HOME=w.ROOT/'reports/futures/native_workflow'
TOOL_VERSION='native-development-v51'  # v51: the Pine editor's panel is found relative to the editor (its path minus the last 11 steps), not as the window's first 10 steps; TradingView added one wrapper level on 2026-11-21, so the old prefix took in the whole chart toolbar, and the editor's 'More' menu, now titled, is not a script title (runs 40ef08e0, daaa6427); v50: Operator v20 (tolerates one nameless, button-free AXButton before the first tab entry, seen after the 2026-11-20 relaunches; snapshots unreadable-1795203513/-1795204269); v49: the run-once rule honours the owner-approved re-display of job ab72b190 (rerun-approvals.json; computed, never captured or seen); v48: 'Add to chart' gets up to 3 more looks when briefly covered; a registered table trial counts as run only once its script may have computed on a chart (compile verified or Add to chart issued), not when it was only pasted (run 0a2590d9); v47: the estimator option is the AXMenuItem (its child AXStaticText has the same label and made the choice look ambiguous; run 9cb3799d); v46: hover-only legend buttons (Remove, Settings) are pressed with AXPress first; a pointer click that misses (hit-test mismatch) is recorded, not fatal (run 427d521d); v45: table presets return to the shared dark layout (a fresh layout's light chart drew the table behind the candles, run 7b490490) and remove earlier probe instances with click, then AXPress, on their legend-row Remove button; v44: the script's legend Settings button falls back to AXPress when the pointer click opens nothing (hover-only legend buttons; run 7b490490); v43: table captures look again every 6 s for up to 60 s while the table is not yet found, recording numbers-only diagnostics (run 805a670e); v42: table presets run on their own fresh layout (named like the run's script), so no earlier table script shares the chart; leftover removal through hover-only legend buttons is no longer needed (runs b100878d, b2537ed6, b6de0335); v41: the legend-row Remove button gets a second click when the first only hovered the row (run b2537ed6); v40: earlier probe instances are removed with their own legend-row 'Remove' button (the legend menu exposes no items; run 7b57292a); v39: table presets remove earlier UI-probe instances left on the autosaved run layout (legend 'More options' > 'Remove') and stop if an earlier study instance is there (run b100878d: four probe instances); v38: table presets expand the collapsed chart legend ('Show indicators legend') so the indicator's title and Settings are reachable (run d79c133c); v37: the save dialog's name field is also recognised when TradingView proposes 'title N' because a script of that title already exists (run e981ca8f); v36: table presets (indicator scripts whose results are chart tables): Create new uses the preset's script type, the indicator's own Settings opens its Inputs, the estimator dropdown and results-page field are set and verified, and each table is captured as a screenshot of the TradingView window only (macOS screencapture -l, no input); v35: v34's clearing is withdrawn for the daily range button (run 4a9b0054: collapsing the report hid the bottom range bar, and the role-only hit test then accepted a news-headline button at the same point, opening an article); a covered range button now goes straight to the interval menu, whose '1 day' row is clicked exactly or, when the row lies outside the visible menu (hit-test mismatch), pressed with AXPress (no pointer); v34: the daily-chart range button ('Year to day in 1 day intervals') clears a covering Strategy Tester panel the same way (collapse report, then panel) before the same exact click, and a still-covered button falls through to the interval menu instead of ending the run (run e8d84d81); v33: session toggle clears a covering Strategy Tester panel (collapse report, then panel) before the same exact click (runs 7a607a73, 6c3773ec); v32: begin only after the TradingView window frame is stable (read-only CoreGraphics bounds; run b6ad2066 'Original window moved or resized'); v31: symbol search opened by a verified ladder (click, AXPress, coarse visual click; header then legend button), each route accepted only when a new search field appears (runs 11e9f29b, 97a944a9); v30: covered header symbol button falls back to the legend's 'Change symbol' button (run 1dc44593); v29: symbol switch waits up to 3 more looks when the button is covered (run b634fb2b); v28: unattended runs re-check the TV-UNATTENDED gate inside the workflow; v27: one Save re-click when the script-name dialog did not open (run 96fc066a); v26: one shared run layout 'ARCA · Research runs', reused every run; v25: daily charts via the bottom-bar 1-day range button (runs 30ab3db0, 3f9369ca); v24: strategy-named runs ('ARCA · <strategy> · <d Mon>') on Operator v19
PRESET='TV-MNQ-OR_RETEST-15-2R-demo-v1'
SOURCE=w.ROOT/'recovery/bridge-operator-v5/demo/ThesisForge_Research_Demo_v5.pine'
SOURCE_SHA='574530bae8a501f51ca72f4ff9e7f0e731502b90bc293d63b78aec4ae750a97e'
SYMBOL='CME_MINI:MNQ1!'  # the only approved contract; typed into TradingView's symbol search
TRANSIENT_TRANSLATION='Script could not be translated from: null'  # TradingView-side; seen with an exact source readback (57c41d93)
STATE=Path.home()/'Library/Application Support/ThesisForgeOperatorV9/session.json'

class NativeBlocked(RuntimeError): pass
FREEZE=w.ROOT/'STOP_TRADINGVIEW_AUTOMATION'   # owner freeze 2026-11-22: while this file exists no native run starts

def editor_panel(edit):
    # v51: the Pine editor panel is the editor text area's ancestor 11 levels up. Identical to the old path[:10] before the
    # 2026-11-21 TradingView change (run 12c6ccf7) and to path[:11] after it (runs 40ef08e0, daaa6427).
    return edit['path'][:-11]
def in_editor_panel(n,edit):
    p=editor_panel(edit);return n['path'][:len(p)]==p
def script_title_popups(r,edit):
    # The editor's 'More' menu gained a title ('More') in the same change; it is never the script title.
    return [n for n in r['nodes'] if n['role']=='AXPopUpButton' and n.get('title') and n.get('description')!='More' and in_editor_panel(n,edit)]

def clients():
    path=str(w.ROOT/'scripts/mac/tradingview_bridge')
    if path not in sys.path:sys.path.insert(0,path)
    v20=importlib.import_module('operator_v20_client')
    return v20,v20

def code_bindings():
    paths=[Path(__file__),w.ROOT/'scripts/mac/tradingview_bridge/operator_v20_client.py',w.ROOT/'scripts/mac/tradingview_bridge/candidate_v20.py',
           w.ROOT/'scripts/mac/tradingview_bridge/operator_v20.swift',w.ROOT/'recovery/bridge-operator-v20/candidate-manifest.json',
           w.ROOT/'src/research/tradingview_presets.py',w.ROOT/'src/research/pine_lookahead.py',w.ROOT/'src/research/tradingview_capture.py',w.ROOT/'src/research/g1_parity.py',w.ROOT/'src/research/g1_xauusd_crosscheck.py',
           *[p.source for p in presets.PRESETS.values()]]
    aliases=w.ROOT/'config/tradingview_label_aliases.json'
    if aliases.exists():paths.append(aliases)   # approved aliases change behaviour, so they are bound to every run
    return {str(p.relative_to(w.ROOT)):w.sha(p) for p in paths}

def seal_evidence(folder):
    inventory={str(p.relative_to(folder)):w.sha(p) for p in sorted(folder.rglob('*')) if p.is_file() and p.name not in ('evidence-inventory.json','evidence-inventory.sha256')}
    w.write(folder/'evidence-inventory.json',inventory)
    (folder/'evidence-inventory.sha256').write_text(w.sha(folder/'evidence-inventory.json'))

def preflight():
    try:
        client,_=clients()
        probe=client.probe()
        observer.verify_bridge()
        for pid in presets.PRESETS:presets.get(pid)   # every registered source and date window re-verified
        import candidate_v20 as v20
        if not v20.DEST.exists():raise ValueError('Operator v20 (tab operator) is not installed: scripts/mac/tradingview_bridge/candidate_v20.py install --approved-install')
        if v20.inventory(v20.DEST)!=json.loads((v20.HOME/'candidate-manifest.json').read_text()):raise ValueError('Installed Operator v20 integrity mismatch')
        return {'available':bool(probe['accessibility']) and not STATE.exists(), 'host_accessibility':probe['accessibility'],'authorization_identity':'Operator v20 via LaunchServices',
                'pending_restoration':STATE.exists(),'tool_version':TOOL_VERSION,'presets':list(presets.PRESETS),
                'warning':'POTENTIALLY_CONTAMINATED_NATIVE_CALLBACKS','promotion_allowed':False,
                'reason': 'Operator v20 Accessibility authorization required; no automatic permission request' if not probe['accessibility'] else 'Restore prior session first' if STATE.exists() else 'Ready for bounded development only'}
    except (OSError,ValueError,RuntimeError,subprocess.SubprocessError) as exc:
        return {'available':False,'reason':str(exc),'tool_version':TOOL_VERSION,'promotion_allowed':False}

def lookahead_assessment():
    if w.sha(SOURCE)!=SOURCE_SHA:raise ValueError('Registered Pine changed')
    return {'status':'POTENTIALLY_CONTAMINATED','promotion_allowed':False,'source_sha256':SOURCE_SHA,
        'observations':['calc_on_order_fills=true can expose historical final OHLC during fill callbacks.',
                        'Same-timeframe request.security uses lookahead_off; no direct lookahead_on request found.',
                        'Detector aggregates hourly state at completed intervals, including a final 30-minute session stub.',
                        'Order branch excludes detected fill callbacks and uses confirmed bars; new-entry exits use actual fill and previously stored stop.',
                        'Static inspection cannot prove historical callback ordering or distinguish every non-fill intrabar execution.'],
        'conclusion':'Platform warning is consistent with fill recalculation. Genuine leakage is not proven absent. Retain warning and prohibit promotion; do not modify registered strategy to suppress it.',
        'sources':['https://www.tradingview.com/pine-script-docs/faq/strategies/',
                   'https://www.tradingview.com/support/solutions/43000614705-strategy-produces-unrealistically-good-results-by-peeking-into-the-future/']}

def parse_export(text,point_value=2.0):
    rows=list(csv.DictReader(io.StringIO(text.lstrip('\ufeff'))))
    if not rows:raise ValueError('Native export contains no trade evidence')
    trades=[]
    for number in dict.fromkeys(r['Trade number'] for r in rows):
        pair=[r for r in rows if r['Trade number']==number]
        entries=[r for r in pair if r['Type'].startswith('Entry ')]
        exits=[r for r in pair if r['Type'].startswith('Exit ')]
        if len(entries)!=1 or len(exits)!=1:raise ValueError('Incomplete or duplicate native fill pair')
        a,b=entries[0],exits[0];qty=float(a['Size (qty)']);side=1 if a['Type']=='Entry long' else -1
        net=float(b['Net PnL USD']);fee=float(b['Commission USD'])
        if not all(math.isfinite(x) for x in (qty,net,fee,float(a['Price USD']),float(b['Price USD']))) or qty<=0 or fee<0 or a['Type'] not in ('Entry long','Entry short'):raise ValueError('Invalid native economics')
        if b['Type']!=a['Type'].replace('Entry ','Exit ') or float(b['Size (qty)'])!=qty:raise ValueError('Native exit side/quantity mismatch')
        gross=(float(b['Price USD'])-float(a['Price USD']))*point_value*qty*side
        if abs(gross-fee-net)>.005:raise ValueError('Native fill arithmetic mismatch')
        trades.append({'entry':a['Date and time'],'exit':b['Date and time'],'entry_price':float(a['Price USD']),
            'exit_price':float(b['Price USD']),'quantity':qty,'side':'long' if side==1 else 'short',
            'commission':fee,'net_usd':net,'exit_signal':b['Signal'],'entry_signal':a['Signal']})
    return {'trades':trades,'net_profit':round(sum(t['net_usd'] for t in trades),2),'commission_usd':round(sum(t['commission'] for t in trades),2)}

class Session:
    def __init__(self,folder,seconds=240,preset=None):
        self.p=preset or presets.get(PRESET)
        self.folder=folder;self.client,self.lifecycle=clients();self.client.EVIDENCE=folder/'actions';self.client.EVIDENCE.mkdir(parents=True)
        self.deadline=time.monotonic()+seconds;self.steps=[];self.prior=None;self.owned=False
        try:
            r=json.loads((folder/'registration.json').read_text()) if (folder/'registration.json').exists() else {}
        except ValueError:r={}
        # Names from the job's registration; jobs before 2026-11-16 used 'ThesisIQ Research/Native <id>'.
        self.layout_name=r.get('layout_name') or 'ThesisIQ Research '+folder.name[:10]
        self.script_name=r.get('script_name') or 'ThesisIQ Native '+folder.name[:10]
    def record(self,name,outcome,**details):
        self.steps.append({'operation':name,'outcome':outcome,'at':time.time(),**details});w.write(self.folder/'steps.json',self.steps)
    def inspect(self):
        if time.monotonic()>self.deadline:raise NativeBlocked('Native operation time budget exhausted')
        until=min(self.deadline,time.monotonic()+15)  # a new tab's page attaches after its tab entry (tablifecycledfd188664667400b)
        while True:
            try:return self.client.inspect()
            except RuntimeError as exc:
                if not any(m in str(exc) for m in ('Disposable target ambiguous','Disposable tab missing or ambiguous','Disposable tab is not the active tab','Disposable tab content missing or ambiguous','TradingView window count changed')) or time.monotonic()>=until:raise
                time.sleep(.3)
    def wait(self,predicate,seconds=8):
        end=min(self.deadline,time.monotonic()+seconds)
        while time.monotonic()<end:
            state=self.inspect()
            if predicate(state):return state
            time.sleep(.3)
        raise NativeBlocked('Observable postcondition timed out')
    def nodes(self,label,role=None,state=None):
        state=state or self.inspect()
        found=[n for n in state['nodes'] if (role is None or n['role']==role) and label in (n.get('title'),n.get('description'),n.get('value'))]
        if found:return found
        # Owner-approved aliases only (run memory proposes them; approval writes the file). Same role required.
        for alias in self.aliases().get(label,[]):
            found=[n for n in state['nodes'] if (role is None or n['role']==role) and alias in (n.get('title'),n.get('description'),n.get('value'))]
            if found:
                if (label,alias) not in self.alias_used:self.alias_used.add((label,alias));self.record('alias_used','approved',label=label,alias=alias)
                return found
        return []
    def aliases(self):
        if not hasattr(self,'_aliases'):
            from src.research import tradingview_run_memory as memory
            self._aliases=memory.approved_aliases();self.alias_used=set()
        return self._aliases
    def node(self,label,role=None):
        nodes=self.nodes(label,role)
        if not nodes:
            state=self.wait(lambda r:len(self.nodes(label,role,r))==1,12)
            nodes=self.nodes(label,role,state)
        if len(nodes)!=1:raise NativeBlocked(f'Observed selector {label!r} is missing or ambiguous')
        return nodes[0]
    def click(self,label,role=None):
        method='visual_click' if label in {'Inputs','Properties','Ok','Cancel','Select','Execute registered study','Coverage receipt only: no orders','Maximize panel','Restore panel','Update report','Pine Editor'} else 'click'
        for attempt in range(3):
            try:
                self.client.act(self.node(label,role),method);break
            except RuntimeError as exc:
                # The operator checks the selector before any input, so "Selector changed" means nothing was sent:
                # the page re-rendered. Re-observe and aim again; any other failure stops the run.
                # "window count changed" is also checked before any input (operator_v19 shared guard).
                if not any(m in str(exc) for m in ('Selector changed','TradingView window count changed')) or attempt==2:raise
                self.record('control','reobserved_before_input',label=label);time.sleep(.7)
        self.record('control','input_sent_not_success',label=label)
    def settle(self,seconds=12):
        # A new tab's page renders in stages (run e0f8d213: 37 elements, then 84). Wait until two consecutive
        # observations have the same structure before the first click.
        end=min(self.deadline,time.monotonic()+seconds);previous=None
        while time.monotonic()<end:
            r=self.inspect();shape=[(n['role'],tuple(n['path'])) for n in r['nodes']]
            if shape==previous:return r
            previous=shape;time.sleep(.8)
        raise NativeBlocked('New tab page did not settle')
    def text(self,node,text):self.client.act(node,'text',text=text)
    def copy(self):
        self.client.act(self.node('Editor content;Press Alt+F1 for Accessibility Options.','AXTextArea'),'copy')
        paths=list((self.folder/'actions').glob('*.readback.txt'))
        return max(paths,key=lambda p:p.stat().st_mtime).read_text()
    def begin(self):
        # LaunchServices foregrounds TradingView before the immutable operator's short focus check.
        opened=observer.invoke('open');w.write(self.folder/'open-request.json',opened)
        if opened.get('error'):raise NativeBlocked(opened['error'])
        time.sleep(.6)
        # v32 (run b6ad2066): Operator v19 snapshots the window frame at begin and refuses every later step if it changes;
        # the frame changed ~8 s in (foregrounding can switch Space or restore the window). Begin only after the window's
        # on-screen bounds are identical for 4 reads 1 s apart (read-only CoreGraphics window list; no input). If the window
        # keeps moving for 30 s, stop here, before any tab exists, so no lock is left. Unavailable bounds fall through to
        # the Operator's own guard.
        from src.research import tradingview_window_geometry as geometry
        geo=geometry.wait_stable()
        self.record('window_stable','verified' if geo['stable'] else 'unavailable' if geo['stable'] is None else 'blocked',**geo)
        if geo['stable'] is False:raise NativeBlocked('TradingView window kept moving or resizing for 30 s before the run; nothing was opened')
        result,evidence=self.lifecycle.invoke('research_control',{'operation':'begin'})
        self.owned=STATE.exists()
        if self.owned:shutil.copy2(STATE,self.folder/'original-session.json')
        if not result.get('verified'):
            self.record('disposable_window','blocked',receipt=evidence,detail=result)
            raise NativeBlocked('Disposable creation not verified: '+str(result.get('error',result)))
        self.record('disposable_window','verified',receipt=evidence)
    def save_own_layout(self):
        # TradingView will not close a tab whose layout has unsaved changes (runs f42bb605, 3a24ba60, 500e7edc: the
        # header showed "Save all charts..." from the symbol switch on). Save only this job's own layout, verified by
        # the active window title, then require "All changes saved".
        name=self.layout_name
        r=self.inspect()
        if name not in r['window']:raise NativeBlocked(f'Active layout is not this job\'s own ({r["window"]!r}); nothing saved')
        if self.nodes('All changes saved','AXButton',r):self.record('save_own_layout','verified',layout=name,already_saved=True);return
        self.click('Save all charts for all symbols and intervals on your layout','AXButton')
        self.wait(lambda r:bool(self.nodes('All changes saved','AXButton',r)),15)
        self.record('save_own_layout','verified',layout=name,already_saved=False)
    def snapshot_windows(self,tag):
        # Read-only evidence of an unexpected window (roles, titles, descriptions; no text values), for diagnosis.
        try:
            r=observer.invoke('observe')
            w.write(self.folder/f'window-snapshot-{tag}.json',{'windows':[n.get('AXTitle') for n in r.get('nodes',[]) if n.get('AXRole')=='AXWindow'],'nodes':r.get('nodes',[])[:600]})
        except Exception as exc:self.record('window_snapshot','failed',detail=str(exc))
    def restore(self):
        # Never adopt an unrelated or modified checkpoint.
        if not self.owned:return True
        original=json.loads((self.folder/'original-session.json').read_text())
        if STATE.exists() and json.loads(STATE.read_text())!=original:raise NativeBlocked('Restoration ownership mismatch')
        # v16 closes only the disposable tab and verifies the tab list itself; the observer independently confirms
        # the window count is unchanged. The operator archives the checkpoint only after its own verification.
        result,evidence=self.lifecycle.invoke('research_control',{'operation':'restore'})
        observed=observer.invoke('observe')
        titles=[n.get('AXTitle') for n in observed.get('nodes',[]) if n.get('AXRole')=='AXWindow']
        if result.get('verified') and len(titles)==len(original['original_titles']) and not STATE.exists():
            self.record('restore_workspace','verified',titles=titles,receipt=evidence,detail=result);return True
        self.record('restore_workspace','blocked',titles=titles,receipt=evidence,detail=result)
        return self.restore_by_discard(original)
    def restore_by_discard(self,original):
        # TradingView holds a run tab's close while that run's layout has unsaved changes (f42bb605, 3a24ba60,
        # 500e7edc, 57c41d93), and clicking its save button had no effect (57c41d93). Close only this run's tab with
        # Operator v19's tidy, which answers Don't save for this run's layout only (proven live, 57c41d93 recovery),
        # then verify the owner's workspace independently before archiving the checkpoint.
        if not STATE.exists() or json.loads(STATE.read_text())!=original:return False
        own=self.layout_name
        keep=original.get('original_tab_key')
        tabs=self.lifecycle.list_tabs()['tabs']
        run=[t for t in tabs if own in t['label']]
        if not keep or len(run)!=1 or sum(t['key']==keep for t in tabs)!=1 or len(tabs)!=2:
            self.record('restore_by_discard','blocked',tabs=[t['label'] for t in tabs]);return False
        out=self.lifecycle.tidy_tabs(keep,[run[0]['key']],[own])
        from src.research.tradingview_recovery_saved import tab_count
        observed=observer.invoke('observe')
        titles=[n.get('AXTitle') for n in observed.get('nodes',[]) if n.get('AXRole')=='AXWindow']
        ok=bool(out.get('verified')) and sorted(titles)==sorted(original['original_titles']) and tab_count(observed)==1
        if ok:
            STATE.rename(STATE.with_name('restored-workflow-'+self.folder.name+'-discard.json'))
            self.record('restore_workspace','verified',method='close_run_tab_dont_save',titles=titles,detail=out);return True
        self.record('restore_by_discard','blocked',titles=titles,detail=out);return False
    SHARED_MARKER=HOME/'shared-layout.json'
    def open_layout(self):
        # v26 (owner 2026-11-18): every run reuses one layout (presets.SHARED_LAYOUT) instead of creating one per run.
        # The new-tab page lists existing layouts; open the shared one when exactly one entry carries its name. Create it
        # only when it has never been created (local marker); a missing entry after creation fails closed, so the bot
        # never makes a second layout with the same name. Restore still closes the tab with Don't save, so the shared
        # layout never keeps a run's changes.
        r=self.settle();name=self.layout_name
        if name==presets.SHARED_LAYOUT:
            listed=[n for n in r['nodes'] if n['role']=='AXStaticText' and name in (n.get('title'),n.get('value'),n.get('description'))]
            if len(listed)==1:
                self.client.act(listed[0],'click');self.record('control','input_sent_not_success',label=name)
                self.wait(lambda r:name in r['window'] and any(n.get('description')=='Chart interval' for n in r['nodes']),20)
                if not self.SHARED_MARKER.exists():w.write(self.SHARED_MARKER,{'layout':name,'adopted_by_run':self.folder.name,'at':time.time()})
                self.record('open_research_layout','verified',layout=name,reused=True);return
            if len(listed)>1:raise NativeBlocked(f'Shared layout listed {len(listed)} times on the new-tab page')
            if self.SHARED_MARKER.exists():
                self.snapshot_windows('shared-layout-missing')
                raise NativeBlocked(f'Shared layout {name!r} was created before but is not listed on the new-tab page; nothing created')
        self.click('Create new layout','AXStaticText')
        r=self.wait(lambda r:bool(self.nodes('Create','AXButton',r)))
        fields=[n for n in r['nodes'] if n['role']=='AXTextField'];name=self.layout_name
        self.text(fields[-1],name)
        self.wait(lambda r:any(n.get('value')==name for n in r['nodes']))
        self.click('Create','AXButton')
        self.wait(lambda r:name in r['window'] and any(n.get('description')=='Chart interval' for n in r['nodes']),20)
        if name==presets.SHARED_LAYOUT:w.write(self.SHARED_MARKER,{'layout':name,'created_by_run':self.folder.name,'at':time.time()})
        self.record('open_research_layout','verified',layout=name,reused=False)
    def symbol_active(self,r):
        return any('Chart for '+cid in n.get('description','') for cid in self.p.chart_ids for n in r['nodes'])
    INVALID_SYMBOL="This symbol doesn't exist"
    SEARCH_ROUTES=('click','press','visual_click')
    SEARCH_WAIT=8
    def open_symbol_search(self,r,fields):
        # v31 (runs 11e9f29b, 97a944a9: the census blocked twice at the same point). On the shared layout the centre of the
        # header symbol button, and of the legend's "Change symbol" button, hits each button's own text label, which is not an
        # accessibility child of the button, so the exact pointer hit test refuses. Waiting does not help (v29) and the
        # legend fallback is covered the same way (v30). Ladder, per button (header ticker button, then "Change symbol"):
        #   1. click: exact hit-tested pointer click (unchanged default);
        #   2. press: Accessibility AXPress on the same verified selector (no pointer, no hit test; same selector, label,
        #      disposable-tab and focus guards in Operator v19);
        #   3. visual_click: pointer click accepted when the hit lies inside the disposable tab (Operator v19's coarse check).
        # A route counts only when exactly one NEW search field appears (TradingView has ignored AXPress on web buttons
        # before: signature ax_press_ignored_on_web_button), so nothing is assumed; each attempt is recorded.
        def candidates(r):
            ticker=self._symbol_ticker(r)
            out=[(ticker,n) for n in r['nodes'] if n['role']=='AXButton' and n.get('title')==ticker]
            if len(out)!=1:out=[]
            legend=[n for n in r['nodes'] if n['role']=='AXButton' and n.get('description')=='Change symbol']
            if len(legend)==1:out.append(('Change symbol',legend[0]))
            return out
        if not candidates(r):raise NativeBlocked('Symbol search button missing or ambiguous (0)')
        for idx in range(2):
            for route in self.SEARCH_ROUTES:
                r=self.inspect();cands=candidates(r)
                if idx>=len(cands):break
                label,node=cands[idx]
                before={tuple(n['path']) for n in fields(r)}
                new=lambda r:[n for n in fields(r) if tuple(n['path']) not in before]
                refused=None
                for look in range(4 if route=='click' else 1):        # v29 kept: an exact click gets 4 looks, 3 s apart
                    try:
                        self.client.act(node,route);refused=None;break
                    except RuntimeError as exc:
                        refused=str(exc)
                        if not any(m in refused for m in ('Hit test mismatch','AXPress failed','Selector changed')):raise
                        self.record('symbol_button','covered_retry' if route=='click' else 'route_refused',look=look+1,button=label,route=route,detail=refused[:200])
                        time.sleep(3 if route=='click' else 1)
                        r=self.inspect();cands=candidates(r)
                        if idx>=len(cands):break
                        label,node=cands[idx]
                        before={tuple(n['path']) for n in fields(r)}
                if refused is not None:continue
                self.record('control','input_sent_not_success',label=label,route=route)
                try:
                    r=self.wait(lambda r:len(new(r))>=1,self.SEARCH_WAIT)
                except NativeBlocked:
                    self.record('symbol_button','no_search_field',button=label,route=route)
                    esc=self.nodes('Chart interval','AXPopUpButton')                     # close anything a route opened
                    if len(esc)==1:
                        try:self.client.act(esc[0],'key',key='escape')
                        except RuntimeError:pass
                    time.sleep(1);continue
                if len(new(r))!=1:raise NativeBlocked(f'Symbol search field ambiguous ({len(new(r))})')   # something opened: fail closed, no next route
                self.record('symbol_button','opened',button=label,route=route)
                return r,before,new(r)[0]
        raise NativeBlocked('Symbol search did not open by click, press or visual click on the header or legend button')
    def switch_symbol(self,r):
        # A new layout opens on the owner's last-used symbol (run b9ffb968: BATS:NVDA). Switch this disposable layout
        # to the approved contract only, through TradingView's own symbol search, and fail closed at each stage:
        # one identifiable chart, one header symbol button, exactly one new search field, the exact text read back.
        # Run 2e38b620: TradingView answered "This symbol doesn't exist" for COMEX:MGC1! although the identical search
        # resolved in run 116928781a. That reply alone (re-checked after 3 s) allows one repeat of the same switch.
        charts=[n['description'][len('Chart for '):] for n in r['nodes'] if n.get('description','').startswith('Chart for ')]
        if len(charts)!=1:raise NativeBlocked(f'Active chart not identifiable ({len(charts)})')
        origin=charts[0]
        fields=lambda r:[n for n in r['nodes'] if n['role'] in ('AXTextField','AXComboBox')]
        for attempt in (1,2):
            # v29/v30 (waits, legend fallback) are superseded by the v31 verified ladder in open_symbol_search.
            r,before,field=self.open_symbol_search(r,fields)
            self.text(field,self.p.symbol)
            r=self.wait(lambda r:any(n['path']==field['path'] and n.get('value')==self.p.symbol for n in fields(r)),8)
            typed=[n for n in fields(r) if n['path']==field['path'] and n.get('value')==self.p.symbol][0]
            # Runs 2e38b620 and 6db47411: Enter on "COMEX:MGC1!" produced "This symbol doesn't exist" while the list
            # showed "Micro Gold Futures". Click that exact result row when exactly one is listed; else press Enter.
            rows=[]
            if self.p.search_result:
                try:r=self.wait(lambda r:len(self.nodes(self.p.search_result,None,r))>=1,6)
                except NativeBlocked:pass
                rows=self.nodes(self.p.search_result,None,r)
            if len(rows)==1:
                self.client.act(rows[0],'click');self.record('control','input_sent_not_success',label=self.p.search_result)
            else:
                self.client.act(typed,'key',key='enter');self.record('control','input_sent_not_success',label='enter (symbol search)')
            invalid=lambda r:any(self.INVALID_SYMBOL in (n.get('value') or n.get('description') or n.get('title') or '') for n in r['nodes'])
            r=self.wait(lambda r:self.symbol_active(r) or invalid(r),20)
            if self.symbol_active(r):break
            time.sleep(3);r=self.inspect()
            if self.symbol_active(r):break
            if attempt==2:raise NativeBlocked(f'TradingView reports {self.p.symbol} does not exist, twice')
            self.record('switch_symbol','retry',reason='symbol reported invalid by TradingView')
        self.record('switch_symbol','verified',symbol=self.p.symbol,from_symbol=origin)
    def _symbol_ticker(self,r):
        # The header symbol button is titled with the active ticker: from the chart description when a chart is
        # shown, else (an invalid-symbol page) from the window title "TICKER / layout".
        charts=[n['description'][len('Chart for '):] for n in r['nodes'] if n.get('description','').startswith('Chart for ')]
        if len(charts)==1:return charts[0].split(',')[0].split(':')[-1]
        return r.get('window','').split(' / ')[0].strip()
    DAILY_RANGE='Year to day in 1 day intervals'
    def set_interval(self):
        # Run 8d56d37c: a verified click on the "5 minutes" menu row left the chart on 15 minutes. Prefer the header's
        # one-click interval button; use the menu once as the fallback; the chart's own description must confirm it.
        target=f'{self.p.symbol_short}, {self.p.interval_label}'
        on=lambda r:any(target in n.get('description','') for n in r['nodes'])
        r=self.inspect()
        if on(r):self.record('set_interval','verified',route='already',interval=self.p.interval_label);return
        routes=['button','menu'] if len(self.nodes(self.p.interval_label,'AXRadioButton',r))==1 else ['menu']
        # Runs 30ab3db0 and 3f9369ca: the "1 day" menu row lies below the visible menu (hit test fails). For a daily
        # chart use the always-visible bottom-bar range button "Year to day in 1 day intervals" before the menu; it sets
        # the 1-day interval (the visible range it also sets is irrelevant: the Strategy Tester date range is set later).
        if self.p.interval_label=='1 day' and 'button' not in routes and len(self.nodes(self.DAILY_RANGE,'AXButton',r))==1:
            routes=['range_button','menu']
        for i,route in enumerate(routes):
            if route=='button':self.click(self.p.interval_label,'AXRadioButton')
            elif route=='range_button':
                try:self.range_button_click()
                except NativeBlocked:
                    self.record('set_interval','not_applied',route=route)
                    if i==len(routes)-1:raise
                    continue
            else:self.click('Chart interval','AXPopUpButton');self.menu_row(self.p.interval_label)
            try:
                self.wait(on,8);self.record('set_interval','verified',route=route,interval=self.p.interval_label);return
            except NativeBlocked:
                self.record('set_interval','not_applied',route=route)
                if i==len(routes)-1:raise NativeBlocked(f'Chart interval {self.p.interval_label} not applied (routes tried: {routes})')
                if self.nodes('Chart interval','AXPopUpButton') and any(n['role']=='AXRow' for n in self.inspect()['nodes']):
                    self.client.act(self.node('Chart interval','AXPopUpButton'),'key',key='escape')   # close an open menu first
    SESSION_CLEARERS=(None,'Collapse strategy report','Collapse panel')
    def range_button_click(self):
        # v35 (run 4a9b0054): one exact click only. Do NOT clear the Strategy Tester panel first: collapsing the report hides
        # the bottom range bar, and Operator v19's hit test checks only the role, so the same point then matched a
        # news-headline button and opened an article. A covered button means: use the interval menu instead.
        try:
            self.click(self.DAILY_RANGE,'AXButton')
        except RuntimeError as exc:
            if 'Hit test mismatch' not in str(exc):raise
            self.record('interval_range_button','covered',detail=str(exc)[:200])
            raise NativeBlocked('Daily range button covered; using the interval menu')
    def menu_row(self,label):
        # v35: the '1 day' row can lie below the visible part of the interval menu (runs 30ab3db0, 3f9369ca), so the exact
        # click's hit test fails. Then press the same row with AXPress, which sends no pointer event and cannot hit anything else.
        try:
            self.click(label,'AXRow')
        except RuntimeError as exc:
            if 'Hit test mismatch' not in str(exc):raise
            self.record('interval_menu_row','covered',label=label,detail=str(exc)[:200])
            self.client.act(self.node(label,'AXRow'),'press')
            self.record('interval_menu_row','pressed',label=label)
    def session_popup(self,label):
        # v33 (runs 7a607a73, 6c3773ec: first ETH preset on the shared layout). The layout keeps the Strategy Tester panel
        # open from earlier runs; in an 807 px window it overlaps the bar holding the session toggle, so the exact click
        # hits an AXGroup. Clear the way with TradingView's own panel buttons, then repeat the same exact click. Adding the
        # strategy later reopens the report (load_pine waits for it), so collapsing it here changes nothing downstream.
        for clear in self.SESSION_CLEARERS:
            if clear:
                if not self.nodes(clear,'AXButton'):continue
                self.click(clear,'AXButton');time.sleep(1.2);self.record('session_toggle','cleared',by=clear)
            try:
                self.click(label,'AXPopUpButton')
                if clear:self.record('session_toggle','opened_after_clearing',by=clear)
                return
            except RuntimeError as exc:
                if 'Hit test mismatch' not in str(exc):raise
                self.record('session_toggle','covered',label=label,after=clear or 'none',detail=str(exc)[:200])
        raise NativeBlocked('Session toggle covered even after collapsing the strategy report and the bottom panel')
    def chart(self):
        # Only MNQ is approved; reject another symbol before compiling anything.
        r=self.inspect()
        if not self.symbol_active(r):
            self.switch_symbol(r)
            if not self.symbol_active(self.inspect()):raise NativeBlocked(f'Approved symbol {self.p.symbol} is not active after the symbol switch')
        self.set_interval()
        if self.p.session!='ANY':     # spot FX (e.g. OANDA:XAUUSD) has no RTH/ETH toggle
            want,other=('Regular trading hours','Electronic trading hours') if self.p.session=='RTH' else ('Electronic trading hours','Regular trading hours')
            if self.nodes(other,'AXPopUpButton'):
                self.session_popup(other);self.click(want,'AXStaticText')
            self.wait(lambda r:bool(self.nodes(want,'AXPopUpButton',r)))
        self.record('verify_chart','verified',symbol=self.p.symbol_short,timeframe=self.p.interval_minutes,session=self.p.session)
    def name_fields(self,r=None):
        # v37 (run e981ca8f): TradingView's save dialog proposes the script title, or 'title N' when a script of that name
        # already exists in the account (it proposed 'ARCA VOLMAN ui probe v1 1'). Either is the dialog's own name field;
        # the run then types its own unique script name into it, as before.
        r=r or self.inspect()
        return [n for n in r['nodes'] if n['role']=='AXTextField' and (n.get('value')==self.p.title or re.fullmatch(re.escape(self.p.title)+r' \d+',n.get('value') or ''))]
    def load_pine(self):
        self.click('Pine Editor','AXCheckBox')
        self.wait(lambda r:bool(self.nodes('Editor content;Press Alt+F1 for Accessibility Options.','AXTextArea',r)),20)
        # On opening, the editor can show "Untitled script" and then switch to the last-used script (runs 66a74543,
        # b584075e). Read the owner's state only once the script title has been identical for three looks, 1.5 s apart.
        r,popups,seen=None,[],[]
        end=time.monotonic()+20
        while time.monotonic()<end:
            time.sleep(1.5);r=self.inspect();edit=self.node('Editor content;Press Alt+F1 for Accessibility Options.','AXTextArea')
            popups=script_title_popups(r,edit)
            seen.append(tuple(n['title'] for n in popups))
            if len(seen)>=3 and seen[-1]==seen[-2]==seen[-3]:break
        else:raise NativeBlocked('Pine editor script title never settled')
        self.record('editor_settled','verified',title=seen[-1])
        if len(popups)!=1 or re.search(r'(^|[^A-Za-z0-9])C1([^A-Za-z0-9]|$)',popups[0]['title']):raise NativeBlocked('Existing Pine ownership cannot be safely restored')
        self.prior={'title':popups[0]['title'],'source':self.copy()};w.write(self.folder/'prior-editor.json',self.prior)
        self.client.act(popups[0]);self.click('Create new','AXMenuItem');self.click(self.p.script_type,'AXMenuItem')
        if self.nodes("Don't save",'AXButton'):self.click("Don't save",'AXButton')
        self.wait(lambda r:bool(self.nodes('Untitled script','AXPopUpButton',r)))
        self.text(self.node('Editor content;Press Alt+F1 for Accessibility Options.','AXTextArea'),self.p.source.read_text())
        copied=self.copy()
        if hashlib.sha256(copied.encode()).hexdigest()!=self.p.source_sha256:raise NativeBlocked('Exact Pine readback failed')
        (self.folder/'pine-readback.pine').write_text(copied)
        self.record('pine_source','verified',sha256=self.p.source_sha256)
        transient=lambda r:any(TRANSIENT_TRANSLATION in (n.get('value') or '') for n in r['nodes'])
        for attempt in (1,2):
            # v48 (run 0a2590d9): an overlay briefly covered 'Add to chart' (hit-test mismatch, nothing sent). Look again,
            # up to 3 times 1.5 s apart, before giving up.
            for look in range(4):
                try:self.click('Add to chart','AXButton');break
                except RuntimeError as exc:
                    if 'Hit test mismatch' not in str(exc) or look==3:raise
                    self.record('add_to_chart','covered_retry',look=look+1);time.sleep(1.5)
            # TradingView can prompt to save immediately, or compile an unsaved instance first.
            self.wait(lambda r:bool(self.name_fields(r)) or bool(self.nodes('Save script','AXButton',r)) or bool(self.nodes('Save','AXButton',r)) or transient(r),30)
            time.sleep(1.5);r=self.inspect()
            if not transient(r):break
            # Only this exact TradingView-side error is retried, once, by repeating the same registered step.
            if attempt==2:raise NativeBlocked('Pine translation failed twice on TradingView ("could not be translated from: null")')
            if self.nodes('New script name',None,r) and self.nodes('Cancel','AXButton',r):self.click('Cancel','AXButton')
            self.record('compile_retry','transient_tradingview_error',error=TRANSIENT_TRANSLATION);time.sleep(3)
        if not self.name_fields():
            self.click('Save script' if self.nodes('Save script','AXButton') else 'Save','AXButton')
        try:self.wait(lambda r:bool(self.name_fields(r)))
        except NativeBlocked:
            # v27 (run 96fc066a): the Save click was issued (its tooltip showed) but no name dialog opened. Only when the
            # editor still shows an unsaved script and no dialog or text field is open, click Save once more.
            r=self.inspect()
            if self.name_fields(r) or not self.nodes('Untitled script','AXPopUpButton',r) or any(n['role']=='AXTextField' for n in r['nodes']):raise
            self.record('save_retry','dialog_absent_after_issued_click')
            self.click('Save','AXButton')
            self.wait(lambda r:bool(self.name_fields(r)),12)
        fields=self.name_fields()
        if len(fields)!=1:raise NativeBlocked('Script name field missing or ambiguous')
        field=fields[0]
        name=self.script_name
        self.text(field,name);self.click('Save','AXButton')
        self.wait(lambda r:bool(self.nodes(name,'AXPopUpButton',r)),20)
        if self.p.script_type=='Indicator':self.show_legend();self.wait(lambda r:bool(self.nodes(self.p.title,'AXStaticText',r)),30)   # v36: no strategy report
        else:self.wait(lambda r:bool(self.nodes(self.p.title,'AXStaticText',r)) and (bool(self.nodes('Close strategy report','AXButton',r)) or bool(self.nodes('Collapse strategy report','AXButton',r))),30)
        self.record('pine_compile','verified')
        self.close_editor()
    def close_editor(self):
        r=self.inspect();editor=self.node('Editor content;Press Alt+F1 for Accessibility Options.','AXTextArea')
        close=[n for n in r['nodes'] if n['role']=='AXButton' and n.get('description')=='Close' and in_editor_panel(n,editor)]
        if len(close)!=1:raise NativeBlocked('Pine close selector ambiguous')
        self.client.act(close[0])
        self.wait(lambda r:not self.nodes('Editor content;Press Alt+F1 for Accessibility Options.','AXTextArea',r))
    def properties(self):
        if self.nodes('Maximize panel','AXButton'):self.click('Maximize panel','AXButton')
        settings=[n for n in self.inspect()['nodes'] if n.get('description')=='Settings'];self.client.act(settings[-1])
        self.click('Properties','AXRadioButton')
        r=self.inspect();values=[n.get('value') for n in r['nodes']]
        for v in self.p.property_values:
            if v not in values:raise NativeBlocked('Native property mismatch: '+v)
        for v in self.p.forbidden_property_values:
            if any(v in (x or '') for x in values):raise NativeBlocked('Native property forbidden: '+v)
        w.write(self.folder/'native-properties.json',r);self.record('verify_properties','verified')
        self.click('Cancel','AXButton')
    def date_range(self):
        r=self.inspect();dates=[n for n in r['nodes'] if n['role']=='AXButton' and ' — ' in n.get('description','')]
        if len(dates)!=1:raise NativeBlocked('Testing date selector ambiguous')
        self.client.act(dates[0]);self.click('Custom date range','AXStaticText')
        fields=[n for n in self.inspect()['nodes'] if n['role']=='AXTextField']
        if len(fields)!=2:raise NativeBlocked('Date inputs ambiguous')
        self.text(fields[0],self.p.date_from)
        fields=[n for n in self.inspect()['nodes'] if n['role']=='AXTextField'];self.text(fields[1],self.p.date_to)
        self.wait(lambda r:{n.get('value') for n in r['nodes'] if n['role']=='AXTextField'}=={self.p.date_from,self.p.date_to})
        self.click('Select','AXButton')
        self.wait(lambda r:bool(self.nodes(self.p.date_button,'AXButton',r)))
        self.record('date_range','verified')
    def inputs(self,audit,execute):
        settings=[n for n in self.inspect()['nodes'] if n.get('description')=='Settings'];self.client.act(settings[-1]);self.click('Inputs','AXRadioButton')
        r=self.inspect()
        if any(not self.nodes(v,'AXComboBox',r) for v in self.p.input_combos):raise NativeBlocked('Registered input mismatch')
        # Fresh Pine instance defaults false; transitions are fixed, never model-generated.
        if audit:self.click('Coverage receipt only: no orders','AXCheckBox')
        if execute:self.click('Execute registered study','AXCheckBox')
        w.write(self.folder/('execution-inputs.json' if execute else 'audit-inputs.json'),self.inspect())
        self.click('Ok','AXButton')
        self.wait(lambda r:bool(self.nodes('Update report','AXButton',r)),15);self.click('Update report','AXButton')
    def audit(self):
        self.inputs(audit=True,execute=False)
        r=self.wait(lambda r:any('COVERAGE_RECEIPT' in n.get('value','') for n in r['nodes']),40)
        text=next(n['value'] for n in r['nodes'] if 'COVERAGE_RECEIPT' in n.get('value',''))
        if not re.search(self.p.coverage_pattern,text):raise NativeBlocked(text)
        w.write(self.folder/'coverage.json',r);self.record('coverage','verified',receipt=text)
    def backtest(self):
        if self.p.toggles:self.inputs(audit=True,execute=True) # turns audit back off, execution on
        elif self.nodes('Update report','AXButton'):self.click('Update report','AXButton')
        r=self.wait(lambda r:(any(n.get('value')=='Total PnL' for n in r['nodes']) or bool(self.nodes('Download .csv','AXButton',r))) and not any('The report is outdated'==n.get('value') for n in r['nodes']),self.p.report_timeout)
        w.write(self.folder/'native-report.json',r);self.record('native_backtest','verified')
        if not self.nodes('Download .csv','AXButton',r):
            radios=[n for n in r['nodes'] if n['role']=='AXRadioButton' and not n.get('title') and not n.get('description') and n.get('numeric_value')==0]
            if len(radios)!=1:raise NativeBlocked('Trade tab selector ambiguous')
            self.client.act(radios[0]);r=self.wait(lambda r:bool(self.nodes('Download .csv','AXButton',r)))
        w.write(self.folder/'trade-table.json',r)
        # A Deep Backtesting report can still be computing when the chart-range report offers its CSV (run 1a0861ad
        # exported only the chart's ~20,000 bars). With export_first_by set, an export whose first trade is later than
        # that date is not accepted: wait and download again until the report covers the range or time runs out.
        give_up=time.monotonic()+self.p.report_timeout
        while True:
            raw=self._download()
            if not self.p.export_first_by:break
            first=min((r['Date and time'] for r in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))) if r.get('Date and time')),default='9999')
            self.record('export_coverage','checked',first_trade=first,required_by=self.p.export_first_by)
            if first[:10]<=self.p.export_first_by:break
            if time.monotonic()>give_up:raise NativeBlocked(f'Deep Backtesting never covered the range: first trade {first}, required by {self.p.export_first_by}')
            time.sleep(15)
        (self.folder/'native-trades.csv').write_bytes(raw)
        self.record('native_export','verified',sha256=hashlib.sha256(raw).hexdigest())
        return parse_export(raw.decode('utf-8-sig'),self.p.point_value) if self.p.toggles else {'marker_rows':raw.count(b'\n')}
    def _download(self):
        before=set((Path.home()/'Downloads').glob('*.csv'));self.click('Download .csv','AXButton')
        end=time.monotonic()+10
        while time.monotonic()<end:
            new=[p for p in (Path.home()/'Downloads').glob(self.p.export_prefix+'*') if p not in before and p.suffix=='.csv']
            if len(new)==1:
                raw=new[0].read_bytes();return raw
            time.sleep(.3)
        raise NativeBlocked('Supported CSV export not observed')
    def parity(self):
        # Engineering verification for presets that define it: native signals vs ARCA's saved evidence.
        if not self.p.parity or not (self.folder/'native-trades.csv').exists():return None
        mod=importlib.import_module(self.p.parity)
        rows=list(csv.DictReader(io.StringIO((self.folder/'native-trades.csv').read_bytes().decode('utf-8-sig'))))
        report=mod.compare(mod.signals_from_export(rows))
        w.write(self.folder/'parity.json',report)
        self.record('parity','verified' if report['verdict'] in ('PARITY_PASS','CROSSCHECK_CONSISTENT') else 'differences',verdict=report['verdict'],exact=report['exact'],
                    reference=report['reference_signals'],missing=len(report['missing']),extra=len(report['extra']),causal_problems=len(report['causal_problems']))
        out={k:report[k] for k in ('verdict','reference_signals','matched_sessions','exact','missing','extra','causal_problems')}
        for k in ('agreement','tradingview_signals','price_diff_ticks_median'):
            if k in report:out[k]=report[k]
        if self.p.kind=='research_trial':self.record_trial_outcome(out)
        return out
    def record_trial_outcome(self,out):
        # A registered trial's native result goes to the canonical registry, linked to its preregistered spec.
        from src.research import experiment_registry as registry
        spec=self.p.source.with_name(self.p.source.name.replace('arca_g1_xauusd_crosscheck_v1.pine','tv_xauusd_g1_crosscheck_v1.spec.json'))
        if not spec.exists():self.record('trial_outcome','blocked',detail='spec file missing');return
        try:
            registry.record_spec_experiment_outcome(strategy_id=self.p.id,spec_sha256=w.sha(spec),outcome={'job':self.folder.name,**out},
                status=out['verdict'],source='src/research/tradingview_workflow.py',recorded_at=time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()))
            self.record('trial_outcome','recorded',verdict=out['verdict'])
        except Exception as exc:self.record('trial_outcome','blocked',detail=str(exc))
    # ---- v36: table presets (indicator results drawn as chart tables) ----
    LEGEND_TOGGLES=('Show indicators legend','Show indicator legend')
    PROBE_TITLE='ARCA VOLMAN ui probe v1'
    STUDY_TITLE='ARCA VOLMAN study v1'
    def clear_table_leftovers(self):
        # v39 (run b100878d): the shared run layout autosaves, so earlier probe instances stayed on the chart (four legend rows
        # 'ARCA VOLMAN ui probe v1'); their white tables sit at the same top-right spot as the new one. Before adding the script,
        # remove every earlier PROBE instance through its own legend menu ('More options for <title>' > 'Remove'). An earlier
        # STUDY instance means the registered study was already shown on this layout: stop, never remove or reuse it.
        for label in self.LEGEND_TOGGLES:
            if len(self.nodes(label,'AXButton'))==1:self.click(label,'AXButton');time.sleep(1.5);self.record('legend','expanded',by=label);break
        if self.nodes(self.STUDY_TITLE,'AXStaticText'):raise NativeBlocked('An earlier study instance is on the run layout; the registered study is never reused or rerun')
        more=f'More options for {self.PROBE_TITLE}'
        common=lambda x,y:next((i for i,(p,q) in enumerate(zip(x,y)) if p!=q),min(len(x),len(y)))
        for i in range(12):
            r=self.inspect();menus=self.nodes(more,'AXButton',r)
            if not menus:
                if i:self.record('table_leftovers','removed',count=i)
                return
            # v39b (run 7b57292a): the legend's own menu does not expose its items, but every legend row carries its own
            # 'Remove' button. Use the one in the probe row: the Remove button sharing the longest path prefix with it.
            row=menus[0]['path'];count=len(menus)
            rem=[n for n in r['nodes'] if n['role']=='AXButton' and n.get('description')=='Remove']
            scored=sorted(((common(n['path'],row),k) for k,n in enumerate(rem)),reverse=True)
            if not scored or scored[0][0]<len(row)-2 or (len(scored)>1 and scored[0][0]==scored[1][0]):
                raise NativeBlocked('Remove button of the earlier probe instance missing or ambiguous')
            # v41 (run b2537ed6): legend-row buttons are drawn only while the pointer hovers the row, so the first click can
            # land before the button is live. The first click hovers; a second click on the same, re-found button removes.
            target=rem[scored[0][1]]
            for attempt,how in ((1,'press'),(2,'click')):       # v46: AXPress first (hover-only button, run 427d521d); pointer click next
                try:self.client.act(target,how)
                except RuntimeError as exc:
                    if 'Hit test mismatch' not in str(exc) and 'AXPress failed' not in str(exc):raise
                    self.record('table_leftovers','not_sent',how=how,detail=str(exc)[:120])
                try:
                    self.wait(lambda r:len(self.nodes(more,'AXButton',r))==count-1,5);break
                except NativeBlocked:
                    if attempt==2:raise NativeBlocked('Earlier probe instance was not removed')
                    r=self.inspect();menus=self.nodes(more,'AXButton',r)
                    if len(menus)!=count:raise NativeBlocked('Legend changed unexpectedly while removing an earlier probe instance')
                    rem=[n for n in r['nodes'] if n['role']=='AXButton' and n.get('description')=='Remove']
                    same=[n for n in rem if n['path']==target['path']]
                    if len(same)!=1:raise NativeBlocked('Remove button of the earlier probe instance moved')
                    target=same[0];self.record('table_leftovers','press_after_click',path=target['path'])
        raise NativeBlocked('Too many earlier probe instances on the run layout')
    def show_legend(self):
        # v38 (run d79c133c): the shared layout keeps the chart legend collapsed, so no indicator title or Settings button is in
        # the accessibility tree. Expand it with TradingView's own legend button (exact click), then the title can be found.
        for label in self.LEGEND_TOGGLES:
            if self.nodes(self.p.title,'AXStaticText'):return
            if len(self.nodes(label,'AXButton'))==1:
                self.click(label,'AXButton');time.sleep(1.5);self.record('legend','expanded',by=label)
    MODES=('W1','E1','E2')
    def own_settings(self):
        # The legend lists every script on the chart; take the Settings button in our script's own legend row: the one whose
        # accessibility path shares the longest prefix with our title's static text. Ambiguity stops the run.
        r=self.inspect();titles=self.nodes(self.p.title,'AXStaticText',r)
        if len(titles)!=1:raise NativeBlocked('Script legend title missing or ambiguous')
        tp=titles[0]['path']
        cands=[n for n in r['nodes'] if n['role']=='AXButton' and n.get('description')=='Settings']
        common=lambda a,b:next((i for i,(x,y) in enumerate(zip(a,b)) if x!=y),min(len(a),len(b)))
        scored=sorted(((common(n['path'],tp),i) for i,n in enumerate(cands)),reverse=True)
        if not scored or (len(scored)>1 and scored[0][0]==scored[1][0]):raise NativeBlocked('Script Settings button ambiguous')
        return cands[scored[0][1]]
    OPTION_ROLES=('AXMenuItem','AXRow','AXStaticText')
    def open_own_settings(self):
        # v44 (run 7b490490): the legend-row Settings button is drawn for a hovering pointer; Operator v19's click posts
        # button down/up without a preceding move, so TradingView ignored it (no dialog). Fall back to AXPress on the same
        # button (no pointer); if neither opens the dialog, stop.
        target=self.own_settings()
        for how in ('press','click'):                      # v46: AXPress first; a pointer click on a hover-only button can miss
            try:self.client.act(target,how)
            except RuntimeError as exc:
                if 'Hit test mismatch' not in str(exc) and 'AXPress failed' not in str(exc):raise
                self.record('table_settings','not_sent',by=how,detail=str(exc)[:120])
            try:
                self.wait(lambda r:bool(self.nodes('Inputs','AXRadioButton',r)),5)
                self.record('table_settings','opened',by=how);return
            except NativeBlocked:
                self.record('table_settings','not_opened',by=how)
                target=self.own_settings()
        raise NativeBlocked('Script Settings dialog did not open (click and AXPress)')
    def set_table_inputs(self,mode,page,shot):
        self.open_own_settings();self.click('Inputs','AXRadioButton')
        r=self.inspect()
        if mode:
            combos=[n for n in r['nodes'] if n['role'] in ('AXComboBox','AXPopUpButton') and any(n.get(k) in self.MODES for k in ('title','description','value'))]
            if len(combos)!=1:raise NativeBlocked('Estimator mode input missing or ambiguous')
            cb=combos[0];cur=next(cb.get(k) for k in ('title','description','value') if cb.get(k) in self.MODES)
            if cur!=mode:
                before={tuple(n['path']) for n in self.inspect()['nodes']}
                self.client.act(cb)
                # Only an option that appeared with the open dropdown, of a menu-like role, with exactly this label.
                # v47 (run 9cb3799d): each option is an AXMenuItem whose child AXStaticText carries the same label, so take
                # the menu item when exactly one exists, else a single row or text.
                def new(r):
                    c=[n for n in r['nodes'] if tuple(n['path']) not in before and n['role'] in self.OPTION_ROLES and mode in (n.get('title'),n.get('description'),n.get('value'))]
                    items=[n for n in c if n['role']=='AXMenuItem']
                    return items if items else c
                try:
                    opt=new(self.wait(lambda r:len(new(r))==1,8))[0]
                    self.client.act(opt,'click')
                    self.wait(lambda r:any(n['role'] in ('AXComboBox','AXPopUpButton') and mode in (n.get('title'),n.get('description'),n.get('value')) for n in r['nodes']),8)
                except (NativeBlocked,RuntimeError) as exc:
                    # Leave the dialog unchanged: close the dropdown, cancel the dialog, stop the run.
                    try:self.client.act(cb,'key',key='escape')
                    except RuntimeError:pass
                    if self.nodes('Cancel','AXButton'):self.click('Cancel','AXButton')
                    raise NativeBlocked(f'Estimator mode option {mode} not selectable: {str(exc)[:160]}')
            self.record('table_input','set',input='estimator_mode',value=mode,shot=shot)
        if page:
            fields=[n for n in self.inspect()['nodes'] if n['role']=='AXTextField' and n.get('value') in ('1','2','3','4')]
            if len(fields)!=1:
                if self.nodes('Cancel','AXButton'):self.click('Cancel','AXButton')
                raise NativeBlocked('Results page input missing or ambiguous')
            if fields[0].get('value')!=str(page):
                self.text(fields[0],str(page))
                self.wait(lambda r:any(n['role']=='AXTextField' and n.get('value')==str(page) for n in r['nodes']),8)
            self.record('table_input','set',input='results_page',value=page,shot=shot)
        w.write(self.folder/f'table-inputs-{shot}.json',self.inspect())
        self.click('Ok','AXButton')
        self.wait(lambda r:not self.nodes('Inputs','AXRadioButton',r),8)        # the dialog must be gone before a capture
        self.record('table_input','dialog_closed',shot=shot)
    def table_capture(self):
        from src.research import tradingview_capture as cap
        if self.nodes('Collapse panel','AXButton'):self.click('Collapse panel','AXButton');time.sleep(1.5)   # more room for the table
        shots_dir=self.folder/'table-shots';shots_dir.mkdir(exist_ok=True)
        mode_now,page_now,taken='W1',1,[]               # a freshly added script shows its defaults: mode W1, page 1
        time.sleep(self.p.capture_settle)                  # the script computes the whole history after 'Add to chart'
        for name,mode,page in self.p.table_shots:
            if (mode,page)!=(mode_now,page_now):
                self.set_table_inputs(mode if mode!=mode_now else None,page if page!=page_now else None,name)
                time.sleep(self.p.capture_settle)          # ANY input change re-executes the script on every bar
            mode_now,page_now=mode,page
            res=None
            for k in (1,2):                                # second look 8 s later, kept as well (completion evidence)
                out=shots_dir/f'{name}{"" if k==1 else "_b"}.png'
                # v43 (run 805a670e): a fresh layout can still be drawing when the first look is taken; look again every
                # 6 s for up to 60 s before giving up. Each failed look records numbers only (no image is kept).
                give_up=time.monotonic()+60
                while True:
                    r=cap.capture(out)
                    if r['ok']:break
                    diag={x:r.get(x) for x in ('error','background_median','window_size','white_fraction_right','largest_white_block_wh','ink_fraction_right','window_id')}
                    if time.monotonic()>give_up:
                        self.record('table_capture','failed',shot=name,**diag)
                        raise NativeBlocked(f'Table capture failed for {name}: {r.get("error")} ({diag})')
                    self.record('table_capture','retry',shot=name,**diag);time.sleep(6)
                res=res or r;taken.append({'shot':name,'file':out.name,'mode':mode,'page':page,**{x:r[x] for x in ('sha256','width','height','window_id','crop_box')}})
                if k==1:time.sleep(8)
            # 'captured', not 'verified': the content (header 'mode X | page N', no 'Calculating') is checked at review.
            self.record('table_capture','captured',shot=name,mode=mode,page=page,sha256=res['sha256'])
        w.write(self.folder/'table-capture.json',{'preset':self.p.id,'source_sha256':self.p.source_sha256,'shots':taken,'content_verified':False})
        return {'table_shots':len(taken)}
    def restore_editor(self):
        if self.prior is None:return
        if not self.nodes('Editor content;Press Alt+F1 for Accessibility Options.','AXTextArea'):
            self.click('Pine Editor','AXCheckBox');self.wait(lambda r:bool(self.nodes('Editor content;Press Alt+F1 for Accessibility Options.','AXTextArea',r)),15)
        edit=self.node('Editor content;Press Alt+F1 for Accessibility Options.','AXTextArea')
        pops=script_title_popups(self.inspect(),edit)
        if len(pops)!=1:raise NativeBlocked('Restoration editor selector ambiguous')
        if pops[0]['title']!=self.prior['title']:
            self.client.act(pops[0]);self.click(self.prior['title'],'AXMenuItem')
            if self.nodes("Don't save",'AXButton'):self.click("Don't save",'AXButton')
        # Read first. Re-pasting identical text marks the owner's script as changed, and TradingView then holds the
        # disposable tab open on close (run f42bb605). Paste only when the editor really differs.
        if self.copy()!=self.prior['source']:
            self.text(self.node('Editor content;Press Alt+F1 for Accessibility Options.','AXTextArea'),self.prior['source'])
            if self.copy()!=self.prior['source']:raise NativeBlocked('Prior Pine restoration mismatch')
            self.record('restore_editor','verified',repasted=True);return
        self.record('restore_editor','verified',repasted=False)

def run(identity,preset=PRESET,unattended=False):
    if not identity.isalnum() or len(identity)>40:raise ValueError('Unregistered native request')
    presets.get(preset)   # refuses unregistered presets, changed sources and forbidden date windows
    if FREEZE.exists():raise NativeBlocked('TradingView automation is frozen by owner decision 2026-11-22')
    if unattended:        # v28: the gate is re-checked here, so no launcher can skip it (idle was checked by the launcher)
        from src.research import tradingview_unattended as U
        U.check(preset,require_idle=False)
    def interrupted(*_):raise NativeBlocked('Native workflow interrupted; restoring owned workspace')
    prior=signal.signal(signal.SIGTERM,interrupted)
    try:return _run(identity,preset,unattended)
    finally:signal.signal(signal.SIGTERM,prior)

def refuse_repeated_table_trial(preset,home=None):
    # v36: a registered table trial (kind research_trial with table shots) runs once. Any earlier job for the same preset that
    # reached the Pine step (its script was pasted, so it may have been added to a chart and computed) refuses another run.
    p=presets.get(preset);home=home or HOME
    if p.kind!='research_trial' or not p.table_shots:return
    # v49 (owner 2026-11-19 "approve VOLMAN re-display"): a job the OWNER approved for one re-display (its table computed but
    # was never captured or seen, because of a capture defect) is listed in rerun-approvals.json with the approval; only
    # that exact job id for that exact preset stops blocking.
    approved=json.loads((home/'rerun-approvals.json').read_text()) if (home/'rerun-approvals.json').exists() else {}
    for reg in home.glob('*/registration.json'):
        if approved.get(reg.parent.name,{}).get('preset')==preset:continue
        try:same=json.loads(reg.read_text()).get('preset')==preset
        except ValueError:continue
        if same and script_reached_chart(reg.parent):
            raise NativeBlocked(f'Registered trial preset {preset} already ran in job {reg.parent.name}; never repeat')

def script_reached_chart(job):
    # v48 (run 0a2590d9): a registered table trial counts as run once its script may have computed on a chart: the compile
    # step was verified, or an 'Add to chart' click was actually issued (a hit-test mismatch sends nothing). Pasting into
    # the Pine editor alone computes nothing.
    steps=job/'steps.json'
    if steps.exists() and '"pine_compile"' in steps.read_text():return True
    for q in (job/'actions').glob('request-*[0-9].json'):
        try:
            if json.loads(q.read_text()).get('label')!='Add to chart':continue
            resp=q.with_name(q.name.replace('request-','response-'))
            out=resp.read_text() if resp.exists() else ''
        except ValueError:return True
        if 'Hit test mismatch' not in out:return True       # issued, or unknown: count it as run
    return False

def _run(identity,preset,unattended=False):
    HOME.mkdir(parents=True,exist_ok=True)
    folder=HOME/identity
    if folder.exists():raise NativeBlocked('Native attempt already registered; never repeat automatically')
    refuse_repeated_table_trial(preset)
    folder.mkdir();started=time.monotonic();session=None;result=None;error=None
    p=presets.get(preset)
    started_at=time.time();layout_name,script_name=presets.run_names(p,started_at,HOME)
    w.write(folder/'registration.json',{'id':identity,'preset':preset,'layout_name':layout_name,'script_name':script_name,'preset_kind':p.kind,'symbol':p.symbol,'date_from':p.date_from,'date_to':p.date_to,
        'version':TOOL_VERSION,'source_sha256':p.source_sha256,'workflow_sha256':w.sha(__file__),
        'static_lookahead':pine_lookahead.static_check(p.source.read_text()),'not_a_trial':p.kind!='research_trial','unattended':bool(unattended),'started_at':time.time(),'data_binding':w.binding()['sha256'],'max_native_seconds':240+max(0,p.report_timeout-40),
        **({'lookahead_display_note':'barstate.islast is used only to draw the results table (table.* calls)'} if p.table_shots else {})})
    for relative,digest in code_bindings().items():
        target=folder/'tool-source'/relative;target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(w.ROOT/relative,target)
        if w.sha(target)!=digest:raise NativeBlocked('Tool source changed while snapshotting')
    w.write(folder/'tool-bindings.json',code_bindings())
    with (HOME/'.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:raise NativeBlocked('Another native workflow is active')
        available=preflight()
        if not available['available']:
            w.write(folder/'outcome.json',{'state':'blocked','detail':available,'restored':not available.get('pending_restoration',False),'ui_mutated':False,'elapsed_seconds':time.monotonic()-started})
            (folder/'outcome.sha256').write_text(w.sha(folder/'outcome.json'))
            seal_evidence(folder)
            raise NativeBlocked(available['reason'])
        session=Session(folder,240+max(0,p.report_timeout-40),preset=p)
        session.layout_name,session.script_name=layout_name,script_name
        try:
            session.begin();session.open_layout();session.chart()
            if p.table_shots:session.clear_table_leftovers()         # v39: no earlier table instance may share the chart
            session.load_pine()
            if p.table_shots:result=session.table_capture()      # v36: indicator tables, captured as window screenshots
            else:
                session.properties();session.date_range()
                if p.coverage_pattern:session.audit()
                result=session.backtest()
        except Exception as exc:
            error=f'{type(exc).__name__}: {exc}'
            if 'window count changed' in error:session.snapshot_windows('at-failure')
        finally:
            session.deadline=time.monotonic()+45
            editor_ok=True
            try:session.restore_editor()
            except Exception as exc:editor_ok=False;session.record('restore_editor','blocked',detail=str(exc))
            try:restored=session.restore() if editor_ok else False
            except Exception as exc:restored=False;session.record('restore_workspace','blocked',detail=str(exc))
            report=json.loads((folder/'native-report.json').read_text()) if (folder/'native-report.json').exists() else None
            look=pine_lookahead.assess(p.source.read_text(),report)
            parity=session.parity() if result is not None else None
            outcome={'state':'completed' if result is not None and restored else 'blocked','result':result,'error':error,'restored':restored,'elapsed_seconds':time.monotonic()-started,'steps':session.steps,'assessment':look,'parity':parity,'preset':preset,'human_interventions':0,'autonomous':result is not None and restored,'promotion_allowed':False}
            w.write(folder/'outcome.json',outcome);(folder/'outcome.sha256').write_text(w.sha(folder/'outcome.json'))
    seal_evidence(folder)
    if outcome['state']!='completed':raise NativeBlocked(error or 'Restoration incomplete; human recovery required')
    return outcome


def recover(identity):
    """Restore a specifically owned interrupted job; never rerun its research."""
    if not identity.isalnum() or len(identity)>40:raise ValueError('Invalid recovery identity')
    original=HOME/identity
    saved=json.loads((original/'original-session.json').read_text())
    if not STATE.exists() or json.loads(STATE.read_text())!=saved:raise NativeBlocked('Recovery ownership mismatch')
    folder=original/('recovery-'+str(time.time_ns()));folder.mkdir()
    shutil.copy2(original/'original-session.json',folder/'original-session.json')
    session=Session(folder,45);session.owned=True
    reg=json.loads((original/'registration.json').read_text()) if (original/'registration.json').exists() else {}
    session.layout_name=reg.get('layout_name') or session.layout_name;session.script_name=reg.get('script_name') or session.script_name
    prior=original/'prior-editor.json'
    session.prior=json.loads(prior.read_text()) if prior.exists() else None
    session.restore_editor();restored=session.restore()
    w.write(folder/'recovery.json',{'original_job':identity,'restored':restored,'research_rerun':False,'autonomous_native_success':False,'steps':session.steps})
    seal_evidence(folder)
    if not restored:raise NativeBlocked('Recovery remains incomplete')
    return str(folder)
