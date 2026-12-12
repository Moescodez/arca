"""Workflow v6 symbol switch, driven against a fake operator (no TradingView)."""
import time
import pytest
from src.research import tradingview_workflow as wf

CHART_NVDA = {"path": [0, 1], "role": "AXImage", "description": "Chart for BATS:NVDA, 1 hour", "title": "", "value": ""}
CHART_MNQ = dict(CHART_NVDA, description="Chart for CME_MINI:MNQ1!, 1 hour")
BUTTON = {"path": [0, 2], "role": "AXButton", "title": "NVDA", "description": "", "value": ""}
OLD_FIELD = {"path": [0, 3], "role": "AXTextField", "title": "", "description": "", "value": "layout"}


class Fake:
    def __init__(self, extra_fields=1):
        self.stage, self.actions, self.extra = 0, [], extra_fields

    def inspect(self):
        nodes = [CHART_MNQ if self.stage >= 3 else CHART_NVDA, BUTTON, OLD_FIELD]
        if self.stage >= 1:
            value = wf.SYMBOL if self.stage >= 2 else ""
            nodes += [{"path": [0, 9, i], "role": "AXTextField", "title": "", "description": "", "value": value} for i in range(self.extra)]
        return {"window": "t", "nodes": nodes}

    def act(self, node, operation="click", **kw):
        self.actions.append((operation, node.get("title") or node.get("value"), kw))
        if operation == "click" and node is not None and node.get("title") == "NVDA":
            self.stage = 1
        elif operation == "text":
            assert kw["text"] == wf.SYMBOL and node["path"] == [0, 9, 0]
            self.stage = 2
        elif operation == "key":
            assert kw == {"key": "enter"} and node["value"] == wf.SYMBOL
            self.stage = 3


def session(fake):
    s = object.__new__(wf.Session)
    s.p = wf.presets.get(wf.PRESET)
    s.layout_name = s.script_name = "ARCA · MNQ Opening Range Demo · 16 Nov"
    s.client, s.steps, s.deadline, s.folder = fake, [], time.monotonic() + 60, None
    s.record = lambda name, outcome, **d: s.steps.append((name, outcome, d))
    return s


def test_switches_only_through_one_new_search_field_and_verifies_the_contract():
    fake = Fake()
    s = session(fake)
    s.switch_symbol(fake.inspect())
    assert [a[0] for a in fake.actions] == ["click", "text", "key"]
    assert s.steps[-1] == ("switch_symbol", "verified", {"symbol": "CME_MINI:MNQ1!", "from_symbol": "BATS:NVDA, 1 hour"})
    assert s.symbol_active(fake.inspect())


def test_refuses_when_the_search_field_is_ambiguous():
    fake = Fake(extra_fields=2)
    s = session(fake)
    with pytest.raises(wf.NativeBlocked):
        s.switch_symbol(fake.inspect())
    assert [a[0] for a in fake.actions] == ["click"]          # nothing typed


def test_refuses_without_a_unique_symbol_button():
    fake = Fake()
    s = session(fake)
    state = fake.inspect()
    state["nodes"].append(dict(BUTTON, path=[0, 7]))
    with pytest.raises(wf.NativeBlocked, match="missing or ambiguous"):
        s.switch_symbol(state)
    assert fake.actions == []


def test_click_reobserves_when_the_selector_changed_before_input_and_never_otherwise():
    calls = []

    class Flaky:
        def __init__(self, failures, message):
            self.failures, self.message = failures, message

        def inspect(self):
            return {"window": "t", "nodes": [{"path": [0], "role": "AXStaticText", "title": "", "description": "", "value": "Create new layout"}]}

        def act(self, node, method):
            calls.append(method)
            if self.failures:
                self.failures -= 1
                raise RuntimeError(self.message)

    s = session(Flaky(1, '{"error":"Selector changed"}'))
    s.click("Create new layout", "AXStaticText")
    assert len(calls) == 2 and s.steps[-1][1] == "input_sent_not_success"
    calls.clear()
    s = session(Flaky(1, '{"error":"Hit test mismatch"}'))
    with pytest.raises(RuntimeError):
        s.click("Create new layout", "AXStaticText")
    assert len(calls) == 1                                     # any other failure stops; no second attempt


def test_settle_waits_for_two_identical_observations():
    class Growing:
        n = 0

        def inspect(self):
            self.n += 1
            k = min(self.n, 3)
            return {"window": "t", "nodes": [{"path": [i], "role": "AXGroup"} for i in range(k * 10)]}

    g = Growing()
    s = session(g)
    r = s.settle(seconds=20)
    assert len(r["nodes"]) == 30 and g.n == 4


def test_save_own_layout_saves_only_this_jobs_layout(tmp_path):
    from pathlib import Path
    SAVE = "Save all charts for all symbols and intervals on your layout"

    class Screen:
        def __init__(self, window, saved=False):
            self.window, self.saved, self.clicks = window, saved, []

        def inspect(self):
            label = "All changes saved" if self.saved else SAVE
            return {"window": self.window, "nodes": [{"path": [0], "role": "AXButton", "title": "", "description": label, "value": ""}]}

        def act(self, node, method):
            self.clicks.append(node["description"]); self.saved = True

    own = Screen("MNQ1! / ThesisIQ Research 500e7edc2a")
    s = session(own); s.folder = Path("500e7edc2a744ff8b981d69e49cb4d18"); s.layout_name = 'ThesisIQ Research 500e7edc2a'
    s.save_own_layout()
    assert own.clicks == [SAVE] and s.steps[-1][0:2] == ("save_own_layout", "verified")
    other = Screen("NVDA / SKH")
    s = session(other); s.folder = Path("500e7edc2a744ff8b981d69e49cb4d18"); s.layout_name = 'ThesisIQ Research 500e7edc2a'
    with pytest.raises(wf.NativeBlocked, match="not this job"):
        s.save_own_layout()
    assert other.clicks == []                                  # never saves someone else's layout


from pathlib import Path


def test_compile_retries_once_only_on_the_exact_transient_translation_error():
    src = (Path(__file__).resolve().parents[1] / "src/research/tradingview_workflow.py").read_text()
    block = src[src.index("transient=lambda r:"):src.index("if not self.name_fields():")]          # v37: name_fields()
    assert "for attempt in (1,2):" in block and "if not transient(r):break" in block
    assert "if attempt==2:raise NativeBlocked('Pine translation failed twice" in block
    assert wf.TRANSIENT_TRANSLATION == "Script could not be translated from: null"


def test_restore_by_discard_closes_only_this_jobs_tab_then_verifies_before_archiving(tmp_path, monkeypatch):
    import json as _json
    from pathlib import Path as P
    job = "57c41d939317402a82f05b5d1fd7e2e1"
    state = tmp_path / "session.json"
    original = {"mode": "tab_v16", "original_titles": ["NVDA / SKH"], "original_tab_key": "NVDA/SKH", "pid": 1}
    state.write_text(_json.dumps(original)); monkeypatch.setattr(wf, "STATE", state)
    calls = []

    class Life:
        def list_tabs(self):
            return {"tabs": [{"label": "NVDA ▼ 1 / SKH", "key": "NVDA/SKH"},
                             {"label": "MNQ1! ▼ 2 / ThesisIQ Research 57c41d9393", "key": "MNQ/ThesisIQResearchcd"}]}

        def tidy_tabs(self, keep, close, own):
            calls.append((keep, close, own)); return {"verified": True}

    one = _json.loads((P(__file__).parent / "fixtures/tradingview_tabstrip/one-tab.json").read_text())["nodes"]
    monkeypatch.setattr(wf.observer, "invoke", lambda a: {"running": True, "pid": 1, "nodes": one})
    s = object.__new__(wf.Session); s.steps = []; s.folder = P(job); s.lifecycle = Life(); s.layout_name = 'ThesisIQ Research 57c41d9393'
    s.record = lambda name, outcome, **d: s.steps.append((name, outcome, d))
    assert s.restore_by_discard(original)
    assert calls == [("NVDA/SKH", ["MNQ/ThesisIQResearchcd"], ["ThesisIQ Research 57c41d9393"])]
    assert not state.exists() and state.with_name(f"restored-workflow-{job}-discard.json").exists()
    # a foreign or changed checkpoint is never touched
    state.write_text(_json.dumps(dict(original, pid=2))); calls.clear()
    assert not s.restore_by_discard(original) and calls == []


import time as _t


class IntervalScreen:
    """Fake chart: the header button and/or the menu row may fail to apply the interval."""
    def __init__(self, button_works, menu_works, has_button=True):
        self.interval, self.menu_open, self.calls = "15 minutes", False, []
        self.button_works, self.menu_works, self.has_button = button_works, menu_works, has_button

    def inspect(self):
        nodes = [{"path": [0], "role": "AXImage", "description": f"Chart for COMEX:MGC1!, {self.interval}", "title": "", "value": ""},
                 {"path": [1], "role": "AXPopUpButton", "description": "Chart interval", "title": "", "value": ""}]
        if self.has_button:
            nodes.append({"path": [2], "role": "AXRadioButton", "description": "5 minutes", "title": "", "value": ""})
        if self.menu_open:
            nodes.append({"path": [3], "role": "AXRow", "description": "", "title": "5 minutes", "value": ""})
        return {"window": "t", "nodes": nodes}

    def act(self, node, method="click", **kw):
        self.calls.append((node["role"], kw.get("key")))
        if node["role"] == "AXRadioButton" and self.button_works:
            self.interval = "5 minutes"
        elif node["role"] == "AXPopUpButton" and not kw:
            self.menu_open = True
        elif node["role"] == "AXPopUpButton" and kw.get("key") == "escape":
            self.menu_open = False
        elif node["role"] == "AXRow":
            self.menu_open = False
            if self.menu_works:
                self.interval = "5 minutes"


def g1_session(fake):
    s = session(fake)
    s.p = wf.presets.get("TV-MGC-G1-PARITY-v1")
    return s


def test_interval_uses_the_header_button_first():
    f = IntervalScreen(button_works=True, menu_works=False)
    s = g1_session(f); s.set_interval()
    assert f.calls == [("AXRadioButton", None)] and s.steps[-1][2]["route"] == "button"


def test_interval_falls_back_to_the_menu_once_when_the_button_does_not_apply():
    f = IntervalScreen(button_works=False, menu_works=True)
    s = g1_session(f); s.set_interval()
    assert s.steps[-1][0:2] == ("set_interval", "verified") and s.steps[-1][2]["route"] == "menu"


def test_interval_stops_when_neither_route_applies():
    f = IntervalScreen(button_works=False, menu_works=False)
    s = g1_session(f)
    with pytest.raises(wf.NativeBlocked, match="not applied"):
        s.set_interval()
    assert sum(1 for c in f.calls if c[0] == "AXRow") == 1          # the menu is tried exactly once


class FlakySymbol:
    """First Enter: TradingView says the symbol does not exist; the repeated switch resolves (or not)."""
    def __init__(self, resolves_on_retry=True):
        self.stage, self.enters, self.resolves = "nvda", 0, resolves_on_retry

    def inspect(self):
        nodes = [{"path": [1], "role": "AXButton", "title": "NVDA" if self.stage == "nvda" else "MGC1!", "description": "", "value": ""}]
        if self.stage == "nvda":
            nodes.append({"path": [0], "role": "AXImage", "description": "Chart for BATS:NVDA, 1 day", "title": "", "value": ""})
        elif self.stage == "invalid":
            nodes.append({"path": [5], "role": "AXStaticText", "description": "", "title": "", "value": "This symbol doesn't exist"})
        elif self.stage == "ok":
            nodes.append({"path": [0], "role": "AXImage", "description": "Chart for COMEX:MGC1!, 1 day", "title": "", "value": ""})
        if getattr(self, "field", None) is not None:
            nodes.append({"path": [9], "role": "AXTextField", "title": "", "description": "", "value": self.field})
        return {"window": ("NVDA" if self.stage == "nvda" else "MGC1!") + " / ThesisIQ Research x", "nodes": nodes}

    def act(self, node, method="click", **kw):
        if method == "click":
            self.field = ""
        elif method == "text":
            self.field = kw["text"]
        elif method == "key":
            self.enters += 1; self.field = None
            self.stage = "ok" if (self.enters == 2 and self.resolves) else "invalid"


def test_symbol_reported_invalid_is_rechecked_and_repeated_once():
    f = FlakySymbol(resolves_on_retry=True)
    s = g1_session(f); s.switch_symbol(f.inspect())
    assert f.enters == 2 and s.steps[-1][0:2] == ("switch_symbol", "verified")
    assert any(x[0:2] == ("switch_symbol", "retry") for x in s.steps)


def test_symbol_reported_invalid_twice_stops():
    f = FlakySymbol(resolves_on_retry=False)
    s = g1_session(f)
    with pytest.raises(wf.NativeBlocked, match="does not exist, twice"):
        s.switch_symbol(f.inspect())
    assert f.enters == 2


def test_symbol_search_falls_back_to_the_legend_change_symbol_button():
    class Xau(FlakySymbol):
        def inspect(self):
            r = super().inspect()
            if self.stage == "nvda":
                r["nodes"] = [n for n in r["nodes"] if n.get("title") != "NVDA"] + [
                    {"path": [7], "role": "AXButton", "title": "", "description": "Change symbol", "value": ""}]
            return r
    f = Xau(resolves_on_retry=True); f.enters = 1        # resolves on the first Enter
    s = g1_session(f); s.switch_symbol(f.inspect())
    assert s.steps[0][2]["label"] == "Change symbol" and s.steps[-1][0:2] == ("switch_symbol", "verified")


def test_symbol_search_clicks_the_exact_result_row_when_listed():
    class Rows(FlakySymbol):
        def inspect(self):
            r = super().inspect()
            if getattr(self, "field", None):
                r["nodes"].append({"path": [11], "role": "AXStaticText", "title": "", "description": "", "value": "Micro Gold Futures"})
            return r
        def act(self, node, method="click", **kw):
            if method == "click" and node.get("value") == "Micro Gold Futures":
                self.field = None; self.stage = "ok"; self.clicked_row = True; return
            super().act(node, method, **kw)
    f = Rows()
    s = g1_session(f); s.switch_symbol(f.inspect())
    assert getattr(f, "clicked_row", False) and f.enters == 0 and s.steps[-1][0:2] == ("switch_symbol", "verified")


class Covered(Fake):
    """v29: the symbol button is covered for the first `covered` clicks (run b634fb2b)."""
    def __init__(self, covered):
        super().__init__()
        self.covered = covered

    def act(self, node, operation="click", **kw):
        if operation == "click" and node.get("title") == "NVDA" and self.covered:
            self.covered -= 1
            self.actions.append(("refused", "NVDA", {}))
            raise RuntimeError('point (502.0, 82.0) expected AXButton NVDA hit AXStaticText  \n{"error":"Hit test mismatch","verified":false}')
        return super().act(node, operation, **kw)


def test_covered_button_is_retried_with_the_same_exact_hit_test(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = Covered(2)
    s = session(fake)
    s.switch_symbol(fake.inspect())
    assert [a[0] for a in fake.actions] == ["refused", "refused", "click", "text", "key"]
    assert [x[1] for x in s.steps if x[0] == "symbol_button"] == ["covered_retry", "covered_retry", "opened"]
    assert s.steps[-1][:2] == ("switch_symbol", "verified")


def test_button_still_covered_after_four_looks_fails_closed(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = Covered(9)
    s = session(fake)
    s.SEARCH_WAIT = 0.3
    with pytest.raises(wf.NativeBlocked, match="did not open"):
        s.switch_symbol(fake.inspect())
    # v31: four exact looks, then AXPress and the coarse visual click on the same button (both ignored here); nothing typed
    assert [a[0] for a in fake.actions] == ["refused"] * 4 + ["press", "visual_click"]


LEGEND = {"path": [0, 4], "role": "AXButton", "title": "", "description": "Change symbol", "value": ""}


class CoveredHeaderWithLegend(Fake):
    """v30 (run 1dc44593): the header button is always covered; the legend's Change symbol button is clickable."""
    def inspect(self):
        r = super().inspect()
        r["nodes"].append(LEGEND)
        return r

    def act(self, node, operation="click", **kw):
        if operation == "click" and node.get("title") == "NVDA":
            self.actions.append(("refused", "NVDA", {}))
            raise RuntimeError('expected AXButton NVDA hit AXStaticText {"error":"Hit test mismatch","verified":false}')
        if operation == "click" and node.get("description") == "Change symbol":
            self.actions.append(("click", "Change symbol", {}))
            self.stage = 1
            return None
        return super().act(node, operation, **kw)


def test_covered_header_button_falls_back_to_the_legend_button(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = CoveredHeaderWithLegend()
    s = session(fake)
    s.SEARCH_WAIT = 0.3
    s.switch_symbol(fake.inspect())
    # v31: the header button keeps its four exact looks, AXPress and visual click, then the legend button opens the search
    assert [a[0] for a in fake.actions] == ["refused"] * 4 + ["press", "visual_click", "click", "text", "key"] and fake.actions[6][1] == "Change symbol"
    assert s.steps[-1][:2] == ("switch_symbol", "verified")



class CoveredV31(Fake):
    """v31: the header button (and optionally the legend button) is covered by its own label for pointer clicks."""
    def __init__(self, opens_on, legend=True):
        super().__init__()
        self.opens_on, self.legend = opens_on, legend

    def inspect(self):
        r = super().inspect()
        if self.legend:
            r["nodes"].append(LEGEND)
        return r

    def act(self, node, operation="click", **kw):
        if operation in ("click", "press", "visual_click") and node.get("role") == "AXButton":
            self.actions.append((operation, node.get("title") or node.get("description"), kw))
            key = (operation, node.get("title") or node.get("description"))
            if operation == "click":
                raise RuntimeError('{"error":"Hit test mismatch","verified":false}')
            if key in self.opens_on:
                self.stage = 1
            return
        super().act(node, operation, **kw)


def ladder_session(fake):
    s = session(fake)
    s.SEARCH_WAIT = 0.3
    return s


def test_v31_covered_header_opens_by_press_and_then_switches(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = CoveredV31({("press", "NVDA")})
    s = ladder_session(fake)
    s.switch_symbol(fake.inspect())
    assert [a[0] for a in fake.actions] == ["click"] * 4 + ["press", "text", "key"]
    assert ("symbol_button", "opened", {"button": "NVDA", "route": "press"}) in s.steps
    assert s.steps[-1][1] == "verified"


def test_v31_press_ignored_falls_to_visual_click_then_legend(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = CoveredV31({("visual_click", "Change symbol")})
    s = ladder_session(fake)
    s.switch_symbol(fake.inspect())
    routes = [(a[0], a[1]) for a in fake.actions if a[0] in ("click", "press", "visual_click")]
    assert routes == [("click", "NVDA")] * 4 + [("press", "NVDA"), ("visual_click", "NVDA")] + [("click", "Change symbol")] * 4 + \
        [("press", "Change symbol"), ("visual_click", "Change symbol")]
    assert ("symbol_button", "opened", {"button": "Change symbol", "route": "visual_click"}) in s.steps


def test_v31_every_route_fails_closed_and_nothing_is_typed(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = CoveredV31(set())
    s = ladder_session(fake)
    with pytest.raises(wf.NativeBlocked, match="did not open"):
        s.switch_symbol(fake.inspect())
    assert all(a[0] in ("click", "press", "visual_click") for a in fake.actions)


def test_v33_session_toggle_clears_a_covering_panel_then_clicks_exactly(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    clicks = []

    class Panel:
        def __init__(self, covered_until):
            self.collapsed, self.covered_until = [], covered_until

        def inspect(self):
            labels = ["Regular trading hours", "Collapse strategy report", "Collapse panel"]
            roles = {"Regular trading hours": "AXPopUpButton"}
            return {"window": "t", "nodes": [{"path": [i], "role": roles.get(l, "AXButton"), "title": "", "description": l, "value": ""}
                                             for i, l in enumerate(labels)]}

        def act(self, node, method="click", **kw):
            clicks.append(node["description"])
            if node["description"].startswith("Collapse"):
                self.collapsed.append(node["description"])
            elif len(self.collapsed) < self.covered_until:
                raise RuntimeError('point (801.5, 386.0) expected AXPopUpButton  hit AXGroup {"error":"Hit test mismatch"}')

    s = session(Panel(1))
    s.session_popup("Regular trading hours")
    assert clicks == ["Regular trading hours", "Collapse strategy report", "Regular trading hours"]
    assert ("session_toggle", "opened_after_clearing", {"by": "Collapse strategy report"}) in s.steps
    clicks.clear()
    s = session(Panel(9))
    with pytest.raises(wf.NativeBlocked, match="Session toggle covered"):
        s.session_popup("Regular trading hours")
    assert clicks == ["Regular trading hours", "Collapse strategy report", "Regular trading hours", "Collapse panel", "Regular trading hours"]


def test_v35_covered_daily_range_button_is_not_cleared_and_menu_row_is_pressed(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    acts = []

    class UI:
        def inspect(self):
            labels = [(wf.Session.DAILY_RANGE, "AXButton"), ("Collapse strategy report", "AXButton"), ("1 day", "AXRow")]
            return {"window": "t", "nodes": [{"path": [i], "role": r, "title": "", "description": l, "value": ""}
                                             for i, (l, r) in enumerate(labels)]}

        def act(self, node, method="click", **kw):
            acts.append((method, node["description"]))
            if method == "click":
                raise RuntimeError('point (244.0, 386.0) expected AXButton  hit AXGroup {"error":"Hit test mismatch"}')

    s = session(UI())
    with pytest.raises(wf.NativeBlocked, match="interval menu"):
        s.range_button_click()
    assert ("click", "Collapse strategy report") not in acts            # v35: never clears before this button
    acts.clear()
    s.menu_row("1 day")
    assert acts == [("click", "1 day"), ("press", "1 day")]
    assert ("interval_menu_row", "pressed", {"label": "1 day"}) in s.steps
