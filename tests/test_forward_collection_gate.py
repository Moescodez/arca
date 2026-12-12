from datetime import date

import pytest

from src.data_acquisition import forward_collection as fc, protected


def auth_row(name="A1", instrument="MGC", source="massive", first="2026-11-02"):
    p = {"instrument": instrument, "source": source, "partition": "forward", "first_session": first, "scope": "journal",
         "research_use": fc.RESEARCH_USE, "owner_statement": "x", "authorized_on": "2026-11-16",
         "protected_rule_unchanged": "protected.assert_permitted still refuses 2026-07-01 onward"}
    return {"event_type": fc.AUTH_EVENT, "name": name, "event_id": "e", "payload": p, "payload_sha256": fc._hash(p)}


TODAY = date(2026, 11, 16)


def test_protected_rule_is_unchanged_for_forward_dates():
    with pytest.raises(protected.ProtectedWindow):
        protected.assert_permitted("MGC", date(2026, 11, 2), date(2026, 11, 16))


def test_no_authorization_refuses():
    with pytest.raises(fc.ForwardCollectionRefused, match="no forward-collection authorization"):
        fc.assert_collection_authorized("MGC", "massive", date(2026, 11, 2), TODAY, today=TODAY, rows=[])


def test_authorization_covers_forward_range_only():
    rows = [auth_row()]
    assert fc.assert_collection_authorized("mgc", "massive", date(2026, 11, 2), TODAY, today=TODAY, rows=rows)["name"] == "A1"
    with pytest.raises(fc.ForwardCollectionRefused, match="no forward-collection"):
        fc.assert_collection_authorized("MGC", "massive", date(2026, 11, 1), TODAY, today=TODAY, rows=rows)
    with pytest.raises(fc.ForwardCollectionRefused, match="no forward-collection"):
        fc.assert_collection_authorized("MGC", "databento", date(2026, 11, 2), TODAY, today=TODAY, rows=rows)
    with pytest.raises(fc.ForwardCollectionRefused, match="no forward-collection"):
        fc.assert_collection_authorized("GC", "massive", date(2026, 11, 2), TODAY, today=TODAY, rows=rows)
    with pytest.raises(fc.ForwardCollectionRefused, match="future"):
        fc.assert_collection_authorized("MGC", "massive", date(2026, 11, 2), date(2026, 11, 17), today=TODAY, rows=rows)


def test_sealed_holdout_can_never_be_opened():
    rows = [auth_row(first="2026-07-01")]
    with pytest.raises(fc.ForwardCollectionRefused, match="sealed window"):
        fc.assert_collection_authorized("MGC", "massive", date(2026, 10, 30), TODAY, today=TODAY, rows=rows)
    with pytest.raises(fc.ForwardCollectionRefused, match="sealed window"):
        fc.record_authorization(name="bad", instrument="MGC", source="massive", first_session="2026-10-15",
                                scope="x", owner_statement="x", authorized_on="2026-11-16")


def test_tampered_or_revoked_authorization_refuses():
    tampered = auth_row()
    tampered["payload"]["first_session"] = "2026-11-03"
    with pytest.raises(fc.ForwardCollectionRefused):
        fc.assert_collection_authorized("MGC", "massive", date(2026, 11, 3), TODAY, today=TODAY, rows=[tampered])
    revoked = [auth_row(), {"event_type": fc.REVOKE_EVENT, "payload": {"authorization": "A1"}}]
    with pytest.raises(fc.ForwardCollectionRefused):
        fc.assert_collection_authorized("MGC", "massive", date(2026, 11, 2), TODAY, today=TODAY, rows=revoked)


def test_collection_authorization_does_not_grant_research_access():
    with pytest.raises(fc.ForwardCollectionRefused, match="not authorized for research"):
        fc.assert_research_access("MGC", rows=[auth_row()])


def test_scheduled_gold_forward_route_never_uses_ungated_collectors():
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    sources = [root / "scripts/mac/arca_gold_forward_daily.sh", root / "scripts/mac/com.arca.gold-forward.plist"]
    sources += [p for p in (root / "scripts/mac").glob("*.plist")]
    for p in sources:
        text = p.read_text()
        assert not re.search(r"forward_journal\.py\s+collect|f1_delayed_replay\.py\s+(collect|daily)", text), p
    daily = (root / "scripts/mac/arca_gold_forward_daily.sh").read_text()
    assert "scripts/gold/forward_collect.py" in daily and "f1_delayed_replay.py replay" in daily


def test_gated_collector_checks_authorization_before_any_request():
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "scripts/gold/forward_collect.py").read_text()
    body = src[src.index("def collect()"):]
    assert body.index("assert_collection_authorized") < body.index("MassiveClient(key)") < body.index("client.get(")
    assert body.index("HARD_STOP_GIB") < body.index("client.get(")


def test_four_access_levels_are_separate():
    rows = [auth_row()]
    assert fc.assert_access("collection", "MGC", date(2026, 11, 2), TODAY, today=TODAY, rows=rows)["name"] == "A1"
    with pytest.raises(fc.ForwardCollectionRefused, match="not authorized for research"):
        fc.assert_access("research", "MGC", date(2026, 11, 2), TODAY, rows=rows)
    assert fc.assert_access("research", "MGC", date(2025, 1, 2), date(2025, 12, 31), rows=rows) is None
    with pytest.raises(fc.ForwardCollectionRefused, match="no validation_access_grant"):
        fc.assert_access("validation", "MGC", date(2026, 1, 2), date(2026, 6, 30), rows=rows)
    with pytest.raises(fc.ForwardCollectionRefused, match="overlaps sealed"):
        fc.assert_access("validation", "MGC", date(2026, 7, 1), date(2026, 7, 2), rows=rows)
    with pytest.raises(fc.ForwardCollectionRefused, match="never opened"):
        fc.assert_access("sealed", "MGC", date(2026, 7, 1), date(2026, 7, 2), rows=rows)
    grant = {"event_type": fc.VALIDATION_GRANT_EVENT, "payload": {"instrument": "MGC", "start": "2026-01-02", "end": "2026-06-30"}}
    assert fc.assert_access("validation", "MGC", date(2026, 1, 2), date(2026, 6, 30), rows=rows + [grant]) is grant


def test_forward_data_cannot_enter_development_backtests():
    """The development loader reads one hash-bound snapshot whose admission lists no forward session."""
    import csv
    import hashlib
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    snap = root / "data/futures/gold_mgc_v1/normalized/MGC_front_full_session_warmup_dev_v3.csv.gz"
    adm = root / "reports/futures/claude_research/gold_mgc_v1/admission_sessions_v3.csv"
    if not (snap.exists() and adm.exists()):
        pytest.skip("private gold data not present")
    assert hashlib.sha256(snap.read_bytes()).hexdigest().startswith("e829efbd")
    with adm.open() as h:
        sessions = [r.get("session") or next(iter(r.values())) for r in csv.DictReader(h)]
    assert sessions and max(sessions) < "2026-01-01"
    assert "forward" not in str(snap)
