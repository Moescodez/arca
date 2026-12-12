"""The backup must skip secret-bearing files and provider bars, and still verify."""
import importlib.util
import json
from pathlib import Path

SPEC = importlib.util.spec_from_file_location("backup_thesisforge", Path(__file__).parents[1] / "scripts/backup_thesisforge.py")
backup = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(backup)


def _write(root, relative, text):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_backup_excludes_secrets_and_bars_and_verifies(tmp_path):
    root, parent = tmp_path / "project", tmp_path / "backups"
    secret = "abc123SECRETvalue456"
    _write(root, ".env", f"MASSIVE_API_KEY={secret}\nDEBUG=true_not_a_secret_value\n")
    _write(root, "src/app.py", "print('ok')\n")
    _write(root, "reports/futures/study/result.json", "{}\n")
    _write(root, "reports/futures/prospective/daily_status.json", f'{{"issue":"apiKey={secret}"}}\n')
    _write(root, "data/futures/prospective/evidence.jsonl", "{}\n")
    _write(root, "data/futures/massive/manifests/dataset.json", "{}\n")
    _write(root, "data/futures/massive/normalized/ES_1min.csv", "bars\n")
    _write(root, "data/research/experiment_registry.jsonl", "{}\n")
    _write(root, "data/journal/validation_scores.jsonl", "{}\n")
    _write(root, "data/journal/validation_outcomes.jsonl", "{}\n")

    dest = backup.backup(root=root, parent=parent)
    inventory = json.loads((dest / "inventory.json").read_text())
    copied = {row["source"] for row in inventory["files"]}

    assert {"src/app.py", "reports/futures/study/result.json", "data/futures/prospective/evidence.jsonl",
            "data/futures/massive/manifests/dataset.json", "data/research/experiment_registry.jsonl",
            "data/journal/validation_scores.jsonl"} <= copied
    assert "data/futures/massive/normalized/ES_1min.csv" not in copied
    assert "data/journal/validation_outcomes.jsonl" not in copied   # derived prices stay local; only forecasts are kept
    assert ".env" not in copied
    assert inventory["skipped_secret_bearing"] == ["reports/futures/prospective/daily_status.json"]
    assert backup.verify(dest)["status"] == "VERIFIED"
    for path in dest.rglob("*"):
        if path.is_file():
            assert secret.encode() not in path.read_bytes()


def test_backup_refuses_before_writing_when_the_disk_would_fill(tmp_path, monkeypatch):
    root, parent = tmp_path / "project", tmp_path / "backups"
    _write(root, "src/app.py", "print('ok')\n")
    monkeypatch.setattr(backup, "MIN_FREE_AFTER", 10**18)          # no disk has this much: always refuses
    try:
        backup.backup(root=root, parent=parent)
    except SystemExit as exc:
        assert "refused" in str(exc) and "Nothing was written" in str(exc)
    else:
        raise AssertionError("the backup did not refuse")
    assert not parent.exists()                                      # nothing created


def test_historical_data_is_backed_up_but_quarantine_never_is(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("bk_q", Path(__file__).resolve().parents[1] / "scripts/backup_thesisforge.py")
    bk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bk)
    (tmp_path / "data/historical/cftc_cot/COT-GC/raw").mkdir(parents=True)
    (tmp_path / "data/historical/cftc_cot/COT-GC/raw/a.csv").write_text("x")
    (tmp_path / "data/historical/_quarantine/us_treasury").mkdir(parents=True)
    (tmp_path / "data/historical/_quarantine/us_treasury/h2.xml").write_text("protected")
    got = {p.relative_to(tmp_path).as_posix() for p in bk.files(tmp_path)}
    assert "data/historical/cftc_cot/COT-GC/raw/a.csv" in got and not any("_quarantine" in g for g in got)
