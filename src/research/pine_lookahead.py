"""Look-ahead assessment for Pine strategies run natively in TradingView (v1, 2026-11-16).

TradingView shows "This strategy may use look-ahead bias, which can lead to unrealistically profitable results."
on strategies whose settings or calls can see data that was not available at decision time. ARCA never edits a
registered strategy to suppress the warning (the MNQ demo stays POTENTIALLY_CONTAMINATED). Instead:

1. static_check(source): new research strategies must pass before registration. It rejects the documented
   triggers: calc_on_order_fills=true; request.security(...) with lookahead_on unless the series is offset by [1];
   request.security without an explicit lookahead argument; timenow; varip; and other realtime-only state.
2. native_flag(report): reads the strategy report a native run saved and says whether TradingView raised the
   warning for that run.
3. assess(source, report): CLEAN only if the static check passes AND TradingView did not raise the warning.
   CLEAN removes the platform-warning block on analysis; it does not make a native result promotion evidence on
   its own (independent validation still applies).
"""
from __future__ import annotations

import re

WARNING_TEXT = 'This strategy may use look-ahead bias'
VERSION = 'pine-lookahead-v1'


def _strip_comments(src: str) -> str:
    out = []
    for line in src.splitlines():
        in_str, quote, i = False, '', 0
        while i < len(line):
            c = line[i]
            if in_str:
                if c == '\\':
                    i += 2
                    continue
                if c == quote:
                    in_str = False
            elif c in '"\'':
                in_str, quote = True, c
            elif line.startswith('//', i):
                line = line[:i]
                break
            i += 1
        out.append(line)
    return '\n'.join(out)


def _calls(src: str, name: str) -> list[str]:
    """Full argument text of every call to `name(` (balanced parentheses)."""
    found, start = [], 0
    while True:
        i = src.find(name + '(', start)
        if i < 0:
            return found
        depth, j = 0, i + len(name)
        while j < len(src):
            if src[j] == '(':
                depth += 1
            elif src[j] == ')':
                depth -= 1
                if depth == 0:
                    break
            j += 1
        found.append(src[i + len(name) + 1:j])
        start = j


def static_check(source: str) -> dict:
    src = _strip_comments(source)
    problems, notes = [], []
    for args in _calls(src, 'strategy'):
        if re.search(r'calc_on_order_fills\s*=\s*true', args):
            problems.append('calc_on_order_fills=true: fill recalculation can expose a bar\'s final OHLC (TradingView look-ahead trigger)')
        if re.search(r'calc_on_every_tick\s*=\s*true', args):
            notes.append('calc_on_every_tick=true only changes realtime behaviour; historical results unaffected')
    for args in _calls(src, 'request.security'):
        if 'lookahead_on' in args:
            # Only the documented safe form is allowed: a series offset by [1] with lookahead_on.
            if not re.search(r'\[\s*1\s*\]\s*,\s*lookahead\s*=\s*barmerge\.lookahead_on', args.replace('\n', ' ')):
                problems.append(f'request.security with lookahead_on and no [1] offset: {args.strip()[:120]}')
        elif 'lookahead' not in args:
            problems.append(f'request.security without an explicit lookahead argument: {args.strip()[:120]}')
    if 'request.security_lower_tf' in src:
        problems.append('request.security_lower_tf: intrabar values on historical bars differ from realtime')
    for token, why in (('timenow', 'timenow depends on when the script runs'), ('varip ', 'varip keeps realtime-only state'),
                       ('barstate.isrealtime', 'realtime-only branch')):
        if token in src:
            problems.append(why)
    # barstate.islast is allowed only for the receipt-only audit pattern (`if auditMode and barstate.islast`), which
    # places no orders and emits counts, never prices or outcomes.
    if any('barstate.islast' in line and not re.match(r'\s*if auditMode and barstate\.islast\s*$', line) for line in src.splitlines()):
        problems.append('last-bar branch repaints (barstate.islast outside the audit-only receipt)')
    return {'version': VERSION, 'clean': not problems, 'problems': problems, 'notes': notes}


def native_flag(report: dict | None) -> bool | None:
    """True if TradingView raised its look-ahead warning in a saved native report; None if no report."""
    if not report or 'nodes' not in report:
        return None
    return any(WARNING_TEXT in ' '.join(str(n.get(k) or '') for k in ('value', 'description', 'title')) for n in report['nodes'])


def assess(source: str, report: dict | None) -> dict:
    static = static_check(source)
    flagged = native_flag(report)
    if not static['clean']:
        status = 'POTENTIALLY_CONTAMINATED'
    elif flagged is None:
        status = 'STATIC_CLEAN_NATIVE_UNCHECKED'
    elif flagged:
        status = 'PLATFORM_FLAGGED_UNEXPLAINED'      # static check found nothing, TradingView still warned: investigate
    else:
        status = 'CLEAN'
    return {'version': VERSION, 'status': status, 'static': static, 'native_warning': flagged,
            'promotion_allowed_by_lookahead': status == 'CLEAN'}
