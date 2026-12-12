import hashlib
from pathlib import Path

import pytest

from src.research import momvol_es_coverage_hook as H
from src.research import tradingview_presets as tp

ROOT = Path(__file__).resolve().parents[1]


def _row(n, s, bars=78, miss=0, nf=0, x=0, z=0, sl=2, atr=2.0, roll=0):
    sig = (f"CS|S={s}|B={bars}|G={miss}|F=570|L=955|Z={z}|X={x}|R={roll}|NF={nf}|A10={atr}|A12={atr}|AM={atr}"
           f"|SR=5|SL={sl}|SM=9|TM=0.8|TV=1.3|N={n}|E")
    return {"Trade number": str(n), "Type": "Entry long", "Signal": sig}


def _sessions():
    import datetime as dt
    d, out = dt.date(2011, 11, 21), []
    while d <= dt.date(2022, 10, 21):
        if d.weekday() < 5:
            out.append(d.strftime("%Y%m%d"))
        d += dt.timedelta(days=1)
    return out


def test_full_clean_export_is_ok(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "OUT", tmp_path)
    rows = [_row(i + 1, s, roll=i // 63) for i, s in enumerate(_sessions())]
    r = H.compare(rows)
    assert r["verdict"] == "COVERAGE_OK" and r["outcomes_computed"] is False
    w = r["windows"]["discovery"]
    assert w["trades_lower_bound_lockout"] == 2 * w["complete"]
    assert w["cost_r_base_median"] == pytest.approx((2 * 12.5 + 4.5) / (2 * 2.0 * 50), abs=1e-4)
    assert (tmp_path / "ES_COVERAGE.json").exists()


def test_late_start_missing_bars_and_malformed_bars_fail(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "OUT", tmp_path)
    ss = [s for s in _sessions() if s >= "20130101"]
    rows = [_row(i + 1, s, bars=70 if i % 5 == 0 else 78, miss=8 if i % 5 == 0 else 0, x=1 if i == 3 else 0) for i, s in enumerate(ss)]
    v = H.compare(rows)["verdict"]
    assert v.startswith("COVERAGE_INSUFFICIENT") and "first_session" in v and "malformed_bars" in v and "discovery_complete_share" in v


def test_sequence_gap_fails_integrity(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "OUT", tmp_path)
    rows = [_row(i + 1 + (i > 10), s) for i, s in enumerate(_sessions())]
    assert "integrity" in H.compare(rows)["verdict"]


def test_outcome_records_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "OUT", tmp_path)
    rows = [_row(1, "20111121"), {"Trade number": "2", "Type": "Entry long", "Signal": "LO|Q=1|O=BREAK|N=2|E"}]
    with pytest.raises(ValueError):
        H.compare(rows)


def test_preset_pinned_engineering_and_outside_protected_and_unattended():
    p = tp.PRESETS["TV-ES-MOMVOL-COVERAGE-5M-v1"]
    assert p.kind == "engineering_verification" and p.date_to < "2022-11-01"
    assert hashlib.sha256(p.source.read_bytes()).hexdigest() == p.source_sha256
    assert p.id not in (ROOT / "config/tradingview_unattended_queue.json").read_text()
    src = p.source.read_text()
    assert "strategy.entry" in src and "LO|" not in src and "high[" not in src        # no outcome records, no forward look
    assert "lookahead = barmerge.lookahead_off" in src and "lookahead_on" not in src
