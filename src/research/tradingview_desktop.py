"""Independent, bounded macOS TradingView adapter. No private TradingView APIs.

Only experimentally verified operations are enabled. Research mutations remain
blocked until AX selectors, copy isolation and restoration have been verified.
"""
from datetime import datetime, timezone
import fcntl
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import time
import uuid
from typing import Literal
from pydantic import BaseModel, ConfigDict

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / 'reports/futures/tradingview_desktop'
BRIDGE = Path.home() / 'Applications/ThesisForge TradingView Observer v3.app/Contents/MacOS/bridge'

MANIFEST = ROOT / 'recovery/bridge-identity-v3/candidate-manifest.json'

def verify_bridge():
    app = BRIDGE.parents[2]
    expected = json.loads(MANIFEST.read_text())
    actual = {str(p.relative_to(app)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in app.rglob('*') if p.is_file()}
    if actual != expected: raise ValueError('Observer v3 integrity mismatch; refusing execution')

class DesktopAction(BaseModel):
    model_config = ConfigDict(extra='forbid')
    action: Literal['status', 'open', 'observe', 'capture'] = 'status'


def invoke(action):
    action = DesktopAction(action=action).action
    if not BRIDGE.is_file():
        return {'error': 'Independent desktop helper is not installed', 'capabilities': [],
                'native_execution_connected': False}
    try:
        verify_bridge()
        if action == 'open':
            subprocess.run(['/usr/bin/open', '-a', '/Applications/TradingView.app'],
                           check=True, capture_output=True, timeout=5)
            return {'requested': 'open', 'verified': False}
        # LaunchServices establishes the authorized app as the responsible process.
        # Direct execution inherits the dashboard's TCC context instead.
        with tempfile.TemporaryDirectory(prefix='thesisforge-tv-') as directory:
            output = Path(directory) / 'response.json'
            errors = Path(directory) / 'stderr.txt'
            subprocess.run(['/usr/bin/open', '-n', '--stdout', str(output),
                            '--stderr', str(errors), str(BRIDGE.parents[2]),
                            '--args', action], capture_output=True, timeout=4, check=True)
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                if output.exists():
                    try:
                        value = json.loads(output.read_text())
                        # System menus include unrelated recent documents; exclude them.
                        nodes = value.get('nodes', [])
                        menu = next((i for i,n in enumerate(nodes) if n.get('AXRole') == 'AXMenuBar'), len(nodes))
                        if nodes: value['nodes'] = nodes[:menu]
                        return value
                    except ValueError: pass  # App may still be writing the single JSON reply.
                time.sleep(0.1)
            raise subprocess.TimeoutExpired('TradingView bridge', 12)
    except (subprocess.SubprocessError, ValueError) as exc:
        return {'error': f'Desktop helper failed: {type(exc).__name__}',
                'native_execution_connected': False, 'capabilities': []}


DEMO_HOME = ROOT / 'reports/futures/tradingview_desktop_demo'

def verified_demo():
    """Historical supervised evidence, never a live automation capability grant."""
    for path in sorted(DEMO_HOME.glob('*/receipt.json'), reverse=True):
        try:
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != path.with_suffix('.sha256').read_text().strip():
                continue
            demo = json.loads(raw)
            if demo.get('status') != 'verified_native_demo' or not demo.get('artifacts'):
                continue
            for artifact in demo['artifacts']:
                evidence = (ROOT / artifact['path']).resolve()
                if not evidence.is_relative_to(ROOT.resolve()) or hashlib.sha256(evidence.read_bytes()).hexdigest() != artifact['sha256']:
                    raise ValueError('Demo evidence integrity mismatch')
            return demo
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None


def status():
    result = invoke('status')
    result['research_actions'] = {'symbol': 'unverified', 'timeframe': 'unverified',
        'layout_copy_restore': 'unverified', 'pine_compile': 'unverified',
        'strategy_tester': 'unverified', 'native_export': 'unverified',
        'screenshots': 'verified_observer_v3'}
    result['supervised_demo'] = verified_demo()
    result['observer'] = 'Observer v3'
    result['chart'] = None
    result['timeframe'] = None
    result['active_task'] = None
    result['blocked_reason'] = ('Accessibility permission required' if not result.get('accessibility')
                                else 'Autonomous chart/Pine control is not connected; supervised evidence is reported separately')
    receipts = sorted(HOME.glob('*/receipt.json')) if HOME.exists() else []
    if receipts:
        path = receipts[-1]
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() == path.with_suffix('.sha256').read_text().strip():
            last = json.loads(raw)
            result['last_action'] = {k: last[k] for k in ('id', 'created_at', 'action', 'outcome')}
    return result


def execute(request: DesktopAction, actor='operator', model_decision=None):
    HOME.mkdir(parents=True, exist_ok=True)
    with (HOME / '.lock').open('a') as lock:
        try: fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError: raise ValueError('Desktop connector is busy')
        identity = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + uuid.uuid4().hex[:8]
        folder = HOME / identity
        folder.mkdir()
        # Persist intent before any UI action. Never retry a mutation blindly.
        registration = {'id': identity, 'action': request.action, 'actor': actor,
                        'created_at': datetime.now(timezone.utc).isoformat(),
                        'model_decision_unverified': model_decision,
                        'helper_sha256': hashlib.sha256(BRIDGE.read_bytes()).hexdigest() if BRIDGE.exists() else None}
        (folder / 'registration.json').write_text(json.dumps(registration, indent=2))
        result = invoke(request.action)
        if request.action == 'open' and not result.get('error'):
            result = invoke('observe')
        if 'captures' in result:
            import base64
            for index, capture in enumerate(result['captures']):
                raw_image = base64.b64decode(capture.pop('png_base64'), validate=True)
                image_path = folder / f'window-{index}.png'
                image_path.write_bytes(raw_image)
                capture['path'] = str(image_path)
                capture['sha256'] = hashlib.sha256(raw_image).hexdigest()
        if request.action == 'capture' and (not result.get('verified') or not result.get('captures')):
            result.setdefault('error', 'No verified TradingView window capture')
        outcome = 'blocked' if result.get('error') else 'observed'
        if request.action == 'open' and not result.get('running'):
            outcome = 'blocked'
        receipt = {**registration, 'outcome': outcome, 'observed': result,
                   'research_execution_performed': False, 'parity_established': False,
                   'workspace_modified': False}
        raw = (json.dumps(receipt, indent=2) + '\n').encode()
        (folder / 'receipt.json').write_bytes(raw)
        (folder / 'receipt.sha256').write_text(hashlib.sha256(raw).hexdigest() + '\n')
        return receipt


def ai_observe():
    """One bounded local-model tool choice; never starts a backtest or mutates a chart."""
    from src.ai.local_provider import generate
    schema = {'type': 'object', 'properties': {'action': {'type': 'string', 'enum': ['observe']}},
              'required': ['action'], 'additionalProperties': False}
    choice, stats = generate('Inspect the TradingView Desktop connection using the observe tool. '
                             'Do not claim a backtest was run.', schema, max_tokens=64)
    request = DesktopAction.model_validate(choice)
    if request.action != 'observe': raise ValueError('Model selected an unauthorized action')
    return execute(request, actor='local_ai', model_decision={'choice': choice, 'stats': stats})


def capture_path(identity, index):
    import re
    if not re.fullmatch(r'\d{8}T\d{6}-[a-f0-9]{8}', identity) or index not in range(4):
        raise ValueError('Unknown capture')
    folder=HOME/identity
    receipt=folder/'receipt.json'
    raw=receipt.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=receipt.with_suffix('.sha256').read_text().strip():
        raise ValueError('Receipt integrity mismatch')
    capture=json.loads(raw)['observed']['captures'][index]
    path=folder/f'window-{index}.png'
    if hashlib.sha256(path.read_bytes()).hexdigest()!=capture['sha256']:
        raise ValueError('Image integrity mismatch')
    return path
