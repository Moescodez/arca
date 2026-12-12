"""Workflow v36 table presets (indicator results as chart tables), driven against a fake operator. No TradingView."""
import json
import time

import pytest

from src.research import tradingview_workflow as wf


def node(path, role, label="", value=""):
    return {"path": path, "role": role, "title": "", "description": label, "value": value}


class FakeUI:
    """Legend with two scripts (ours + a leftover), our Settings dialog with the mode dropdown and the page field."""

    def __init__(self, title, combo_role="AXComboBox"):
        self.title, self.dialog, self.menu, self.mode, self.page, self.acts = title, False, False, "W1", "1", []
        self.combo_role = combo_role

    def inspect(self):
        nodes = [node([0, 5, 1, 0], "AXStaticText", value=self.title), node([0, 5, 1, 3], "AXButton", "Settings"),
                 node([0, 5, 2, 0], "AXStaticText", value="ARCA leftover strategy"), node([0, 5, 2, 3], "AXButton", "Settings"),
                 node([0, 8], "AXButton", "Collapse panel")]
        if self.dialog:
            nodes += [node([0, 9, 0], "AXRadioButton", "Inputs"), node([0, 9, 1], self.combo_role, value=self.mode),
                      node([0, 9, 2], "AXTextField", value=self.page), node([0, 9, 9], "AXButton", "Ok")]
        if self.menu:
            nodes += [node([0, 9, 1, 0, i], "AXMenuItem", m) for i, m in enumerate(("W1", "E1", "E2"))]
            nodes += [node([0, 9, 1, 0, i, 0], "AXStaticText", value=m) for i, m in enumerate(("W1", "E1", "E2"))]   # as in run 9cb3799d
        return {"window": "t", "nodes": nodes}

    def act(self, n, operation="click", **kw):
        self.acts.append((operation, n.get("description") or n.get("value"), kw))
        if n["path"] == [0, 5, 1, 3]:
            self.dialog = True
        elif n["path"] == [0, 5, 2, 3]:
            raise AssertionError("clicked another script's Settings")
        elif n["path"] == [0, 9, 1]:
            self.menu = True
        elif n["role"] == "AXMenuItem":
            self.mode, self.menu = n["description"], False
        elif operation == "text":
            self.page = kw["text"]
        elif n.get("description") == "Ok":
            self.dialog = False


def session(fake, preset_id):
    s = object.__new__(wf.Session)
    s.p = wf.presets.get(preset_id)
    s.client, s.steps, s.deadline = fake, [], time.monotonic() + 60
    s.record = lambda name, outcome, **d: s.steps.append((name, outcome, d))
    return s


def test_own_settings_picks_our_legend_row_and_inputs_are_set_and_verified(tmp_path, monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = FakeUI("ARCA VOLMAN ui probe v1")
    s = session(fake, "TV-ES-VOLMAN-UIPROBE-v1")
    s.folder = tmp_path
    assert s.own_settings()["path"] == [0, 5, 1, 3]
    s.set_table_inputs("E1", 3, "P3")
    assert fake.mode == "E1" and fake.page == "3" and not fake.dialog
    assert ("table_input", "set", {"input": "estimator_mode", "value": "E1", "shot": "P3"}) in s.steps
    assert ("table_input", "set", {"input": "results_page", "value": 3, "shot": "P3"}) in s.steps
    assert ("table_input", "dialog_closed", {"shot": "P3"}) in s.steps
    assert [a for a in fake.acts if a[0] == "text"] == [("text", "1", {"text": "3"})]


def test_ambiguous_mode_input_stops_before_any_change(tmp_path, monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = FakeUI("ARCA VOLMAN ui probe v1")
    orig = fake.inspect

    def twice():
        r = orig()
        if fake.dialog:
            r["nodes"].append(node([0, 9, 7], "AXComboBox", value="W1"))
        return r
    fake.inspect = twice
    s = session(fake, "TV-ES-VOLMAN-UIPROBE-v1")
    s.folder = tmp_path
    with pytest.raises(wf.NativeBlocked, match="Estimator mode input missing or ambiguous"):
        s.set_table_inputs("E1", None, "P3")
    assert fake.mode == "W1" and not any(a[0] == "text" for a in fake.acts)


def test_table_capture_follows_the_preset_shots_and_records_hashes(tmp_path, monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    from src.research import tradingview_capture as cap
    shots = []

    def fake_capture(out):
        out.write_bytes(b"png" + out.name.encode())
        shots.append((out.name, fake.mode, fake.page))
        return {"ok": True, "sha256": "x" * 64, "width": 400, "height": 300, "window_id": 7, "crop_box": [900, 60, 1300, 360]}
    monkeypatch.setattr(cap, "capture", fake_capture)
    fake = FakeUI("ARCA VOLMAN study v1")
    s = session(fake, "TV-ES-VOLMAN-STUDY-v1")
    s.folder = tmp_path
    out = s.table_capture()
    assert out == {"table_shots": 16}
    first = [x for x in shots if not x[0].endswith("_b.png")]
    assert first == [("A1.png", "W1", "1"), ("A2.png", "W1", "2"), ("A3.png", "W1", "3"), ("A4.png", "W1", "4"),
                     ("B1.png", "E1", "1"), ("B2.png", "E1", "2"), ("B3.png", "E1", "3"), ("B4.png", "E1", "4")]
    rec = json.loads((tmp_path / "table-capture.json").read_text())
    assert rec["preset"] == "TV-ES-VOLMAN-STUDY-v1" and len(rec["shots"]) == 16


def test_failed_capture_stops_the_run(tmp_path, monkeypatch):
    clock = [time.monotonic()]
    monkeypatch.setattr(wf.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    monkeypatch.setattr(wf.time, "monotonic", lambda: clock[0])
    from src.research import tradingview_capture as cap
    monkeypatch.setattr(cap, "capture", lambda out: {"ok": False, "error": "image looks blank"})
    s = session(FakeUI("ARCA VOLMAN ui probe v1"), "TV-ES-VOLMAN-UIPROBE-v1")
    s.folder = tmp_path
    with pytest.raises(wf.NativeBlocked, match="Table capture failed for P1"):
        s.table_capture()
    assert sum(1 for st in s.steps if st[0:2] == ("table_capture", "retry")) >= 9     # looked again for ~60 s first


def test_registered_table_trial_never_repeats(tmp_path):
    job = tmp_path / "abc"
    job.mkdir()
    (job / "registration.json").write_text(json.dumps({"preset": "TV-ES-VOLMAN-STUDY-v1"}))
    (job / "steps.json").write_text(json.dumps([{"operation": "begin"}]))
    wf.refuse_repeated_table_trial("TV-ES-VOLMAN-STUDY-v1", home=tmp_path)        # never reached the Pine step: allowed
    (job / "steps.json").write_text(json.dumps([{"operation": "pine_source", "outcome": "verified"}]))
    (job / "actions").mkdir()
    (job / "actions" / "request-1.json").write_text(json.dumps({"operation": "click", "label": "Add to chart"}))
    (job / "actions" / "response-1.json").write_text(json.dumps({"stdout": "", "stderr": 'point (1,1) expected AXButton hit AXStaticText {"error":"Hit test mismatch"}'}))
    wf.refuse_repeated_table_trial("TV-ES-VOLMAN-STUDY-v1", home=tmp_path)        # pasted, Add to chart NOT sent: allowed
    (job / "actions" / "request-2.json").write_text(json.dumps({"operation": "click", "label": "Add to chart"}))
    (job / "actions" / "response-2.json").write_text(json.dumps({"stdout": "Issued; independent readback required"}))
    with pytest.raises(wf.NativeBlocked, match="already ran"):
        wf.refuse_repeated_table_trial("TV-ES-VOLMAN-STUDY-v1", home=tmp_path)    # Add to chart issued: never again
    (job / "actions" / "request-2.json").unlink(); (job / "actions" / "response-2.json").unlink()
    (job / "steps.json").write_text(json.dumps([{"operation": "pine_compile", "outcome": "verified"}]))
    with pytest.raises(wf.NativeBlocked, match="already ran"):
        wf.refuse_repeated_table_trial("TV-ES-VOLMAN-STUDY-v1", home=tmp_path)
    wf.refuse_repeated_table_trial("TV-ES-VOLMAN-UIPROBE-v1", home=tmp_path)      # the outcome-free probe may repeat


def test_option_not_selectable_cancels_dialog_and_stops(tmp_path, monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = FakeUI("ARCA VOLMAN ui probe v1")
    orig_act = fake.act

    def act(n, operation="click", **kw):
        if n["role"] == "AXMenuItem":
            raise RuntimeError('point (1,1) expected AXMenuItem  hit AXGroup {"error":"Hit test mismatch"}')
        if n.get("description") == "Cancel":
            fake.dialog = fake.menu = False
            fake.acts.append((operation, "Cancel", kw))
            return
        return orig_act(n, operation, **kw)
    fake.act = act
    orig_inspect = fake.inspect

    def inspect():
        r = orig_inspect()
        if fake.dialog:
            r["nodes"].append(node([0, 9, 8], "AXButton", "Cancel"))
        return r
    fake.inspect = inspect
    s = session(fake, "TV-ES-VOLMAN-UIPROBE-v1")
    s.folder = tmp_path
    with pytest.raises(wf.NativeBlocked, match="not selectable"):
        s.set_table_inputs("E1", None, "P3")
    assert fake.mode == "W1" and not fake.dialog and any(a[1] == "Cancel" for a in fake.acts)


def test_table_crop_keeps_only_the_white_table_on_a_dark_chart():
    import numpy as np
    from src.research import tradingview_capture as cap
    g = np.full((900, 1600), 25, dtype=np.uint8)            # dark chart
    g[100:700:7, 50:1500] = 200                             # candles / grid noise (thin)
    g[60:420, 1000:1450] = 255                              # the table
    g[60:420:24, 1000:1450] = 120                           # cell borders
    g[70:410:24, 1010:1300] = 0                             # text strokes
    box = cap.table_box(g)
    assert box is not None and 995 <= box[0] <= 1000 and 1450 <= box[2] <= 1454 and box[1] <= 60 and box[3] >= 420
    light = np.full((900, 1600), 250, dtype=np.uint8)       # light theme: not isolatable, fail closed
    assert cap.table_box(light) is None


def test_saved_job_auditor_v7_accepts_table_actions_only_for_table_presets(tmp_path):
    from src.research import tradingview_recovery_saved as R

    def job(name, preset, reqs):
        j = tmp_path / name
        (j / "actions").mkdir(parents=True)
        (j / "registration.json").write_text(json.dumps({"preset": preset, "layout_name": "ARCA · Research runs", "script_name": "S"}))
        for i, q in enumerate(reqs):
            (j / "actions" / f"request-{1000 + i}.json").write_text(json.dumps(q))
        return j
    reqs = [{"operation": "click", "role": "AXMenuItem", "label": "Indicator"},
            {"operation": "click", "role": "AXComboBox", "label": "W1"},
            {"operation": "click", "role": "AXMenuItem", "label": "E1"},
            {"operation": "key", "role": "AXComboBox", "label": "W1", "key": "escape"},
            {"operation": "text", "role": "AXTextField", "label": "1", "text": "3"},
            {"operation": "visual_click", "role": "AXButton", "label": "Cancel"}]
    assert R.account(job("a1", "TV-ES-VOLMAN-UIPROBE-v1", reqs))[0] == []
    assert R.account(job("a2", "TV-ES-VOLMAN-STUDY-v1", reqs))[0] == []
    assert len(R.account(job("a3", "TV-ES-VOLMAN-CENSUS-W1-v1", reqs))[0]) == 5          # a strategy preset: all flagged
    bad = [{"operation": "click", "role": "AXMenuItem", "label": "E2"},                     # E2 never accepted
           {"operation": "text", "role": "AXTextArea", "label": "x", "text": "3"},         # page text outside a text field
           {"operation": "text", "role": "AXTextField", "label": "1", "text": "7"}]        # not one of the preset's pages
    assert len(R.account(job("a4", "TV-ES-VOLMAN-STUDY-v1", bad))[0]) == 3
    assert R.editor_never_saved(job("a5", "TV-ES-VOLMAN-STUDY-v1", [{"operation": "click", "role": "AXMenuItem", "label": "Indicator"},
                                                                     {"operation": "click", "role": "AXButton", "label": "Save"}]))[0]


def test_v37_save_dialog_name_field_accepts_title_with_counter():
    s = session(FakeUI("x"), "TV-ES-VOLMAN-UIPROBE-v1")
    r = {"nodes": [node([1], "AXTextField", value="ARCA VOLMAN ui probe v1 1"), node([2], "AXTextField", value="something else"),
                   node([3], "AXTextField", value="ARCA VOLMAN ui probe v1x")]}
    assert [n["path"] for n in s.name_fields(r)] == [[1]]
    assert [n["path"] for n in s.name_fields({"nodes": [node([4], "AXTextField", value="ARCA VOLMAN ui probe v1")]})] == [[4]]


def test_v38_collapsed_legend_is_expanded_before_the_title_wait(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)

    class Legend:
        def __init__(self):
            self.open, self.acts = False, []

        def inspect(self):
            nodes = [node([0, 1], "AXButton", "Show indicators legend"), node([0, 2], "AXButton", "Show indicator legend")]
            if self.open:
                nodes.append(node([0, 5, 1, 0], "AXStaticText", value="ARCA VOLMAN ui probe v1"))
            return {"window": "t", "nodes": nodes}

        def act(self, n, operation="click", **kw):
            self.acts.append(n["description"])
            if n["description"] == "Show indicators legend":
                self.open = True
    fake = Legend()
    s = session(fake, "TV-ES-VOLMAN-UIPROBE-v1")
    s.show_legend()
    assert fake.acts == ["Show indicators legend"] and ("legend", "expanded", {"by": "Show indicators legend"}) in s.steps


class Leftovers:
    def __init__(self, probes, study=False):
        self.probes, self.study, self.acts = probes, study, []

    def inspect(self):
        nodes = [node([0, 4, 2, 2, 1, 2], "AXButton", "Remove")]                       # another script's row
        for i in range(self.probes):
            nodes += [node([0, 4, 2, 5 + i, 0], "AXStaticText", value="ARCA VOLMAN ui probe v1"),
                      node([0, 4, 2, 5 + i, 1, 2], "AXButton", "Remove"),
                      node([0, 4, 2, 5 + i, 1, 4], "AXButton", "More options for ARCA VOLMAN ui probe v1")]
        if self.study:
            nodes.append(node([0, 4, 2, 9, 0], "AXStaticText", value="ARCA VOLMAN study v1"))
        return {"window": "t", "nodes": nodes}

    def act(self, n, operation="click", **kw):
        self.acts.append((operation, n.get("description") or n.get("value"), tuple(n["path"])))
        if n.get("description") == "Remove":
            assert n["path"][3] >= 5, "removed another script's row"
            self.probes -= 1


def test_v39_removes_every_earlier_probe_instance(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = Leftovers(4)
    s = session(fake, "TV-ES-VOLMAN-STUDY-v1")
    s.clear_table_leftovers()
    assert fake.probes == 0 and [a[1] for a in fake.acts].count("Remove") == 4 and not any("More options" in a[1] for a in fake.acts)
    assert all(a[0] == "press" for a in fake.acts if a[1] == "Remove")                # v46: AXPress first
    assert ("table_leftovers", "removed", {"count": 4}) in s.steps


def test_v39_an_earlier_study_instance_stops_the_run(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = Leftovers(1, study=True)
    s = session(fake, "TV-ES-VOLMAN-STUDY-v1")
    with pytest.raises(wf.NativeBlocked, match="earlier study instance"):
        s.clear_table_leftovers()
    assert fake.acts == []


def test_saved_job_auditor_v8_legend_and_probe_removal_only(tmp_path):
    from src.research import tradingview_recovery_saved as R

    def job(name, preset, reqs):
        j = tmp_path / name
        (j / "actions").mkdir(parents=True)
        (j / "registration.json").write_text(json.dumps({"preset": preset, "layout_name": "ARCA · Research runs", "script_name": "S"}))
        for i, q in enumerate(reqs):
            (j / "actions" / f"request-{1000 + i}.json").write_text(json.dumps(q))
        return j
    ok = [{"operation": "click", "role": "AXButton", "label": "Show indicators legend"},
          {"operation": "click", "role": "AXButton", "label": "More options for ARCA VOLMAN ui probe v1"},
          {"operation": "click", "role": "AXMenuItem", "label": "Remove"},
          {"operation": "key", "role": "AXButton", "label": "More options for ARCA VOLMAN ui probe v1", "key": "escape"}]
    assert R.account(job("b1", "TV-ES-VOLMAN-STUDY-v1", ok))[0] == []
    assert len(R.account(job("b2", "TV-ES-VOLMAN-CENSUS-W1-v1", ok))[0]) == 4                # not a table preset
    bad = [{"operation": "click", "role": "AXButton", "label": "More options for ARCA VOLMAN study v1"}]
    assert len(R.account(job("b3", "TV-ES-VOLMAN-STUDY-v1", bad))[0]) == 1                    # the study is never touched


def test_v41_hover_then_remove_needs_two_clicks(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = Leftovers(1)
    hovered = []
    orig = fake.act

    def act(n, operation="click", **kw):
        if n.get("description") == "Remove" and not hovered:
            hovered.append(True)
            fake.acts.append((operation, "Remove(hover)", tuple(n["path"])))
            return
        return orig(n, operation, **kw)
    fake.act = act
    s = session(fake, "TV-ES-VOLMAN-UIPROBE-v1")
    s.deadline = time.monotonic() + 60
    s.clear_table_leftovers()
    assert fake.probes == 0 and any(st[0:2] == ("table_leftovers", "press_after_click") for st in s.steps)

def test_v46_remove_click_miss_is_not_fatal(monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = Leftovers(1)
    orig = fake.act

    def act(n, operation="click", **kw):
        if n.get("description") == "Remove" and operation == "press":
            raise RuntimeError("AXPress failed")
        return orig(n, operation, **kw)
    fake.act = act
    s = session(fake, "TV-ES-VOLMAN-UIPROBE-v1")
    s.clear_table_leftovers()
    assert fake.probes == 0 and any(st[0:2] == ("table_leftovers", "not_sent") for st in s.steps)


def test_v45_table_presets_use_the_shared_layout_again(tmp_path):
    from src.research import tradingview_presets as P
    lay, script = P.run_names(P.get("TV-ES-VOLMAN-UIPROBE-v1"), 1795140000.0, tmp_path)
    assert lay == P.SHARED_LAYOUT and script.startswith("ARCA · VOLMAN · ui probe v1")      # v45: shared layout again
    lay2, _ = P.run_names(P.get("TV-ES-VOLMAN-CENSUS-W1-v1"), 1795140000.0, tmp_path)
    assert lay2 == P.SHARED_LAYOUT


def test_table_crop_on_a_light_chart_uses_the_border_grid():
    import numpy as np
    from src.research import tradingview_capture as cap
    g = np.full((900, 1600), 255, dtype=np.uint8)            # light chart
    g[:, 1540:] = 240                                        # price axis strip
    for x in range(560, 1500, 12):
        g[300:520, x:x + 4] = 60                              # dark candles (vertical)
    x0, x1, y0, y1 = 1050, 1480, 70, 420
    g[y0, x0:x1 + 1] = 40; g[y1, x0:x1 + 1] = 40               # top / bottom border
    for y in range(y0, y1, 35):
        g[y, x0:x1 + 1] = 40                                  # row borders
    g[y0:y1 + 1, x0] = 40; g[y0:y1 + 1, x1] = 40               # left / right border
    g[y0:y1 + 1, 1260] = 40                                   # column border
    for y in range(y0 + 10, y1 - 10, 35):
        g[y:y + 8, x0 + 10:x0 + 120:3] = 0                    # text
    assert cap.table_box(g) is None                           # light background: the dark-chart method declines
    box = cap.table_box_bordered(g)
    assert box is not None and abs(box[0] - (x0 - 2)) <= 1 and abs(box[1] - (y0 - 2)) <= 1 and box[2] >= x1 and box[3] >= y1


def test_table_crop_light_chart_borderless_table_by_text_block():
    import numpy as np
    from src.research import tradingview_capture as cap
    g = np.full((900, 1600), 255, dtype=np.uint8)            # light chart, borderless white table
    for x in range(560, 1450, 12):
        g[300:520, x:x + 4] = 130                             # coloured candles (mid grey level)
    g[100:800:30, 1548:1590] = 20                             # price-axis labels at the right edge
    for y in range(80, 400, 34):
        g[y:y + 10, 1060:1200:2] = 10                         # label text
        g[y:y + 10, 1300:1420:2] = 10                         # value text
    assert cap.table_box(g) is None and cap.table_box_bordered(g) is None
    box = cap.table_box_text(g)
    assert box is not None and box[0] <= 1060 and box[2] >= 1420 and box[1] <= 80 and box[3] >= 390 and box[2] < 1548


def test_table_crop_dark_chart_table_touching_the_right_edge():
    import numpy as np
    from src.research import tradingview_capture as cap
    g = np.zeros((1614, 2206), dtype=np.uint8)                # pure black chart (run 40d452fe), table at the right edge
    g[90:552, 1677:2206] = 255
    g[100:540:40, 1700:2150:3] = 0                            # text
    box = cap.table_box(g)
    assert box is not None and box[0] <= 1677 and box[2] == 2206 and box[1] <= 90 and box[3] >= 552


def test_table_crop_real_probe_table_on_black_with_right_edge_line():
    import numpy as np
    from PIL import Image
    from src.research import tradingview_capture as cap
    p1 = Image.new("L", (529, 462), 255)
    from PIL import ImageDraw
    d = ImageDraw.Draw(p1)
    for y in range(20, 440, 60):
        d.text((20, y), "ARCA VOLMAN ui probe v1    19970909", fill=0)
    t = np.asarray(p1)
    g = np.zeros((1614, 2206), dtype=np.uint8)
    g[90:552, 2206 - 529:2206] = t
    g[600:1600, 2204:2206] = 255                                   # thin white line lower on the right edge
    box = cap.table_box_fullres(g)
    assert box is not None and box[0] <= 2206 - 529 and box[1] <= 90 and box[3] >= 552 and box[3] < 600


def test_v44_settings_click_ignored_then_axpress_opens_the_dialog(tmp_path, monkeypatch):
    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    fake = FakeUI("ARCA VOLMAN ui probe v1")
    orig = fake.act

    def act(n, operation="click", **kw):
        if n["path"] == [0, 5, 1, 3] and operation == "click":
            fake.acts.append(("click", "Settings(ignored)", kw))
            return                                             # hover-only button: the pointer click does nothing
        return orig(n, operation, **kw)
    fake.act = act
    s = session(fake, "TV-ES-VOLMAN-UIPROBE-v1")
    s.folder = tmp_path
    s.set_table_inputs("E1", 3, "P3")
    assert fake.mode == "E1" and fake.page == "3"
    assert ("table_settings", "opened", {"by": "press"}) in s.steps                  # v46: AXPress is tried first


def test_saved_job_auditor_v9_accepts_remove_press_only_for_table_presets(tmp_path):
    from src.research import tradingview_recovery_saved as R

    def job(name, preset, reqs):
        j = tmp_path / name
        (j / "actions").mkdir(parents=True)
        (j / "registration.json").write_text(json.dumps({"preset": preset, "layout_name": "ARCA · Research runs", "script_name": "S"}))
        for i, q in enumerate(reqs):
            (j / "actions" / f"request-{1000 + i}.json").write_text(json.dumps(q))
        return j
    reqs = [{"operation": "press", "role": "AXButton", "label": "Remove"},
            {"operation": "press", "role": "AXButton", "label": "Settings"}]
    assert R.account(job("c1", "TV-ES-VOLMAN-UIPROBE-v1", reqs))[0] == []
    assert len(R.account(job("c2", "TV-ES-VOLMAN-CENSUS-W1-v1", reqs))[0]) == 1         # Remove press flagged off-table


def test_table_crop_wide_study_page_extending_left_of_the_search_band():
    import numpy as np
    from src.research import tradingview_capture as cap
    g = np.zeros((1614, 2206), dtype=np.uint8)
    g[170:900, 300:2100] = 255                                      # a wide page: starts left of 30% of the width (662 px)
    g[180:890:30, 320:2080:5] = 0                                   # text rows
    box = cap.table_box_fullres(g)
    assert box is not None and box[0] <= 300 and box[2] >= 2100 and box[1] <= 170 and box[3] >= 900


def test_table_crop_large_study_table_filling_most_of_a_dark_window():
    import numpy as np
    from src.research import tradingview_capture as cap
    g = np.full((1614, 2206), 18, dtype=np.uint8)                   # dark chart
    g[170:1168, 920:2203] = 255                                     # a 1283 x 998 table (run ab72b190 diagnostics)
    g[180:1160:28, 940:2180:4] = 0                                  # text
    box = cap.table_box_fullres(g)
    assert box is not None and box[0] <= 920 and box[2] >= 2203 and box[1] <= 170 and box[3] >= 1168
    light = np.full((1614, 2206), 255, dtype=np.uint8)              # a light chart is still declined
    light[300:500:12, 700:1500] = 120
    assert cap.table_box_fullres(light) is None


def test_v49_owner_approved_redisplay_unblocks_only_that_job(tmp_path):
    job = tmp_path / "ab72"
    (job / "actions").mkdir(parents=True)
    (job / "registration.json").write_text(json.dumps({"preset": "TV-ES-VOLMAN-STUDY-v1"}))
    (job / "steps.json").write_text(json.dumps([{"operation": "pine_compile", "outcome": "verified"}]))
    with pytest.raises(wf.NativeBlocked):
        wf.refuse_repeated_table_trial("TV-ES-VOLMAN-STUDY-v1", home=tmp_path)
    (tmp_path / "rerun-approvals.json").write_text(json.dumps({"ab72": {"preset": "TV-ES-VOLMAN-STUDY-v1", "approval": "owner text"}}))
    wf.refuse_repeated_table_trial("TV-ES-VOLMAN-STUDY-v1", home=tmp_path)
    other = tmp_path / "cd34"
    (other / "actions").mkdir(parents=True)
    (other / "registration.json").write_text(json.dumps({"preset": "TV-ES-VOLMAN-STUDY-v1"}))
    (other / "steps.json").write_text(json.dumps([{"operation": "pine_compile", "outcome": "verified"}]))
    with pytest.raises(wf.NativeBlocked, match="cd34"):
        wf.refuse_repeated_table_trial("TV-ES-VOLMAN-STUDY-v1", home=tmp_path)
