"""Owner-authorized unattended native TradingView runs: the gate every unattended start must pass.

Authorization (owner, 2026-11-16, verbatim): "authorize unattended: G1 parity, max 3 runs/day, 08:00–20:00".
Recorded once in the canonical registry as `native_unattended_authorization` (TV-UNATTENDED-AUTH-v1). This module
enforces it; anything outside it refuses:
  - presets: TV-MGC-G1-PARITY-v1 only;
  - at most 3 unattended runs per local calendar day (counted from registered job folders marked unattended);
  - start only between 08:00 and 20:00 local time;
  - kill switch: the file STOP_TRADINGVIEW_UNATTENDED in the repository root stops every unattended start;
  - added safeguards: the Mac must have had no keyboard/mouse input for >= 5 minutes (the operator moves the real
    pointer), and the queue stops once its goal is met (one completed G1 run with the workspace restored), so the
    same engineering run is never repeated for nothing.
Unattended runs never answer prompts about the owner's own tabs and never ask for editor confirmation; those stop.

WITHDRAWN 2026-11-17 by the owner ("Withdraw TV-UNATTENDED-AUTH-v1. Preserve the working operator code."), because
TradingView's support pages say features are for manual use only. Recorded as `native_unattended_withdrawal`, which
makes `check` refuse every unattended start. The operator code is kept for owner-initiated, attended runs.
"""
from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime
from pathlib import Path

from src.research import experiment_registry as registry

ROOT = Path(__file__).resolve().parents[2]
EVENT = 'native_unattended_authorization'
NAME = 'TV-UNATTENDED-AUTH-v1'
KILL = ROOT/'STOP_TRADINGVIEW_UNATTENDED'
HOME = ROOT/'reports/futures/native_workflow'
SCOPE = {'presets': ['TV-MGC-G1-PARITY-v1'], 'max_runs_per_day': 3, 'window_local': ['08:00', '20:00'],
         'owner_statement': 'authorize unattended: G1 parity, max 3 runs/day, 08:00–20:00', 'authorized_on': '2026-11-16',
         'safeguards': ['kill file STOP_TRADINGVIEW_UNATTENDED', 'Mac idle >= 300 s before a start',
                        'stop once one run completed with the workspace restored', 'never answers prompts about owner tabs',
                        'never asks for editor confirmation', 'no deletion of account artifacts', 'no orders'],
         'recovery_in_scope': 'closing run-created tabs (Don\'t save on their own layouts) and a normal TradingView quit/reopen'}
MIN_IDLE_SECONDS = 300
WITHDRAWAL = 'native_unattended_withdrawal'
WITHDRAWAL_STATEMENT = 'Withdraw TV-UNATTENDED-AUTH-v1. Preserve the working operator code.'

# v2 (owner 2026-11-18): "i want to change that rule i want it to be able to test while im gone"; scope chosen by the
# owner the same day: engineering checks only, 6 runs/day, 08:00-20:00. The owner was told that TradingView's support
# pages say its features are for manual use only (the reason v1 was withdrawn) and chose to proceed.
NAME2 = 'TV-UNATTENDED-AUTH-v2'
SCOPE2 = {'preset_kind': 'engineering_verification', 'max_runs_per_day': 6, 'window_local': ['08:00', '20:00'],
          'owner_statement': 'i want to change that rule i want it to be able to test while im gone',
          'owner_choices': {'scope': 'Engineering checks only', 'limits': '6/day, 08:00-20:00'}, 'authorized_on': '2026-11-18',
          'terms_note': "Owner informed that TradingView support says features are for manual use only (v1's withdrawal reason) and chose to proceed",
          'excluded': ['research_trial presets', 'any preset computing trading outcomes', 'orders', 'deleting account artifacts'],
          'safeguards': SCOPE['safeguards'][:2] + ['a preset never runs again once it completed with the workspace restored',
                                                    'never answers prompts about owner tabs', 'never asks for editor confirmation',
                                                    'no deletion of account artifacts', 'no orders', 'daily cap counts all presets'],
          'queue': 'config/tradingview_unattended_queue.json (owner-listed preset IDs, first unmet runs)',
          'recovery_in_scope': SCOPE['recovery_in_scope']}


class UnattendedRefused(PermissionError):
    pass


def _hash(v) -> str:
    return hashlib.sha256(json.dumps(v, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def record_authorization() -> dict:
    existing = [r for r in registry.read_registry() if r.get('event_type') == EVENT and r.get('name') == NAME]
    if existing:
        if existing[0]['payload_sha256'] != _hash(SCOPE):
            raise RuntimeError(f'{NAME} already recorded with different content; use a new versioned name')
        return existing[0]
    registry.append_event({'event_id': _hash({'event': EVENT, 'name': NAME}), 'event_type': EVENT, 'name': NAME,
                           'recorded_at': datetime.now().astimezone().isoformat(), 'payload': SCOPE, 'payload_sha256': _hash(SCOPE),
                           'source': 'src/research/tradingview_unattended.py', 'broker_execution_enabled': False})
    return [r for r in registry.read_registry() if r.get('event_type') == EVENT and r.get('name') == NAME][0]


def record_authorization_v2(path=None) -> dict:
    """Append the v2 authorization. Only after the owner approves this exact payload (dry run on a copy first)."""
    old = registry.PATH
    if path is not None:
        registry.PATH = Path(path)
    try:
        existing = [r for r in registry.read_registry() if r.get('event_type') == EVENT and r.get('name') == NAME2]
        if existing:
            if existing[0]['payload_sha256'] != _hash(SCOPE2):
                raise RuntimeError(f'{NAME2} already recorded with different content; use a new versioned name')
            return existing[0]
        registry.append_event({'event_id': _hash({'event': EVENT, 'name': NAME2}), 'event_type': EVENT, 'name': NAME2,
                               'recorded_at': datetime.now().astimezone().isoformat(), 'payload': SCOPE2, 'payload_sha256': _hash(SCOPE2),
                               'source': 'src/research/tradingview_unattended.py', 'broker_execution_enabled': False})
        return [r for r in registry.read_registry() if r.get('event_type') == EVENT and r.get('name') == NAME2][0]
    finally:
        registry.PATH = old


def record_withdrawal() -> dict:
    rows = registry.read_registry()
    existing = [r for r in rows if r.get('event_type') == WITHDRAWAL and r.get('name') == NAME]
    if existing:
        return existing[0]
    payload = {'owner_statement': WITHDRAWAL_STATEMENT, 'withdrawn_on': '2026-11-17',
               'reason': 'TradingView support: features are for manual use only; no unattended GUI or MCP backtesting loops',
               'operator_code': 'preserved for owner-initiated, attended runs'}
    registry.append_event({'event_id': _hash({'event': WITHDRAWAL, 'name': NAME}), 'event_type': WITHDRAWAL, 'name': NAME,
                           'recorded_at': datetime.now().astimezone().isoformat(), 'payload': payload, 'payload_sha256': _hash(payload),
                           'source': 'src/research/tradingview_unattended.py', 'broker_execution_enabled': False})
    return [r for r in registry.read_registry() if r.get('event_type') == WITHDRAWAL and r.get('name') == NAME][0]


def idle_seconds() -> float | None:
    try:
        out = subprocess.run(['ioreg', '-c', 'IOHIDSystem'], capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            if 'HIDIdleTime' in line:
                return int(line.split('=')[-1].strip()) / 1e9
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return None


def unattended_jobs(preset: str | None, day: str | None = None) -> list[dict]:
    out = []
    for reg in HOME.glob('*/registration.json'):
        try:
            r = json.loads(reg.read_text())
        except ValueError:
            continue
        if (preset is None or r.get('preset') == preset) and r.get('unattended'):
            started = datetime.fromtimestamp(r.get('started_at', 0)).astimezone()
            if day is None or started.date().isoformat() == day:
                o = reg.parent/'outcome.json'
                out.append({'job': reg.parent.name, 'started': started.isoformat(),
                            'outcome': json.loads(o.read_text()) if o.exists() else None})
    return out


def goal_met(preset: str) -> str | None:
    """A completed run of this preset with the workspace restored (attended or not) ends the queue."""
    for reg in HOME.glob('*/registration.json'):
        try:
            r = json.loads(reg.read_text())
            o = json.loads((reg.parent/'outcome.json').read_text())
        except (OSError, ValueError):
            continue
        if r.get('preset') == preset and o.get('state') == 'completed' and o.get('restored') is True:
            return reg.parent.name
    return None


def check(preset: str, now: datetime | None = None, idle: float | None = -1, rows=None, require_idle: bool = True) -> dict:
    """Return the decision; raise UnattendedRefused with the reason if any condition fails."""
    now = now or datetime.now().astimezone()
    rows = registry.read_registry() if rows is None else rows
    v2 = [r for r in rows if r.get('event_type') == EVENT and r.get('name') == NAME2]
    if any(r.get('event_type') == WITHDRAWAL and r.get('name') == NAME2 for r in rows):
        raise UnattendedRefused(f'{NAME2} was withdrawn by the owner; unattended TradingView runs are not permitted')
    if v2:
        return _check_v2(preset, now, idle, v2[0], require_idle)
    if any(r.get('event_type') == WITHDRAWAL and r.get('name') == NAME for r in rows):
        raise UnattendedRefused(f'{NAME} was withdrawn by the owner on 2026-11-17; unattended TradingView runs are not permitted')
    auth = [r for r in rows if r.get('event_type') == EVENT and r.get('name') == NAME]
    if not auth or auth[0]['payload_sha256'] != _hash(auth[0]['payload']):
        raise UnattendedRefused('No valid native_unattended_authorization recorded')
    scope = auth[0]['payload']
    if KILL.exists():
        raise UnattendedRefused(f'Kill switch present: {KILL.name}')
    if preset not in scope['presets']:
        raise UnattendedRefused(f'{preset} is not in the authorized scope {scope["presets"]}')
    a, b = scope['window_local']
    if not a <= now.strftime('%H:%M') < b:
        raise UnattendedRefused(f'Outside the authorized window {a}-{b} (now {now.strftime("%H:%M")})')
    done = goal_met(preset)
    if done:
        raise UnattendedRefused(f'Goal met by run {done}; nothing to repeat')
    today = unattended_jobs(preset, now.date().isoformat())
    if len(today) >= scope['max_runs_per_day']:
        raise UnattendedRefused(f'Daily cap reached ({len(today)}/{scope["max_runs_per_day"]})')
    idle = idle_seconds() if idle == -1 else idle
    if require_idle and (idle is None or idle < MIN_IDLE_SECONDS):
        raise UnattendedRefused(f'Mac not idle long enough ({idle} s < {MIN_IDLE_SECONDS} s); the operator would move your pointer')
    return {'allowed': True, 'preset': preset, 'runs_today': len(today), 'idle_seconds': idle, 'idle_required': require_idle,
            'authorization': auth[0]['event_id']}


def _check_v2(preset: str, now: datetime, idle, auth: dict, require_idle: bool) -> dict:
    from src.research import tradingview_presets as tp
    if auth['payload_sha256'] != _hash(auth['payload']) or auth['payload'] != SCOPE2:
        raise UnattendedRefused(f'{NAME2} record does not match the code scope')
    scope = auth['payload']
    if KILL.exists():
        raise UnattendedRefused(f'Kill switch present: {KILL.name}')
    try:
        p = tp.get(preset)                      # source hash and protected windows re-verified
    except Exception as exc:
        raise UnattendedRefused(f'{preset} refused by the preset registry: {exc}')
    if p.kind != scope['preset_kind']:
        raise UnattendedRefused(f'{preset} is a {p.kind} preset; {NAME2} allows {scope["preset_kind"]} only')
    a, b = scope['window_local']
    if not a <= now.strftime('%H:%M') < b:
        raise UnattendedRefused(f'Outside the authorized window {a}-{b} (now {now.strftime("%H:%M")})')
    done = goal_met(preset)
    if done:
        raise UnattendedRefused(f'Goal met by run {done}; nothing to repeat')
    today = unattended_jobs(None, now.date().isoformat())
    if len(today) >= scope['max_runs_per_day']:
        raise UnattendedRefused(f'Daily cap reached ({len(today)}/{scope["max_runs_per_day"]}, all presets)')
    idle = idle_seconds() if idle == -1 else idle
    if require_idle and (idle is None or idle < MIN_IDLE_SECONDS):
        raise UnattendedRefused(f'Mac not idle long enough ({idle} s < {MIN_IDLE_SECONDS} s); the operator would move your pointer')
    return {'allowed': True, 'preset': preset, 'runs_today': len(today), 'idle_seconds': idle, 'idle_required': require_idle,
            'authorization': auth['event_id']}


QUEUE = ROOT/'config/tradingview_unattended_queue.json'


def next_queued(now: datetime | None = None) -> str | None:
    """First preset in the owner's queue whose goal is not met yet (read-only)."""
    if not QUEUE.exists():
        return None
    for pid in json.loads(QUEUE.read_text()).get('presets', []):
        if not goal_met(pid):
            return pid
    return None


def wait_for_start(preset: str, max_wait_s: int = 7200, poll_s: int = 15, out=print, require_idle: bool = True) -> dict:
    """Wait (read-only) until every gate condition holds. Non-idle refusals end the wait at once; being active only
    delays it. Gives up after max_wait_s, or when the time window closes."""
    import time
    end, last = time.monotonic() + max_wait_s, 0.0
    while True:
        try:
            return check(preset, require_idle=require_idle)
        except UnattendedRefused as exc:
            if 'not idle' not in str(exc):
                raise
            if time.monotonic() > end:
                raise UnattendedRefused(f'Gave up after {max_wait_s // 60} min: the Mac never stayed idle for {MIN_IDLE_SECONDS // 60} min')
            if time.monotonic() - last >= 60:
                idle = idle_seconds() or 0
                out(f'Waiting for {MIN_IDLE_SECONDS // 60} idle minutes before starting (idle now {int(idle)} s). '
                    f'Step away from the keyboard and mouse; it starts by itself.', flush=True)
                last = time.monotonic()
            time.sleep(poll_s)


def main(argv=None) -> int:
    import sys
    args = sys.argv[1:] if argv is None else argv
    # --now: the owner started this by hand (owner instruction 2026-11-16: run right away); the idle wait applies only
    # to scheduled starts with nobody at the keyboard.
    now = '--now' in args
    args = [a for a in args if a != '--now']
    if args[:1] == ['--next']:
        pid = next_queued()
        print(pid or '', flush=True)
        return 0 if pid else 4
    preset = args[0] if args else 'TV-MGC-G1-PARITY-v1'
    try:
        print(wait_for_start(preset, require_idle=not now), flush=True)
        return 0
    except UnattendedRefused as exc:
        print(f'Unattended start refused: {exc}. Nothing was touched.', flush=True)
        return 3


if __name__ == '__main__':
    raise SystemExit(main())
