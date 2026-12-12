#!/usr/bin/env python3
"""Deterministic, read-only project inventory.

Records path/size/mtime/git state for every file, SHA-256 only for source-like
files outside data trees, and a static import graph from the active entry
points. Data and report files are stat'ed, never opened. Dynamic imports are not
resolved, so "unreached" means "requires investigation", not "dead".
"""
import argparse
import ast
import csv
import hashlib
import json
import os
from collections import Counter, defaultdict
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
NEVER_OPEN = ('data/', 'reports/', 'outputs/', 'logs/', '.cache/', '.venv/', '.git/')
SKIP_DIRS = {'.git', '.venv', '__pycache__', '.pytest_cache', 'node_modules'}
SOURCE_EXT = {'.py', '.pine', '.swift', '.sh', '.html', '.js', '.css', '.yaml', '.yml', '.toml', '.plist', '.command'}
SECRET_NAMES = {'.env', '.env.save'}
ENTRY_POINTS = ('main.py', 'src/webhook_server.py', 'src/app/auto_backtest.py')


def git_paths(*args):
    out = subprocess.run(['git', 'ls-files', '-z', *args], cwd=ROOT, capture_output=True, check=True).stdout
    return {p.decode() for p in out.split(b'\0') if p}


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def walk():
    for directory, dirs, names in os.walk(ROOT):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for name in sorted(names):
            yield Path(directory, name)


def module_name(rel):
    parts = rel[:-3].split('/')
    if parts[-1] == '__init__':
        parts = parts[:-1]
    return '.'.join(parts)


def imports_of(path, module):
    try:
        tree = ast.parse(path.read_text(encoding='utf-8', errors='replace'))
    except SyntaxError:
        return None
    package = module.split('.')[:-1] if path.name != '__init__.py' else module.split('.')
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                prefix = package[:len(package) - (node.level - 1)]
                base = '.'.join(prefix + ([base] if base else []))
            found.add(base)
            found.update(f'{base}.{a.name}' for a in node.names)
    return found


def build_graph(python_files):
    modules = {module_name(rel): rel for rel in python_files}
    graph = {}
    unparsable = []
    for module, rel in modules.items():
        found = imports_of(ROOT / rel, module)
        if found is None:
            unparsable.append(rel)
            continue
        graph[module] = {m for m in found if m in modules}
    return modules, graph, unparsable


def reachable(graph, roots):
    seen, stack = set(), list(roots)
    while stack:
        module = stack.pop()
        if module in seen or module not in graph:
            continue
        seen.add(module)
        stack.extend(graph[module])
        # importing a.b.c executes a and a.b
        parts = module.split('.')
        stack.extend('.'.join(parts[:i]) for i in range(1, len(parts)))
    return seen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', required=True, help='directory for the inventory files')
    out = Path(parser.parse_args().out).resolve()
    out.mkdir(parents=True, exist_ok=True)

    tracked = git_paths()
    untracked = git_paths('--others', '--exclude-standard')
    ignored = git_paths('--others', '--ignored', '--exclude-standard')
    modified = set(subprocess.run(['git', 'diff', '--name-only', '-z'], cwd=ROOT, capture_output=True, check=True).stdout.decode().split('\0'))

    rows, by_top = [], defaultdict(Counter)
    for path in walk():
        if path.is_symlink() or not path.is_file():
            continue
        rel = path.relative_to(ROOT).as_posix()
        stat = path.stat()
        state = ('modified' if rel in modified else 'tracked') if rel in tracked else 'untracked' if rel in untracked else 'ignored' if rel in ignored else 'unknown'
        hashable = path.suffix in SOURCE_EXT and not rel.startswith(NEVER_OPEN) and path.name not in SECRET_NAMES
        rows.append({'path': rel, 'bytes': stat.st_size, 'mtime': int(stat.st_mtime), 'git': state, 'sha256': sha(path) if hashable else ''})
        top = rel.split('/')[0] if '/' in rel else '(root)'
        by_top[top]['files'] += 1
        by_top[top]['bytes'] += stat.st_size
        by_top[top][state] += 1

    with (out / 'files.csv').open('w', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=['path', 'bytes', 'mtime', 'git', 'sha256'])
        writer.writeheader()
        writer.writerows(rows)

    active_py = [r['path'] for r in rows if r['path'].endswith('.py') and r['path'].split('/')[0] in ('main.py', 'src', 'configs', 'scripts', 'tests')]
    modules, graph, unparsable = build_graph(active_py)
    roots = [module_name(e) for e in ENTRY_POINTS]
    live = reachable(graph, roots)
    from_tests = reachable(graph, [m for m in modules if m.startswith('tests.')])
    src_modules = sorted(m for m in modules if m.startswith('src.'))

    hash_groups = defaultdict(list)
    for r in rows:
        if r['sha256'] and r['bytes'] > 0:
            hash_groups[r['sha256']].append(r['path'])
    duplicates = sorted((v for v in hash_groups.values() if len(v) > 1), key=lambda v: (-len(v), v[0]))
    names = defaultdict(list)
    for rel in active_py:
        if rel.startswith('src/') and not rel.endswith('__init__.py'):
            names[Path(rel).name].append(rel)
    same_name = {k: v for k, v in sorted(names.items()) if len(v) > 1}

    summary = {
        'totals': {'files': len(rows), 'bytes': sum(r['bytes'] for r in rows), **Counter(r['git'] for r in rows)},
        'by_top_level': {k: dict(v) for k, v in sorted(by_top.items(), key=lambda kv: -kv[1]['bytes'])},
        'import_graph': {
            'entry_points': list(ENTRY_POINTS),
            'src_modules': len(src_modules),
            'reached_from_entry_points': sum(m in live for m in src_modules),
            'only_reached_from_tests': sum(m in from_tests and m not in live for m in src_modules),
            'unreached': sum(m not in live and m not in from_tests for m in src_modules),
            'unparsable': unparsable,
        },
        'exact_duplicate_groups': len(duplicates),
        'same_basename_groups': len(same_name),
    }
    (out / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    (out / 'duplicates.json').write_text(json.dumps({'exact_hash': duplicates, 'same_basename_src': same_name}, indent=2) + '\n')
    (out / 'module_reachability.csv').write_text('module,path,status\n' + ''.join(
        f"{m},{modules[m]},{'entry_point' if m in live else 'tests_only' if m in from_tests else 'unreached'}\n" for m in src_modules))
    print(json.dumps(summary['totals'] | summary['import_graph'] | {'duplicate_groups': len(duplicates), 'same_name': len(same_name)}, indent=2))


if __name__ == '__main__':
    main()
