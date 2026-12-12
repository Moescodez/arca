#!/usr/bin/env python3
"""Isolated, additive backup of application/history and research evidence.

Does not traverse other projects or provider bar files: data/futures/massive
mixes partitions including the sealed holdout, so only its manifests are copied.
Files containing a live secret from .env are skipped and listed in the receipt.
Each generation is a new directory. Never deletes, mirrors or resets sources.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from datetime import datetime, timezone
import uuid

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIRS = ('src','configs','tests','static','docs','scripts','Launchers','tradingview')
EVIDENCE_DIRS = ('reports/futures','reports/research','reports/tradingview_packets','reports/paper','recovery','data/futures/prospective','data/futures/massive/manifests','data/historical')
EXPLICIT = ('data/research/experiment_registry.jsonl',
            'data/journal/validation_scores.jsonl',  # ThesisIQ forecast journal: forecasts only, no market bars
            'data/journal/arca_options_ideas.jsonl',  # ARCA OPTIONS idea journal: published ideas and gated quotes
            'data/journal/desk_journal.jsonl',  # Desk trade journal (owner-approved 2026-11-23): manual trades, no credentials
            'data/journal/cyborg_leader_v1.jsonl',  # CYBORG-LEADER-v1 journal (owner-approved 2026-12-06): manual trades and typed quotes, no market bars
            'data/research/sip_orb5_long_v1/v2/spend_ledger.json',  # SIP-ORB5-SLIPCENSUS-v2 spend ledger (owner-approved 2026-12-11): purchase receipts and file hashes, no market bars
            'data/journal/arca_desk_v1.jsonl',  # Arca 5-Agent Desk journal (owner-approved 2026-12-11): taken/skipped decisions and process tags, no market bars
            'data/journal/cyborg_leader_v1_paper.jsonl')  # CYBORG paper option journal (owner-approved 2026-12-07): typed quotes, no market bars. The tracker ledger (cyborg_paper_tracker_v1.jsonl) stays out: its levels come from Massive bars
SKIP = {'__pycache__','.pytest_cache','.venv','node_modules','.git','.DS_Store','_quarantine'}  # _quarantine: protected-window files, never copied
MIN_FREE_AFTER = 10*1024**3  # refuse a backup that would leave the destination disk with less than this free (was 2 GB)
MIN_HOURS_BETWEEN = 6        # refuse a new generation this soon after the last verified one, unless --force


def sha(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for b in iter(lambda:f.read(1024*1024),b''):h.update(b)
    return h.hexdigest()


def secret_values(root):
    values=set()
    for name in ('.env','.env.save'):
        path=Path(root)/name
        if not path.is_file():continue
        for line in path.read_text(errors='ignore').splitlines():
            key,_,value=line.partition('=')
            value=value.strip().strip('"\'')
            if any(word in key.upper() for word in ('KEY','TOKEN','SECRET','PASSWORD')) and len(value)>=12:values.add(value.encode())
    return values


def dump(path,data):
    with path.open('x') as f:json.dump(data,f,indent=2);f.write('\n')


def files(root):
    for directory in SOURCE_DIRS+EVIDENCE_DIRS:
        base=root/directory
        if not base.exists():continue
        for current,dirs,names in os.walk(base,followlinks=False):
            dirs[:]=sorted(d for d in dirs if d not in SKIP and not (Path(current)/d).is_symlink())
            for name in sorted(names):
                p=Path(current)/name
                if directory=='reports/futures/local_ai' and name in {'runtime.log','runtime-error.log','runtime_status.json'}:continue
                if name in SKIP or name.startswith('.env') or p.suffix in {'.key','.pem','.p12','.pfx'}:continue
                if p.is_file() and not p.is_symlink():yield p
    for p in sorted(root.iterdir()):
        if p.is_file() and p.suffix in {'.py','.md','.txt','.sh','.ini','.toml','.yaml','.yml'} and not p.name.startswith('.env'):
            yield p
    for name in EXPLICIT:
        p=root/name
        if p.is_file():yield p


def verify(destination):
    inventory=json.loads((destination/'inventory.json').read_text())
    digest=(destination/'inventory.sha256').read_text().strip()
    if sha(destination/'inventory.json')!=digest:raise ValueError('Inventory checksum mismatch')
    for row in inventory['files']:
        p=destination/row['path']
        if p.stat().st_size!=row['bytes'] or sha(p)!=row['sha256']:raise ValueError('Backup mismatch: '+row['path'])
    return {'status':'VERIFIED','files':len(inventory['files']),'bytes':sum(r['bytes'] for r in inventory['files']),
            'inventory_sha256':digest,'destination':str(destination.resolve())}


def space_check(root, parent, usage=shutil.disk_usage):
    """Refuse before writing anything if the copy (files plus the Git history packs) would fill the disk."""
    need=sum(p.stat().st_size for p in files(root))
    need+=sum(p.stat().st_size for p in (Path(root)/'.git/objects/pack').glob('*.pack'))
    target=Path(parent)
    while not target.exists():target=target.parent
    free=usage(target).free
    if free-need<MIN_FREE_AFTER:
        raise SystemExit(f'refused: the backup needs about {need/1024**3:.1f} GB and {target} has {free/1024**3:.1f} GB free; '
                         f'at least {MIN_FREE_AFTER/1024**3:.0f} GB must stay free. Move older generations to another disk '
                         'or pass --parent on an external volume. Nothing was written.')
    return {'need_bytes':need,'free_bytes':free}


def recent_check(parent, now=None):
    """Refuse a near-duplicate: a verified generation younger than MIN_HOURS_BETWEEN already exists."""
    now=now or datetime.now(timezone.utc)
    for g in sorted(Path(parent).glob('2???????T??????Z-*'),reverse=True):
        if not (g/'verification.json').exists():continue
        age=(now-datetime.strptime(g.name[:16],'%Y%m%dT%H%M%SZ').replace(tzinfo=timezone.utc)).total_seconds()/3600
        if age<MIN_HOURS_BETWEEN:
            raise SystemExit(f'refused: {g.name} was verified {age:.1f} h ago (minimum {MIN_HOURS_BETWEEN} h). '
                             'Pass --force for another generation. Nothing was written.')
        return


def backup(root=ROOT, parent=None, cloud=False, force=False):
    os.umask(0o077)
    parent=parent or Path.home()/'ThesisForge_Backups'
    lock=Path(parent)/'.backup_running.lock'
    if lock.exists():raise SystemExit(f'refused: another backup is running ({lock}); remove the lock only if none is. Nothing was written.')
    if not force and Path(parent).exists():recent_check(parent)
    space_check(root,parent)                      # all three checks run before anything is created
    Path(parent).mkdir(parents=True,exist_ok=True)
    try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    except FileExistsError:raise SystemExit(f'refused: another backup is running ({lock}). Nothing was written.')
    try:
        os.write(fd,str(os.getpid()).encode());os.close(fd)
        return _backup(root,parent,cloud)
    finally:lock.unlink(missing_ok=True)


def _backup(root, parent, cloud):
    dest=parent/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'-'+uuid.uuid4().hex[:8])
    dest.mkdir(parents=True,exist_ok=False)
    rows=[];secrets=secret_values(root);skipped=[]
    for source in files(root):
        rel=source.relative_to(root);target=dest/'files'/rel
        contents=source.read_bytes()
        if any(value in contents for value in secrets):
            skipped.append(str(rel));continue
        del contents
        target.parent.mkdir(parents=True,exist_ok=True)
        before=sha(source);shutil.copy2(source,target)
        if sha(target)!=before or sha(source)!=before:raise RuntimeError('Source changed during backup: '+str(rel))
        rows.append({'path':str(target.relative_to(dest)),'source':str(rel),'bytes':target.stat().st_size,'sha256':before})
    # Local Git history only; bundle failure never destroys the verified file copy.
    git_status='NOT_AVAILABLE';git_error=''
    if (root/'.git').exists():
        cmd=['git','-c','pack.threads=1','-c','pack.windowMemory=16m','-c','core.compression=1','-C',str(root)]
        try:
            r=subprocess.run(cmd+['bundle','create',str(dest/'history.bundle'),'--all'],capture_output=True,text=True,timeout=120)
            if r.returncode:raise RuntimeError(r.stderr)
            r=subprocess.run(cmd+['bundle','verify',str(dest/'history.bundle')],capture_output=True,text=True,timeout=30)
            if r.returncode:raise RuntimeError(r.stderr)
            git_status='VERIFIED_BUNDLE'
            rows.append({'path':'history.bundle','bytes':(dest/'history.bundle').stat().st_size,'sha256':sha(dest/'history.bundle')})
        except (RuntimeError,subprocess.TimeoutExpired) as exc:git_status='FAILED';git_error=str(exc)
    dump(dest/'inventory.json',{'source':str(root),'scope':'Application source, Git refs/history, reports/futures, recovery, prospective ledger, experiment registry, ThesisIQ forecast journal and provider manifests',
                               'excluded':'Provider bar files under data/futures/massive (mix partitions including the sealed holdout), other data trees, secrets, files containing a live secret, caches, symlinks, unrelated repositories. Originals remain untouched.',
                               'git_status':git_status,'git_error':git_error,'skipped_secret_bearing':skipped,'files':rows})
    (dest/'inventory.sha256').write_text(sha(dest/'inventory.json')+'\n')
    receipt=verify(dest);receipt['git_status']=git_status;receipt['cloud_upload_verified']=False;receipt['skipped_secret_bearing']=skipped
    if cloud:
        cloudroot=Path.home()/'Library/Mobile Documents/com~apple~CloudDocs'
        if cloudroot.is_dir():
            target=cloudroot/'ThesisForge_Isolated_Backups'/dest.name
            try:
                shutil.copytree(dest,target)
                receipt['icloud_local_copy']=verify(target)
            except OSError as exc:receipt['icloud_copy_error']=str(exc)
        else:receipt['icloud_copy_error']='iCloud Drive directory unavailable'
    dump(dest/'verification.json',receipt)
    print(json.dumps(receipt,indent=2))
    return dest


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--verify',type=Path);p.add_argument('--cloud',action='store_true');p.add_argument('--parent',type=Path);p.add_argument('--force',action='store_true');args=p.parse_args()
    if args.verify:print(json.dumps(verify(args.verify),indent=2))
    else:backup(parent=args.parent,cloud=args.cloud,force=args.force)
