"""Synthetic tests for scripts/research/alpha_scan_v2_freeze.py: admission selection and the registration refusals.

No registry, spec or data file is read or written: every path and registry call is redirected to tmp_path or memory.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec_ = importlib.util.spec_from_file_location("as2_freeze", ROOT / "scripts" / "research" / "alpha_scan_v2_freeze.py")
FZ = importlib.util.module_from_spec(spec_)
spec_.loader.exec_module(FZ)

from src.research import alpha_scan_v2 as engine  # noqa: E402
from src.research import pre_earn_drift_gates as gates  # noqa: E402

CODE = {"a.py": "1" * 64, "b.py": "2" * 64}
RUNTIME = {"python_version": "3.x", "numpy_version": "9.9", "platform": "test"}
MANIFEST, PE = "m" * 64, "p" * 64


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def admission_row(tmp: Path, *, code=CODE, runtime=RUNTIME, manifest=MANIFEST, report_text="{}\n", eid="adm1") -> dict:
    return {"event_id": eid, "event_type": "research_decision", "name": FZ.ADMISSION_PASSED,
            "payload": {"manifest_sha256": manifest, "pre_earn_spec_sha256": PE, "code_sha256": dict(code),
                        "python_version": runtime["python_version"], "numpy_version": runtime["numpy_version"],
                        "report_sha256": _sha(report_text), "n": 585, "block_counts": list(engine.EXPECTED_BLOCKS)}}


@pytest.fixture
def env(tmp_path, monkeypatch):
    adm = tmp_path / "ADMISSION.json"
    adm.write_text("{}\n")
    monkeypatch.setattr(FZ, "ADMISSION", adm)
    monkeypatch.setattr(FZ, "SPEC", tmp_path / "SPEC.json")
    monkeypatch.setattr(FZ, "SHA", tmp_path / "SPEC.sha256")
    monkeypatch.setattr(engine, "code_sha256", lambda root=None: dict(CODE))
    monkeypatch.setattr(gates, "runtime", lambda: dict(RUNTIME))
    monkeypatch.setattr(FZ, "binding", lambda rows: (PE, MANIFEST))
    monkeypatch.setattr(engine, "check_spec", lambda spec, pe, man: None)
    return tmp_path


def test_admission_selects_the_one_matching_current_code(env):
    rows = [admission_row(env, code={"a.py": "0" * 64, "b.py": "2" * 64}, eid="old"), admission_row(env, eid="new")]
    assert FZ.admission_decision(rows, MANIFEST, PE)["event_id"] == "new"


@pytest.mark.parametrize("case", ["none", "two", "runtime", "report", "pe", "manifest"])
def test_admission_refusals(env, case):
    rows = [admission_row(env)]
    if case == "none":
        rows = [admission_row(env, code={"a.py": "0" * 64})]
    elif case == "two":
        rows = [admission_row(env, eid="x"), admission_row(env, eid="y")]
    elif case == "runtime":
        rows = [admission_row(env, runtime={**RUNTIME, "numpy_version": "1.0"})]
    elif case == "report":
        (env / "ADMISSION.json").write_text('{"changed": 1}\n')
    elif case == "pe":
        rows[0]["payload"]["pre_earn_spec_sha256"] = "q" * 64
    elif case == "manifest":
        rows = [admission_row(env, manifest="z" * 64)]
    with pytest.raises(SystemExit):
        FZ.admission_decision(rows, MANIFEST, PE)


class FakeRegistry:
    def __init__(self, rows):
        self.rows = list(rows)

    def read_registry(self):
        return list(self.rows)

    def append_event(self, event):
        if any(r.get("event_id") == event["event_id"] for r in self.rows):
            return False
        self.rows.append(event)
        return True

    def register_experiment(self, **kw):
        self.rows.append({"event_id": "reg-" + kw["timestamp"], "event_type": "experiment_registration",
                          "strategy_id": kw["strategy_id"], "spec_sha256": kw["spec_sha256"],
                          "parameters": kw["parameters"]})
        return True


def frozen(env, admission_event_id="new", code=CODE) -> str:
    spec = {"study": FZ.STUDY, "trial": FZ.TRIAL, "question": "q",
            "admission": {"event_id": admission_event_id, "code_sha256": dict(code)}}
    FZ.SPEC.write_text(json.dumps(spec))
    digest = FZ.sha(FZ.SPEC)
    FZ.SHA.write_text(f"{digest}  SPEC.json\n")
    return digest


def use(monkeypatch, reg):
    from src.research import experiment_registry
    for name in ("read_registry", "append_event", "register_experiment"):
        monkeypatch.setattr(experiment_registry, name, getattr(reg, name))


def test_register_writes_approval_then_trial_and_is_idempotent(env, monkeypatch):
    digest = frozen(env)
    reg = FakeRegistry([admission_row(env, eid="new")])
    use(monkeypatch, reg)
    assert FZ.register("owner approved the AS03 registration") == 0
    approvals = [r for r in reg.rows if r.get("name") == FZ.APPROVAL]
    regs = [r for r in reg.rows if r.get("event_type") == "experiment_registration"]
    assert len(approvals) == 1 and len(regs) == 1
    assert approvals[0]["sleeve"] == "A" and approvals[0]["payload"]["sleeve"] == "A"
    assert regs[0]["spec_sha256"] == digest and regs[0]["parameters"]["sleeve"] == "A"
    n = len(reg.rows)
    assert FZ.register("owner approved the AS03 registration") == 0
    assert len(reg.rows) == n


def test_register_completes_a_missing_registration(env, monkeypatch):
    frozen(env)
    reg = FakeRegistry([admission_row(env, eid="new")])
    reg.register_experiment = lambda **kw: False          # first attempt: approval written, registration fails
    use(monkeypatch, reg)
    with pytest.raises(SystemExit):
        FZ.register("owner approved the AS03 registration")
    assert [r for r in reg.rows if r.get("name") == FZ.APPROVAL]
    reg2 = FakeRegistry(reg.rows)
    use(monkeypatch, reg2)
    assert FZ.register("owner approved the AS03 registration") == 0
    assert len([r for r in reg2.rows if r.get("event_type") == "experiment_registration"]) == 1


@pytest.mark.parametrize("case", ["code_changed", "other_admission", "short_words", "approval_other_hash",
                                  "registered_other_hash", "sha_mismatch"])
def test_register_refusals_write_nothing(env, monkeypatch, case):
    digest = frozen(env, admission_event_id="other" if case == "other_admission" else "new")
    rows = [admission_row(env, eid="new")]
    if case == "approval_other_hash":
        rows.append({"event_id": "a0", "event_type": "research_decision", "name": FZ.APPROVAL, "spec_sha256": "f" * 64})
    if case == "registered_other_hash":
        rows.append({"event_id": "r0", "event_type": "experiment_registration", "strategy_id": FZ.TRIAL,
                     "spec_sha256": "f" * 64})
    if case == "code_changed":
        monkeypatch.setattr(engine, "code_sha256", lambda root=None: {**CODE, "a.py": "9" * 64})
    if case == "sha_mismatch":
        FZ.SHA.write_text("0" * 64 + "  SPEC.json\n")
    reg = FakeRegistry(rows)
    use(monkeypatch, reg)
    n = len(reg.rows)
    with pytest.raises(SystemExit):
        FZ.register("x" if case == "short_words" else "owner approved the AS03 registration")
    assert len(reg.rows) == n
    assert digest


REAL_CHECK = engine.check_spec


@pytest.fixture
def spec_env(env, monkeypatch):
    """build_spec's inputs redirected under tmp_path, with the real check_spec restored."""
    root = env
    monkeypatch.setattr(FZ, "ROOT", root)
    files = {"COUNTS": root / "COUNTS.json", "PROPOSAL_CHECK": root / "check.json", "PROPOSAL": root / "prop.yaml",
             "PROTOCOL": root / "protocol.md", "DEFINITIONS": root / "spec.md"}
    counts = {"data": {"manifest_sha256": MANIFEST, "pre_earn_spec_sha256": PE},
              "AS03": {"mde_primary": {"MDE_bps": 289.0, "G": 18}, "primary_long_events_n": 585}}
    files["COUNTS"].write_text(json.dumps(counts))
    files["PROPOSAL_CHECK"].write_text(json.dumps({"verdict": "READY_FOR_SPEC"}))
    for k in ("PROPOSAL", "PROTOCOL", "DEFINITIONS"):
        files[k].write_text(k)
    reds = (root / "rt1.md", root / "rt2.md")
    for r in reds:
        r.write_text(r.name)
    for k, v in files.items():
        monkeypatch.setattr(FZ, k, v)
    monkeypatch.setattr(FZ, "RED_TEAMS", reds)
    monkeypatch.setattr(FZ, "COUNTS_SHA", FZ.sha(files["COUNTS"]))
    monkeypatch.setattr(engine, "conjunction_power", lambda: {"effects_bps": [0.0, 15.5], "by_effect_bps": {}})
    monkeypatch.setattr(engine, "check_spec", REAL_CHECK)
    return root


def test_build_spec_passes_the_real_check_and_carries_what_later_steps_read(spec_env):
    spec = json.loads(json.dumps(FZ.build_spec([admission_row(spec_env, eid="new")])))
    REAL_CHECK(spec, PE, MANIFEST)
    assert spec["sleeve"] == "A" and spec["trial"] == FZ.TRIAL
    assert spec["admission"]["event_id"] == "new" and spec["admission"]["code_sha256"] == CODE
    assert spec["event_set"]["n"] == 585 and spec["event_set"]["block_counts"] == list(engine.EXPECTED_BLOCKS)
    st = spec["statistics"]
    assert st["alpha_one_sided"] == FZ.ALPHA and st["dsr_sr_var"] is None
    assert spec["interpretations"] == list(engine.INTERPRETATIONS)
    assert spec["data"]["manifest_sha256"] == MANIFEST and spec["data"]["pre_earn_spec_sha256"] == PE


@pytest.mark.parametrize("case", ["counts_sha", "checker", "binding"])
def test_build_spec_refusals(spec_env, monkeypatch, case):
    if case == "counts_sha":
        monkeypatch.setattr(FZ, "COUNTS_SHA", "0" * 64)
    elif case == "checker":
        FZ.PROPOSAL_CHECK.write_text(json.dumps({"verdict": "NOT_READY"}))
    elif case == "binding":
        monkeypatch.setattr(FZ, "binding", lambda rows: (PE, "y" * 64))
    with pytest.raises(SystemExit):
        FZ.build_spec([admission_row(spec_env, eid="new")])
