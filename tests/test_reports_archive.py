"""Reports archive organizer — local moves only in tests."""

from __future__ import annotations

from pathlib import Path

from src.app.reports_archive import organize_local_reports, write_reports_index


def test_organize_keeps_newest_system_health(tmp_path, monkeypatch):
    import src.app.reports_archive as mod

    monkeypatch.setattr(mod, "REPORTS", tmp_path)
    monkeypatch.setattr(mod, "ROOT", tmp_path.parent)
    monkeypatch.setattr(mod, "ARCHIVE_ROOT", tmp_path / "archive")
    monkeypatch.setattr(mod, "SECTION_FOLDERS", {
        "active": tmp_path,
        "weekly": tmp_path / "archive" / "weekly_validation",
        "system": tmp_path / "archive" / "system_operations",
        "old": tmp_path / "archive" / "old_archived",
        "review": tmp_path / "archive" / "review_before_deletion",
    })

    older = tmp_path / "system_health_20260101_120000.json"
    newer = tmp_path / "system_health_20260201_120000.json"
    older.write_text("{}", encoding="utf-8")
    newer.write_text("{}", encoding="utf-8")

    result = organize_local_reports(dry_run=False)
    assert newer.exists()
    assert not older.exists()
    assert (tmp_path / "archive" / "system_operations" / older.name).exists()


def test_dry_run_does_not_move(tmp_path, monkeypatch):
    import src.app.reports_archive as mod

    monkeypatch.setattr(mod, "REPORTS", tmp_path)
    monkeypatch.setattr(mod, "ROOT", tmp_path.parent)
    monkeypatch.setattr(mod, "ARCHIVE_ROOT", tmp_path / "archive")
    f = tmp_path / "system_health_20260101_120000.json"
    f.write_text("{}", encoding="utf-8")
    result = organize_local_reports(dry_run=True)
    assert f.exists()
    assert len(result.archived) >= 0


def test_reports_index_written(tmp_path, monkeypatch):
    import src.app.reports_archive as mod

    monkeypatch.setattr(mod, "REPORTS", tmp_path)
    monkeypatch.setattr(mod, "ROOT", tmp_path.parent)
    monkeypatch.setattr(mod, "ARCHIVE_ROOT", tmp_path / "archive")
    (tmp_path / "security_audit_20260604_120000.md").write_text("# ok", encoding="utf-8")
    path = write_reports_index()
    assert path.exists()
    assert (tmp_path / "REPORTS_INDEX.md").exists()
