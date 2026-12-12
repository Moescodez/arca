"""Backup guard (owner-approved 2026-12-10): 6-hour minimum gap, run lock. Synthetic files only."""
import importlib.util
import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
SPEC = importlib.util.spec_from_file_location("bk", Path(__file__).resolve().parents[1] / "scripts/backup_thesisforge.py")
bk = importlib.util.module_from_spec(SPEC); SPEC.loader.exec_module(bk)

def _gen(parent, hours_ago, verified=True):
    t = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    g = parent / (t.strftime('%Y%m%dT%H%M%SZ') + '-abcd1234'); g.mkdir(parents=True)
    if verified: (g / 'verification.json').write_text(json.dumps({'status': 'VERIFIED'}))

def test_recent_generation_refuses_without_force(tmp_path):
    root, parent = tmp_path / 'p', tmp_path / 'b'
    (root / 'src').mkdir(parents=True); (root / 'src/a.py').write_text('x=1\n'); _gen(parent, 1)
    try: bk.backup(root=root, parent=parent)
    except SystemExit as e: assert 'refused' in str(e) and '--force' in str(e)
    else: raise AssertionError
    assert len(list(parent.iterdir())) == 1
    bk.backup(root=root, parent=parent, force=True)
    assert len([g for g in parent.iterdir() if g.name[0] == '2']) == 2 and not (parent / '.backup_running.lock').exists()

def test_old_or_unverified_generation_does_not_block(tmp_path):
    root, parent = tmp_path / 'p', tmp_path / 'b'
    (root / 'src').mkdir(parents=True); (root / 'src/a.py').write_text('x=1\n'); _gen(parent, 0.5, verified=False); _gen(parent, 7)
    bk.backup(root=root, parent=parent)

def test_running_lock_refuses(tmp_path):
    root, parent = tmp_path / 'p', tmp_path / 'b'
    (root / 'src').mkdir(parents=True); (root / 'src/a.py').write_text('x=1\n'); parent.mkdir(); (parent / '.backup_running.lock').write_text('1')
    try: bk.backup(root=root, parent=parent)
    except SystemExit as e: assert 'another backup is running' in str(e)
    else: raise AssertionError
    assert [p.name for p in parent.iterdir()] == ['.backup_running.lock']
