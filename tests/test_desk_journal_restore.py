import importlib.util
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from src.desk import journal as J

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 24, 15, 0, tzinfo=timezone.utc)
CALL = {"occ_symbol": "TQQQ261204C00080000"}


def _backup_module():
    spec = importlib.util.spec_from_file_location("backup_thesisforge_under_test", ROOT / "scripts/backup_thesisforge.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def add(path, price=0.20, text="t"):
    return J.plan(mode="PAPER", underlying="TQQQ", structure="long_call", contract=CALL, quantity=1, limit_price=price,
                  quote={"source": "MANUAL_OBSERVATION", "quote_time": NOW.isoformat(), "bid": price - 0.01, "ask": price},
                  thesis=text, now=NOW, path=path)


@pytest.fixture
def env(tmp_path):
    root, backups = tmp_path / "root", tmp_path / "backups"
    journal = root / J.REL
    return root, backups, journal


def take_backup(root, backups):
    return _backup_module().backup(root=root, parent=backups)


def files_under(p: Path):
    return sorted(x for x in p.rglob("*") if x.is_file())


def test_backup_script_includes_the_journal():
    assert J.REL in _backup_module().EXPLICIT


def test_backup_contains_verified_journal(env):
    root, backups, journal = env
    add(journal); add(journal, 0.3)
    gen = take_backup(root, backups)
    inv = json.loads((gen / "inventory.json").read_text())
    row = next(r for r in inv["files"] if r["source"] == J.REL)
    assert row["sha256"] == J.hashlib.sha256(journal.read_bytes()).hexdigest()
    assert J.verify(gen / "files" / J.REL, backups=backups)["status"] == "VERIFIED"
    assert J.latest_backup(backups)["generation"] == gen.name


def test_restore_missing_dry_run_then_apply(env):
    root, backups, journal = env
    add(journal); add(journal, 0.3)
    original = journal.read_bytes()
    gen = take_backup(root, backups)
    journal.rename(journal.with_name("moved-away"))           # simulate loss without deleting
    dry = J.restore(gen, path=journal, now=NOW)
    assert dry["action"] == "RESTORE_MISSING" and dry["applied"] is False and not journal.exists()
    done = J.restore(gen, path=journal, apply=True, now=NOW)
    assert done["applied"] and done["verified_after_restore"] == "VERIFIED" and journal.read_bytes() == original


def test_backup_prefix_means_nothing_to_restore(env):
    root, backups, journal = env
    add(journal)
    gen = take_backup(root, backups)
    add(journal, 0.3)
    out = J.restore(gen, path=journal, apply=True, now=NOW)
    assert out["action"] == "NOTHING_TO_RESTORE" and out["applied"] is False and len(J.read(journal)) == 2


def test_corrupt_journal_kept_and_restored(env):
    root, backups, journal = env
    add(journal); add(journal, 0.3)
    good = journal.read_bytes()
    gen = take_backup(root, backups)
    journal.write_bytes(good[:-40])                            # truncated mid-line
    before = len(files_under(journal.parent))
    out = J.restore(gen, path=journal, apply=True, now=NOW)
    assert out["action"] == "RESTORE_CORRUPT" and out["applied"] and journal.read_bytes() == good
    kept = Path(out["keeps_previous_file_as"])
    assert kept.exists() and kept.read_bytes() == good[:-40]
    assert len(files_under(journal.parent)) == before + 1      # nothing deleted


def test_current_missing_tail_restored_and_old_kept(env):
    root, backups, journal = env
    add(journal)
    early = journal.read_bytes()
    add(journal, 0.3)
    gen = take_backup(root, backups)
    journal.write_bytes(early)                                 # current is a strict prefix of the backup
    out = J.restore(gen, path=journal, apply=True, now=NOW)
    assert out["action"] == "RESTORE_MISSING_TAIL" and len(J.read(journal)) == 2
    assert Path(out["keeps_previous_file_as"]).read_bytes() == early


def test_divergence_refused_and_nothing_changed(env):
    root, backups, journal = env
    add(journal)
    early = journal.read_bytes()
    add(journal, 0.3, "branch a")
    gen = take_backup(root, backups)
    journal.write_bytes(early)
    add(journal, 0.25, "branch b")
    current = journal.read_bytes()
    out = J.restore(gen, path=journal, apply=True, now=NOW)
    assert out["action"] == "REFUSED_DIVERGED" and out["applied"] is False and journal.read_bytes() == current


def test_tampered_backup_refused(env):
    root, backups, journal = env
    add(journal)
    gen = take_backup(root, backups)
    copy = gen / "files" / J.REL
    copy.write_bytes(copy.read_bytes().replace(b"0.2", b"0.9"))
    with pytest.raises(J.JournalError, match="inventory hash"):
        J.restore(gen, path=journal, now=NOW)


def test_tampered_inventory_refused(env):
    root, backups, journal = env
    add(journal)
    gen = take_backup(root, backups)
    (gen / "inventory.sha256").write_text("0" * 64 + "\n")
    with pytest.raises(J.JournalError, match="inventory checksum"):
        J.restore(gen, path=journal, now=NOW)


def test_cli_dry_run_is_default(env, capsys):
    root, backups, journal = env
    add(journal)
    gen = take_backup(root, backups)
    shutil.move(str(journal), str(journal.with_name("away")))
    J.PATH, saved = journal, J.PATH
    try:
        assert J.main(["restore", "--from", str(gen)]) == 0
    finally:
        J.PATH = saved
    assert "dry run" in capsys.readouterr().out and not journal.exists()
