"""CFTC and Treasury adapters, the Dukascopy refusal, the independent verifier's windows and the admission step.
Synthetic payloads only; nothing reaches the network."""
import importlib.util
import json
from collections import namedtuple
from datetime import date
from pathlib import Path

import pytest

from src.data_acquisition import core, protected
from src.data_acquisition.adapters.cftc import CftcCot
from src.data_acquisition.adapters.dukascopy import DukascopyXau
from src.data_acquisition.adapters.treasury import TreasuryYieldCurve

ROOT = Path(__file__).resolve().parents[1]
Usage = namedtuple("Usage", "total used free")


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


VERIFY = load("verify_dataset_t", ROOT / "scripts/datasets/verify_dataset.py")
ADMIT = load("admit_dataset_t", ROOT / "scripts/datasets/admit_dataset.py")
LEGACY = ["report_date_as_yyyy_mm_dd", "cftc_contract_market_code", "open_interest_all", "tot_rept_positions_long_all",
          "nonrept_positions_long_all", "tot_rept_positions_short", "nonrept_positions_short_all"]


def cot_csv(code, days, oi=100, broken=None):
    lines = [",".join(f'"{c}"' for c in LEGACY)]
    for d in days:
        o = oi + (1 if d == broken else 0)
        lines.append(",".join(f'"{v}"' for v in (f"{d}T00:00:00.000", code, o, 60, 40, 70, 30)))
    return ("\n".join(lines) + "\n").encode()


def treasury_xml(days, ten=4.25):
    entries = "".join(f'<entry><content><m:properties><d:NEW_DATE>{d}T00:00:00</d:NEW_DATE>'
                      f'<d:BC_10YEAR>{ten}</d:BC_10YEAR><d:BC_2YEAR>4.0</d:BC_2YEAR></m:properties></content></entry>'
                      for d in days)
    return ('<feed xmlns="http://www.w3.org/2005/Atom" '
            'xmlns:m="http://schemas.microsoft.com/ado/2007/08/dataservices/metadata" '
            f'xmlns:d="http://schemas.microsoft.com/ado/2007/08/dataservices">{entries}</feed>').encode()


def fetch(tmp, adapter, instrument, a, b, payload):
    get = lambda url, params: core.Response(200, payload(params), {})
    return core.acquire(adapter, instrument, a, b, out=tmp, get=get, sleep=lambda s: None,
                        usage=lambda p: Usage(0, 0, 100 * 1024 ** 3))


def cot_payload(code, broken=None):
    def make(params):
        year = params["$where"].split("'")[3][:4]
        return cot_csv(code, [f"{year}-01-02", f"{year}-01-09", f"{year}-01-16"], broken=broken)
    return make


def test_cftc_chunks_are_checked_and_verified_independently(tmp_path, monkeypatch):
    out = tmp_path / "cftc_cot" / "COT-GC"
    res = fetch(out, CftcCot(reports=("legacy_fo",)), "COT-GC", date(2019, 1, 1), date(2020, 12, 31), cot_payload("088691"))
    assert res["fetched"] == ["COT-GC_legacy_fo_2019-01-01_2019-12-31", "COT-GC_legacy_fo_2020-01-01_2020-12-31"]
    monkeypatch.setattr(VERIFY, "DATA", tmp_path)
    monkeypatch.setattr("sys.argv", ["v", "cftc_cot", "COT-GC"])
    assert VERIFY.main() == 0
    v = json.loads((out / "VALIDATION.json").read_text())
    assert v["ok"] and v["reports"]["legacy_fo"]["weeks"] == 6 and v["identity_failures"] == 0
    wrong = cot_payload("209742")                                       # rows for another contract are never stored
    with pytest.raises(core.Refused, match="another contract"):
        fetch(tmp_path / "w", CftcCot(reports=("legacy_fo",)), "COT-GC", date(2021, 1, 1), date(2021, 12, 31), wrong)


def test_the_verifier_catches_an_accounting_break(tmp_path, monkeypatch):
    out = tmp_path / "cftc_cot" / "COT-GC"
    fetch(out, CftcCot(reports=("legacy_fo",)), "COT-GC", date(2019, 1, 1), date(2019, 12, 31),
          cot_payload("088691", broken="2019-01-09"))
    monkeypatch.setattr(VERIFY, "DATA", tmp_path)
    monkeypatch.setattr("sys.argv", ["v", "cftc_cot", "COT-GC"])
    assert VERIFY.main() == 4
    assert json.loads((out / "VALIDATION.json").read_text())["identity_failures"] == 1


def test_treasury_years_are_checked_and_out_of_year_rows_refused(tmp_path):
    out = tmp_path / "us_treasury" / "UST-PAR-NOMINAL"
    res = fetch(out, TreasuryYieldCurve(), "UST-PAR-NOMINAL", date(2020, 1, 1), date(2020, 12, 31),
                lambda p: treasury_xml([f"{p['field_tdr_date_value']}-01-02", f"{p['field_tdr_date_value']}-01-03"]))
    assert res["fetched"] == ["UST-PAR-NOMINAL_2020"]
    with pytest.raises(core.Refused, match="outside the requested 2021-01-01..2021-12-31"):
        fetch(tmp_path / "b", TreasuryYieldCurve(), "UST-PAR-NOMINAL", date(2021, 1, 1), date(2021, 12, 31),
              lambda p: treasury_xml(["2020-12-31"]))
    with pytest.raises(core.Refused, match="not XML"):
        fetch(tmp_path / "c", TreasuryYieldCurve(), "UST-PAR-NOMINAL", date(2021, 1, 1), date(2021, 12, 31),
              lambda p: b"<feed><entry>")                                 # a truncated download


def test_dukascopy_is_refused_on_its_terms_before_any_request(tmp_path):
    calls = []
    with pytest.raises(core.Refused, match="UNRESOLVED"):
        core.acquire(DukascopyXau(), "XAUUSD", date(2010, 1, 1), date(2010, 1, 2), out=tmp_path,
                     get=lambda u, p: calls.append(u), sleep=lambda s: None, usage=lambda p: Usage(0, 0, 10 ** 12))
    assert calls == []


def test_nasdaq_positioning_shares_the_reserved_index_windows():
    with pytest.raises(protected.ProtectedWindow):
        protected.assert_permitted("COT-NQ", date(2023, 1, 1), date(2023, 2, 1))
    protected.assert_permitted("COT-GC", date(2023, 1, 1), date(2023, 2, 1))     # gold has no 2022-24 reservation
    with pytest.raises(protected.ProtectedWindow):
        protected.assert_permitted("COT-GC", date(2026, 8, 1), date(2026, 8, 5))  # sealed MGC holdout


def test_the_verifiers_literal_windows_equal_the_policy():
    for fam, spans in protected.FAMILIES.items():
        policy = sorted((str(a), "9999-12-31" if b.year == 9999 else str(b)) for a, b, _ in spans)
        assert sorted(VERIFY.WINDOWS[fam]) == policy
    assert {k: protected.family(k) for k in VERIFY.FAMILY} == VERIFY.FAMILY


def test_admission_needs_a_fresh_passing_validation_and_dates_knowledge(tmp_path, monkeypatch):
    out = tmp_path / "cftc_cot" / "COT-GC"
    fetch(out, CftcCot(reports=("legacy_fo",)), "COT-GC", date(2025, 1, 1), date(2025, 12, 31), cot_payload("088691"))
    monkeypatch.setattr(ADMIT.core, "DATA_ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["a", "cftc_cot", "COT-GC"])
    with pytest.raises(SystemExit, match="no passing VALIDATION"):
        ADMIT.main()
    monkeypatch.setattr(VERIFY, "DATA", tmp_path)
    monkeypatch.setattr("sys.argv", ["v", "cftc_cot", "COT-GC"])
    assert VERIFY.main() == 0
    rows = ADMIT.cot_tables(out)["legacy_fo"]
    first = rows[0]
    assert first["as_of"] == "2025-01-02" and first["release_assumed_et"].startswith("2025-01-05T15:30")
    assert first["available_conservative_et"] == "2025-01-08T15:30:00-05:00"
    tables = ADMIT.cot_tables(out)
    a = ADMIT.write_gz_csv(tmp_path / "x.csv.gz", tables["legacy_fo"])
    b = ADMIT.write_gz_csv(tmp_path / "y.csv.gz", tables["legacy_fo"])
    assert a == b                                                         # deterministic derived bytes
    shut = {"report_date_as_yyyy_mm_dd": "2025-10-07"}
    assert any(s <= date(2025, 10, 7) <= e for s, e in ADMIT.SHUTDOWNS) and shut


def test_a_partial_year_is_requested_by_month_and_a_whole_year_reply_is_never_stored(tmp_path):
    """Regression for the 2026-H2 incident: the feed answered a year request with the whole year."""
    plan = TreasuryYieldCurve().plan("UST-PAR-NOMINAL", date(2026, 1, 1), date(2026, 6, 30))
    assert [c.key for c in plan] == [f"UST-PAR-NOMINAL_20260{m}" for m in range(1, 7)]
    assert all("field_tdr_date_value_month" in c.params and c.end <= date(2026, 6, 30) for c in plan)
    whole_year = lambda p: treasury_xml(["2026-06-01", "2026-07-01", "2026-11-09"])
    with pytest.raises(core.Refused, match="outside the requested"):
        fetch(tmp_path, TreasuryYieldCurve(), "UST-PAR-NOMINAL", date(2026, 6, 1), date(2026, 6, 30), whole_year)
    assert not list((tmp_path / "raw").glob("*.xml"))
    with pytest.raises(core.Refused, match="partial month"):
        TreasuryYieldCurve().plan("UST-PAR-NOMINAL", date(2026, 1, 1), date(2026, 6, 15))


def test_the_core_refuses_any_adapter_whose_rows_fall_outside_the_request(tmp_path):
    class Loose(CftcCot):
        def check(self, raw, chunk):
            return {"rows": 1, "first": "2018-12-31", "last": "2019-01-08"}     # a provider that ignored the filter
    with pytest.raises(core.Refused, match="outside the requested"):
        fetch(tmp_path, Loose(reports=("legacy_fo",)), "COT-GC", date(2019, 1, 1), date(2019, 12, 31), cot_payload("088691"))
    assert not list((tmp_path / "raw").glob("*.csv"))


def test_every_mcp_reserved_window_is_refused_by_the_pipeline():
    from src.arca_mcp.tools import RESERVED_WINDOWS
    for start, end, _ in RESERVED_WINDOWS:
        a, b = date.fromisoformat(start), date.fromisoformat(end)
        for inst in ("MNQ", "NQ", "COT-NQ", "M2K"):
            with pytest.raises(protected.ProtectedWindow):
                protected.assert_permitted(inst, a, b)


def test_the_catalog_lists_admissions_and_never_authorises_research(tmp_path, monkeypatch):
    from src.data_acquisition import catalog
    folder = tmp_path / "cftc_cot" / "COT-GC"
    folder.mkdir(parents=True)
    (folder / "ADMISSION.json").write_text(json.dumps({"id": "DATA-X", "instrument": "COT-GC", "role": "EXPLORATORY_CONTEXT"}))
    monkeypatch.setattr(catalog.core, "DATA_ROOT", tmp_path)
    cat = catalog.build(rows=[], futures={"datasets": []})
    assert [e["id"] for e in catalog.search(cat, "exploratory_context")] == ["DATA-X"]
    assert "not authorizations" in cat["rule"] and any(w["family"] == "index" for w in cat["protected_windows"])



def test_the_catalog_lists_each_admission_once_and_marks_superseded_versions(tmp_path, monkeypatch):
    from src.data_acquisition import catalog
    folder = tmp_path / "massive_fx" / "XAUUSD"
    folder.mkdir(parents=True)
    (folder / "ADMISSION.json").write_text(json.dumps({"id": "DATA-MASSIVE_FX-XAUUSD-v2", "role": "EXPLORATORY_SPOT_INDICATIVE"}))
    (folder / "ADMISSION_v1.json").write_text(json.dumps({"id": "DATA-MASSIVE_FX-XAUUSD-v1", "role": "EXPLORATORY_SPOT_INDICATIVE"}))
    monkeypatch.setattr(catalog.core, "DATA_ROOT", tmp_path)
    rows = [{"event_type": "dataset_admission", "name": n, "payload": {"instrument": "XAUUSD"}, "recorded_at": "x"}
            for n in ("DATA-MASSIVE_FX-XAUUSD-v1", "DATA-MASSIVE_FX-XAUUSD-v2")]           # registry rows: not listed again
    cat = catalog.build(rows=rows, futures={"datasets": []})
    got = {e["id"]: e["role"] for e in cat["entries"] if e["id"].startswith("DATA-")}
    assert got == {"DATA-MASSIVE_FX-XAUUSD-v2": "EXPLORATORY_SPOT_INDICATIVE",
                   "DATA-MASSIVE_FX-XAUUSD-v1": "SUPERSEDED by DATA-MASSIVE_FX-XAUUSD-v2"}
    assert sum(e["id"].startswith("DATA-") for e in cat["entries"]) == 2

def test_massive_fx_plans_only_registered_sessions():
    from src.data_acquisition.adapters import massive_fx
    rows = [{"event_type": "research_decision", "name": "DATA-MASSIVE_FX-XAUUSD-SAMPLE-PLAN-v1", "payload": {"sessions": ["2025-01-08"]}},
            {"event_type": "research_decision", "name": "DATA-MASSIVE_FX-XAUUSD-2Y-PLAN-v1", "payload": {"sessions": ["2025-01-08", "2025-01-09"]}},
            {"event_type": "research_decision", "name": "SOMETHING-ELSE", "payload": {"sessions": ["2025-01-10"]}}]
    assert massive_fx.registered_sessions(rows) == ("2025-01-08", "2025-01-09")
    assert massive_fx.registered_sessions([]) == ()
    adapter = massive_fx.MassiveFxGold(sessions=massive_fx.registered_sessions([]))
    assert adapter.plan("XAUUSD", date(2025, 1, 1), date(2025, 12, 31)) == []          # no plan, no request
    keys = [c.key for c in massive_fx.MassiveFxGold(sessions=massive_fx.registered_sessions(rows)).plan("XAUUSD", date(2025, 1, 9), date(2025, 1, 9))]
    assert keys == ["XAUUSD_2025-01-09"]


def test_massive_fx_bars_outside_the_session_window_fail_and_provider_gaps_are_notes(tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    et = ZoneInfo("America/New_York")

    def ms(y, mo, d, h, mi):
        return int(datetime(y, mo, d, h, mi, tzinfo=et).timestamp() * 1000)

    def file(session, stamps):
        rows = [{"t": t, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 1, "n": 1} for t in stamps]
        p = tmp_path / f"XAUUSD_{session}.json"
        p.write_text(json.dumps({"ticker": "C:XAUUSD", "status": "OK", "resultsCount": len(rows), "results": rows}))
        return p, {"key": f"XAUUSD_{session}"}
    files = [file("2025-03-05", [ms(2025, 3, 4, 18, 1), ms(2025, 3, 4, 19, 59)]),     # ends the evening before: a gap
             file("2025-03-06", [ms(2025, 3, 5, 18, 0), ms(2025, 3, 6, 16, 59)]),     # both window edges, inclusive start
             file("2025-03-07", [ms(2025, 3, 6, 17, 59), ms(2025, 3, 7, 17, 0)])]     # one minute either side: outside
    out = VERIFY.verify_massive_fx("XAUUSD", tmp_path, files)
    assert out["problems"] == ["XAUUSD_2025-03-07.json: 2 bars outside the session window (18:00 ET the day before to 17:00 ET)"]
    assert any(n.startswith("2025-03-05: last bar 2025-03-04 19:59 ET") for n in out["notes"])
    assert not any(n.startswith("2025-03-06") for n in out["notes"])


def test_an_empty_provider_day_adds_no_rows_to_the_fx_table(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    for key, body in (("XAUUSD_2025-12-25", {"ticker": "C:XAUUSD", "resultsCount": 0, "status": "OK"}),
                      ("XAUUSD_2025-12-26", {"ticker": "C:XAUUSD", "resultsCount": 1, "status": "OK",
                                             "results": [{"t": 1766790060000, "o": 1.0, "h": 1.0, "l": 1.0, "c": 1.0, "v": 2, "n": 2}]})):
        (raw / f"{key}.json").write_text(json.dumps(body))
        (raw / f"{key}.receipt.json").write_text(json.dumps({"key": key, "retrieved_at": "2026-11-10T00:00:00+00:00"}))
    rows = ADMIT.fx_table(tmp_path)
    assert [r["session"] for r in rows] == ["2025-12-26"]


def test_an_older_registered_admission_version_is_refused_before_anything_is_written(tmp_path, monkeypatch):
    from src.backtest.gold import registry_events
    (tmp_path / "ADMISSION.json").write_text(json.dumps({"id": "DATA-MASSIVE_FX-XAUUSD-v2"}))
    registered = {"DATA-MASSIVE_FX-XAUUSD-v1", "DATA-MASSIVE_FX-XAUUSD-v2"}
    monkeypatch.setattr(registry_events, "find", lambda kind, name: [{"name": name}] if name in registered else [])
    with pytest.raises(SystemExit, match="already registered and the current admission is DATA-MASSIVE_FX-XAUUSD-v2"):
        ADMIT.refuse_superseded_version(tmp_path, "DATA-MASSIVE_FX-XAUUSD-v1")
    ADMIT.refuse_superseded_version(tmp_path, "DATA-MASSIVE_FX-XAUUSD-v2")      # the current one may be re-run
    ADMIT.refuse_superseded_version(tmp_path, "DATA-MASSIVE_FX-XAUUSD-v3")      # a new version may be admitted


def test_a_refused_admission_writes_nothing_and_an_accepted_rerun_keeps_its_time(tmp_path, monkeypatch):
    from src.backtest.gold import registry_events
    out = tmp_path / "cftc_cot" / "COT-GC"
    fetch(out, CftcCot(reports=("legacy_fo",)), "COT-GC", date(2025, 1, 1), date(2025, 12, 31), cot_payload("088691"))
    monkeypatch.setattr(VERIFY, "DATA", tmp_path)
    monkeypatch.setattr("sys.argv", ["v", "cftc_cot", "COT-GC"])
    assert VERIFY.main() == 0
    monkeypatch.setattr(ADMIT.core, "DATA_ROOT", tmp_path)
    monkeypatch.setattr("sys.argv", ["a", "cftc_cot", "COT-GC"])
    monkeypatch.setattr(registry_events, "find", lambda kind, name: [])

    def changed(*a, **k):
        raise RuntimeError("DATA-CFTC_COT-COT-GC-v1 is already registered with different content; use a new version")
    monkeypatch.setattr(registry_events, "record", changed)
    with pytest.raises(SystemExit, match="nothing was written"):
        ADMIT.main()
    assert not (out / "ADMISSION.json").exists() and not (out / "derived").exists()
    accepted = []
    monkeypatch.setattr(registry_events, "record", lambda *a, **k: accepted.append(a[1]) or {})
    assert ADMIT.main() == 0
    first = json.loads((out / "ADMISSION.json").read_text())
    assert accepted == ["DATA-CFTC_COT-COT-GC-v1"] and (out / "derived/legacy_fo.csv.gz").exists()
    import datetime as dt

    class Later(dt.datetime):                                              # a re-run on a later day
        @classmethod
        def now(cls, tz=None):
            return dt.datetime(2030, 1, 1, tzinfo=tz)
    monkeypatch.setattr(ADMIT, "datetime", Later)
    assert ADMIT.main() == 0
    assert json.loads((out / "ADMISSION.json").read_text())["admitted_at"] == first["admitted_at"]


def test_the_catalog_marks_the_redesignated_databento_history_as_reused_development(tmp_path, monkeypatch):
    from src.data_acquisition import catalog
    monkeypatch.setattr(catalog.core, "DATA_ROOT", tmp_path)
    adm = [{"event_type": "dataset_admission", "name": n, "payload": {"instrument": n.split("-")[1]}, "recorded_at": "x"}
           for n in ("GOLD-GC-HIST-ADMISSION-v1-history", "GOLD-MGC-HIST-ADMISSION-v1-reconciliation")]
    before = {e["id"]: e["role"] for e in catalog.build(rows=adm, futures={"datasets": []})["entries"] if e["id"].startswith("GOLD-")}
    assert before["GOLD-GC-HIST-ADMISSION-v1-history"] == "CONSUMED_VALIDATION"
    decision = {"event_type": "research_decision", "name": catalog.REUSE_DECISION,
                "payload": {"admissions": {"GOLD-GC-HIST-ADMISSION-v1-history": "x"}, "partitions_for_reuse": {"development": ["2019-01-02", "2024-10-31"]},
                            "excluded_hypotheses": ["G1-G6"]}}
    after = {e["id"]: e for e in catalog.build(rows=adm + [decision], futures={"datasets": []})["entries"] if e["id"].startswith("GOLD-")}
    assert after["GOLD-GC-HIST-ADMISSION-v1-history"]["role"] == "DEVELOPMENT_REUSED_WITH_DISCLOSURE"
    assert after["GOLD-GC-HIST-ADMISSION-v1-history"]["redesignation"] == catalog.REUSE_DECISION
    assert after["GOLD-MGC-HIST-ADMISSION-v1-reconciliation"]["role"] == "DEVELOPMENT_OR_VALIDATION"     # not named, unchanged
