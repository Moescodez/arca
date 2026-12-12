"""MNQ-C1 forward protocol v2 (src/paper_execution/forward_versions.py, scripts/paper/amend_c1_forward_v2.py).

v2 changes only the bound calendar and the group. On synthetic sessions, a v2 config must drive the unchanged engine
to exactly v1's decisions, fills and results; the writer must refuse anything that is not a pure extension of v1."""
import importlib.util
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from src.paper_execution import forward
from src.paper_execution import forward_versions as fv

ROOT = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


F = load("c1_forward_fixtures", ROOT / "tests/test_c1_forward.py")       # the synthetic market of the v1 tests
EXTRA = F.weekdays(date.fromisoformat(F.DAYS[-1]) + timedelta(days=1), 10)


def v2_setup(tmp: Path, *, calendar_days=None, early=None, seed=20261110, at=None, spec_text="protocol v2 fixture"):
    v1 = F.protocol(tmp / "v1")                                          # v1 boundary: DAYS[15] 23:30 UTC
    protocol = tmp / "FORWARD_PROTOCOL_v2.json"
    protocol.write_text(spec_text)
    cal = tmp / "calendar_v2.json"
    cal.write_text(json.dumps({"source": "synthetic v2 schedule", "scheduled_sessions": calendar_days or F.DAYS + EXTRA,
                               **({"early_close": early} if early else {})}))
    regs = [{"event_type": "experiment_registration", "strategy_id": t, "spec_sha256": forward.sha(protocol),
             "parameters": {"group": fv.V2}, "recorded_at": at or f"{F.DAYS[15]}T23:45:00+00:00"} for t in forward.TRIALS]
    return v1, dict(registry_rows=regs, calendar_path=cal, v1_dir=v1, protocol_path=protocol, seed=seed,
                    approved="test fixture")


def normalized(out: Path, run: str) -> list[str]:
    """Each journal event, with only the values v2 changes by design replaced: group, protocol and calendar hashes,
    and the boundary (v2's is its own, later, registration time)."""
    c = json.loads((out / "FORWARD_CONFIG.json").read_text())
    text = [json.dumps(e, sort_keys=True) for e in F.events(out / run / "journal.jsonl")]
    swaps = ((c["group"], "GROUP"), (forward.sha(out / "FORWARD_CONFIG.json"), "CONFIG"),
             (c["calendar"]["sha256"], "CALENDAR"), (c["evaluation_boundary"], "BOUNDARY"))
    for old, new in swaps:
        text = [t.replace(old, new) for t in text]
    return text


def test_v2_runs_the_unchanged_engine_to_exactly_v1s_decisions_and_results(tmp_path):
    v1, kw = v2_setup(tmp_path)
    v2 = tmp_path / "v2"
    fv.init_config_v2(v2, **kw)
    a, b = F.rebuild(v1, 24), F.rebuild(v2, 24)
    assert a["evaluation_sessions"] == b["evaluation_sessions"] == F.DAYS[20:24]
    c1, c2 = (json.loads((d / "FORWARD_CONFIG.json").read_text()) for d in (v1, v2))
    assert c2["group"] == fv.V2 and c2["mode"] == "FORWARD_EOD" and c2["protocol"]["version"] == 2
    assert c2["sources"] == c1["sources"] and c2["runtime"] == c1["runtime"] and c2["rules"] == c1["rules"]
    assert c2["supersedes"]["group"] == fv.V1 and c2["evaluation_boundary"] > c1["evaluation_boundary"]
    assert set(c1) < set(c2)                                             # every v1 field, plus provenance
    traded = 0
    for run in forward.RUNS:
        assert normalized(v1, run) == normalized(v2, run)
        r1, r2 = (json.loads((d / run / "report.json").read_text()) for d in (v1, v2))
        s1 = {k.rsplit(":", 1)[1]: arm["stats"] for k, arm in r1["arms"].items()}
        s2 = {k.rsplit(":", 1)[1]: arm["stats"] for k, arm in r2["arms"].items()}
        assert s1 == s2
        traded += sum(s["trades"] for s in s1.values())
    assert traded > 0                                                    # the comparison covers real trades
    e1, e2 = (json.loads((d / "evaluation.json").read_text()) for d in (v1, v2))
    assert {**e1, "group": None} == {**e2, "group": None} and e2["category"] == "registered forward evaluation"


def test_v2_config_is_written_once_and_only_as_a_pure_extension_of_v1(tmp_path):
    def refused(case: str, match: str, **change):
        v1, kw = v2_setup(tmp_path / case, **{k: v for k, v in change.items() if k != "kw"})
        kw.update(change.get("kw", {}))
        with pytest.raises(forward.ForwardRefused, match=match):
            fv.init_config_v2(tmp_path / case / "v2", **kw)

    refused("regs", "not registered under", kw={"registry_rows": []})
    refused("spec", "do not bind", kw={"protocol_path": ROOT / "docs/research/c1_forward/FORWARD_PROTOCOL.json"})
    refused("prefix", "does not start with v1", calendar_days=F.DAYS[:5] + F.DAYS[6:] + EXTRA)
    refused("short", "adds no sessions", calendar_days=F.DAYS)
    refused("early", "early closes added inside", early={F.DAYS[3]: "12:00"})
    refused("seed", "control seed", seed=7)
    refused("before", "after v1's boundary", at=f"{F.DAYS[15]}T23:00:00+00:00")
    v1, kw = v2_setup(tmp_path / "pins")
    config = json.loads((v1 / "FORWARD_CONFIG.json").read_text())
    config["sources"]["src/paper_execution/forward.py"] = "0" * 64
    (v1 / "FORWARD_CONFIG.json").write_text(json.dumps(config))
    with pytest.raises(forward.ForwardRefused, match="pinned sources differ"):
        fv.init_config_v2(tmp_path / "pins" / "v2", **kw)
    v1, kw = v2_setup(tmp_path / "once")
    fv.init_config_v2(tmp_path / "once" / "v2", **kw)
    with pytest.raises(forward.ForwardRefused, match="written once"):
        fv.init_config_v2(tmp_path / "once" / "v2", **kw)


def test_registrations_are_read_per_group_and_duplicates_refused():
    row = lambda t, g: {"event_type": "experiment_registration", "strategy_id": t, "parameters": {"group": g}}
    rows = [row(t, fv.V1) for t in forward.TRIALS] + [row(t, fv.V2) for t in forward.TRIALS]
    assert set(fv.registrations(rows, fv.V1)) == set(fv.registrations(rows, fv.V2)) == set(forward.TRIALS)
    with pytest.raises(forward.ForwardRefused, match="registered twice"):
        fv.registrations(rows + [row(forward.PRIMARY, fv.V2)], fv.V2)


def nth_weekday(year: int, month: int, weekday: int, n: int) -> str:
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))
    return d.isoformat()


def easter(y: int) -> date:                                              # anonymous Gregorian algorithm
    a, b, c = y % 19, y // 100, y % 100
    d, e = b // 4, b % 4
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month = (h + l - 7 * m + 114) // 31
    return date(y, month, (h + l - 7 * m + 114) % 31 + 1)


def test_v2_calendar_keeps_v1_and_adds_2028_by_the_holiday_rules():
    amend = load("amend_c1_forward_v2", ROOT / "scripts/paper/amend_c1_forward_v2.py")
    v1 = json.loads(amend.V1_CALENDAR.read_text())
    cal = amend.build_calendar(v1)
    days = cal["scheduled_sessions"]
    assert days[:len(v1["scheduled_sessions"])] == v1["scheduled_sessions"] and days[-1] == "2028-11-30"
    assert not fv.extension_problems({"scheduled_sessions": v1["scheduled_sessions"], "early_close": v1["early_close"]},
                                     {"scheduled_sessions": days, "early_close": cal["early_close"]})
    # NYSE 2028 full holidays, derived independently of the hard-coded list (2028-01-01 is a Saturday: none observed)
    rules = {nth_weekday(2028, 1, 0, 3), nth_weekday(2028, 2, 0, 3), (easter(2028) - timedelta(days=2)).isoformat(),
             (date(2028, 6, 1) - timedelta(days=(date(2028, 6, 1).weekday() - 0) % 7 or 7)).isoformat(),
             "2028-06-19", "2028-07-04", nth_weekday(2028, 9, 0, 1), nth_weekday(2028, 11, 3, 4)}
    assert rules == set(amend.NYSE_2028_FULL)
    added = days[len(v1["scheduled_sessions"]):]
    expected = [d for d in F.weekdays(date(2028, 1, 3), 500) if d <= "2028-11-30" and d not in rules]
    assert added == expected and len(added) == 231
    thanksgiving = date.fromisoformat(nth_weekday(2028, 11, 3, 4))
    assert (thanksgiving + timedelta(days=1)).isoformat() in cal["early_close"] and "2028-07-03" in cal["early_close"]
    assert all(d in days for d in cal["early_close"])                       # early closes stay scheduled sessions


def test_superseded_v1_refuses_to_run_or_init(monkeypatch, capsys):
    cli = load("forward_c1_cli", ROOT / "scripts/paper/forward_c1.py")
    for mode in ("--run", "--init"):
        monkeypatch.setattr("sys.argv", ["forward_c1.py", mode, "--group", fv.V1])
        assert cli.main() == 2
        assert "superseded by TF-PAPER-MNQ-C1-v2" in json.loads(capsys.readouterr().out)["refused"]
    monkeypatch.setattr("sys.argv", ["forward_c1.py", "--init", "--group", fv.V2])
    assert cli.main() == 2 and "amend_c1_forward_v2.py" in capsys.readouterr().out
