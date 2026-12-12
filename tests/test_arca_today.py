"""scripts/arca_today.py: read-only daily status. Synthetic files in tmp_path only; no market data."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from collections import namedtuple
from datetime import date
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("arca_today", Path(__file__).resolve().parents[1] / "scripts/arca_today.py")
AT = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(AT)
Usage = namedtuple("Usage", "total used free")
GB = 1024**3


def _write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


def _repo(tmp: Path, *, break_chain: bool = False, tamper_rule: bool = False) -> Path:
    root = tmp / "repo"
    cy = root / "reports/cyborg/leader_v1"
    _write(cy / "watchlist_2026-12-08.json", json.dumps({"for_session": "2026-12-08", "watchlist": [{"ticker": "OLD"}]}))
    _write(cy / "watchlist_2026-12-09.json", json.dumps({
        "for_session": "2026-12-09", "ranking_mode": "INTERIM_20D_WARMUP", "sessions_in_window": 26,
        "full_rule_first_list_for": "2027-02-04", "watchlist": [{"ticker": f"T{i}"} for i in range(12)]}))
    _write(cy / "paper_scorecard_2026-12-09.json", json.dumps({"tracker": {
        "status": "ON", "scored_through": "2026-12-08", "ledger": {"status": "VERIFIED", "events": 3},
        "report": {"groups": {"Clear names (headline)": {"entries": 8, "closed": 2, "mean_r": -0.6153}}}}}))
    rule = root / AT.TLT_RULE
    _write(rule, "rule v1\n")
    digest = hashlib.sha256(b"rule v1\n").hexdigest()
    _write(rule.with_suffix(".sha256"), ("0" * 64 if tamper_rule else digest) + "  FORWARD_VERDICT_RULE_v1.md\n")
    rows = [{"name": "A", "event_checksum": "c1", "previous_checksum": "0" * 64, "recorded_at": "2026-12-09T00:00:00"},
            {"name": AT.TLT_PAPER_EVENT, "event_checksum": "c2", "previous_checksum": "XX" if break_chain else "c1",
             "recorded_at": "2026-12-09T06:42:55", "payload": {"schedule_2027": [["2027-01-26", "2027-01-29"],
                                                                                  ["2027-02-23", "2027-02-26"]]}}]
    _write(root / "data/research/experiment_registry.jsonl", "\n".join(json.dumps(r) for r in rows) + "\n")
    _write(root / "reports/research/tlt_monthend/forward_paper/journal.csv", "month,leg\n")
    return root


def _backups(tmp: Path) -> Path:
    b = tmp / "backups"
    _write(b / "20261209T193959Z-aaaa/verification.json", json.dumps({"status": "VERIFIED", "bytes": 4 * GB}))
    (b / "20261210T062224Z-bbbb").mkdir(parents=True)          # in progress: no receipt yet
    (b / "_archive").mkdir()
    return b


def test_full_page(tmp_path):
    s = AT.build(_repo(tmp_path), _backups(tmp_path), date(2026, 12, 10), usage=lambda _: Usage(0, 0, 20 * GB))
    c, t, r, d = s["cyborg"], s["tlt_forward"], s["registry"], s["disk"]
    assert c["list_for"] == "2026-12-09" and c["top10"] == [f"T{i}" for i in range(10)]
    assert c["tracker"] == "ON" and c["clear_entries"] == 8 and c["clear_mean_r"] == -0.6153
    assert t == {"rule_v1": "PINNED_OK", "next_entry": "2027-01-26", "next_exit": "2027-01-29", "days_to_entry": 47,
                 "journal_rows": 0}
    assert r["rows"] == 2 and r["chain_links"] == "OK" and "_rows" not in r
    assert d["flag"] == "OK" and d["generations"] == 2
    assert d["latest_verified"] == {"name": "20261209T193959Z-aaaa", "status": "VERIFIED"}
    assert d["next_backup_gb"] == 4.0 and d["free_after_next_backup_gb"] == 16.0
    text = AT.render(s)
    assert "PINNED_OK" in text and "[OK]" in text and "DO NOT RUN" not in text


def test_schedule_rolls_after_exit(tmp_path):
    s = AT.build(_repo(tmp_path), _backups(tmp_path), date(2027, 1, 30), usage=lambda _: Usage(0, 0, 20 * GB))
    assert s["tlt_forward"]["next_entry"] == "2027-02-23" and s["tlt_forward"]["days_to_entry"] == 24


def test_flags_tamper_broken_chain_and_low_disk(tmp_path):
    s = AT.build(_repo(tmp_path, break_chain=True, tamper_rule=True), _backups(tmp_path), date(2026, 12, 10),
                 usage=lambda _: Usage(0, 0, 12 * GB))
    assert s["tlt_forward"]["rule_v1"] == "HASH_MISMATCH"
    assert s["registry"]["chain_links"].startswith("BROKEN")
    assert s["disk"]["flag"] == "LOW" and s["disk"]["free_after_next_backup_gb"] == 8.0
    assert "DO NOT RUN" in AT.render(s)
    assert AT.build(_repo(tmp_path / "x"), _backups(tmp_path / "x"), date(2026, 12, 10),
                    usage=lambda _: Usage(0, 0, 9 * GB))["disk"]["flag"] == "STOP"


def test_missing_inputs_do_not_crash(tmp_path):
    s = AT.build(tmp_path / "empty", tmp_path / "nobackups", date(2026, 12, 10), usage=lambda _: Usage(0, 0, 50 * GB))
    assert s["cyborg"] == {} and s["registry"] == {"status": "MISSING"} and s["tlt_forward"]["rule_v1"] == "MISSING"
    assert s["disk"]["generations"] == 0 and s["disk"]["latest_verified"] is None
    AT.render(s)
