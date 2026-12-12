"""Structured retrieval pilot: deterministic comparison of a parsed situation against curated study cards.

Rule frozen in docs/research/study_cards/PILOT_PLAN_FROZEN.md section 3. Read-only; no registry access; not connected to any
decision path. A situation must first be parsed (by a separate agent) into the same fields; UNKNOWN is a value, never filled in.
"""
from __future__ import annotations

import re
from pathlib import Path

import yaml

UNKNOWN = 'UNKNOWN'
CURRENT_OK = {'CURRENT', 'CORRECTED'}
EVIDENCE_ROLES = {'strategy', 'validated_finding'}
MARKET_ALIASES = {'MNQ': 'NQ', 'NASDAQ': 'NQ', 'QQQ': 'NQ', 'MES': 'ES', 'SPY': 'ES', 'S&P': 'ES', 'M2K': 'RTY', 'IWM': 'RTY', 'RUSSELL': 'RTY',
                  'MGC': 'GOLD', 'GC': 'GOLD', 'XAUUSD': 'GOLD', 'XAU': 'GOLD', 'SI': 'SILVER', 'XAGUSD': 'SILVER', 'CL': 'CRUDE', 'WTI': 'CRUDE'}
HOLDING = {'same_session', 'overnight_next_session', 'multi_day', 'forward_live'}


def v(x):
    """Field value: cards store {value, source, needs_human_review}; parses may store plain values."""
    return x.get('value') if isinstance(x, dict) and 'value' in x else x


def unknown(x):
    x = v(x)
    return x is None or x == [] or (isinstance(x, str) and x.strip().upper() in ('UNKNOWN', '', 'NONE', 'N/A'))


def markets(x):
    x = v(x)
    if unknown(x):
        return None
    items = x if isinstance(x, (list, tuple, set)) else re.split(r'[,/ ]+', str(x))
    out = set()
    for m in items:
        m = str(v(m)).strip().upper()
        if m:
            out.add(MARKET_ALIASES.get(m, m))
    return out or None


def timeframes(x):
    """Set of bar sizes: minutes as ints, 'daily' for daily bars; None if unknown."""
    x = v(x)
    if unknown(x):
        return None
    items = x if isinstance(x, (list, tuple, set)) else re.split(r'[,/;]| and ', str(x))
    out = set()
    for t in items:
        t = str(v(t)).strip().lower()
        if re.search(r'daily|^1d$|^1440', t):
            out.add('daily')
        elif re.search(r'(\d+)\s*h', t) and not re.search(r'\d+\s*m', t):
            out.add(int(re.search(r'(\d+)', t).group(1)) * 60)
        elif re.search(r'\d+', t):
            out.add(int(re.search(r'(\d+)', t).group(1)))
    return out or None


def holding(x):
    x = v(x)
    if unknown(x):
        return None
    x = str(x).strip().lower()
    return x if x in HOLDING else None


def load(cards_path='docs/research/study_cards/PILOT_CARDS.yaml', root=None):
    p = Path(root or Path(__file__).resolve().parents[2]) / cards_path
    return yaml.safe_load(p.read_text())['cards']


def _detail_conflict(a, b):
    a, b = v(a), v(b)
    if not isinstance(a, dict) or not isinstance(b, dict):
        return None
    for k in set(a) & set(b):
        x, y = v(a[k]), v(b[k])
        if not unknown(x) and not unknown(y) and str(x).strip().lower() != str(y).strip().lower():
            return f"{k}: study {y} vs situation {x}"
    return None


def compare(parse, cards):
    """Tiered arms for a parsed situation. Returns {verdict, DIRECT, CONDITIONAL, RELATED, INVALIDATED, REQUIRES_REVIEW, NO_RESULT}."""
    mech = v(parse.get('mechanism'))
    tiers = {t: [] for t in ('DIRECT', 'CONDITIONAL', 'RELATED', 'INVALIDATED', 'REQUIRES_REVIEW', 'NO_RESULT')}
    if unknown(mech) or mech == 'other_unlisted':
        return {'verdict': 'NO_VERIFIED_MATCHING_PRECEDENT', 'reason': 'mechanism not identified', **tiers}
    pm, ph, pt = markets(parse.get('markets')), holding(parse.get('holding_period')), timeframes(parse.get('entry_timeframe'))
    for card in cards:
        cmech = v(card.get('mechanism'))
        cmechs = set(cmech) if isinstance(cmech, (list, tuple, set)) else {cmech}
        if mech not in cmechs and not any(v(a.get('arm_mechanism')) == mech for a in card.get('arms') or []):
            continue
        cm, ch, ct = markets(card.get('markets')), holding(card.get('holding_period')), timeframes(card.get('entry_timeframe'))
        for arm in card.get('arms') or []:
            am_ = v(arm.get('arm_mechanism'))                 # a mixed-mechanism card: each arm carries its own mechanism
            if (am_ and am_ != mech) or (not am_ and mech not in cmechs) or (not am_ and len(cmechs) > 1):
                continue
            am = markets(arm.get('markets')) or cm
            ah = holding(arm.get('holding_period')) or ch
            at = timeframes(arm.get('entry_timeframe')) or ct
            differ, unknowns = [], []
            for name, s, c, same in (('market', pm, am, lambda s, c: bool(s & c)), ('holding_period', ph, ah, lambda s, c: s == c),
                                     ('entry_timeframe', pt, at, lambda s, c: bool(s & c))):
                if s is None or c is None:
                    unknowns.append(f"{name} ({'situation' if s is None else 'study'} does not state it)")
                elif not same(s, c):
                    differ.append(f"{name}: study {sorted(c) if isinstance(c, set) else c} vs situation {sorted(s) if isinstance(s, set) else s}")
            dc = _detail_conflict(parse.get('mechanism_detail'), arm.get('mechanism_detail') or card.get('mechanism_detail'))
            if dc:
                differ.append(f"detail {dc}")
            role = str(v(arm.get('study_role')) or UNKNOWN).lower()
            validity = str(v(arm.get('result_validity')) or UNKNOWN).upper()
            item = {'card_id': v(card.get('card_id')), 'arm_id': v(arm.get('arm_id')), 'strategy_ids': v(arm.get('strategy_ids')),
                    'role': role, 'validity': validity, 'result': v(arm.get('result')), 'differs': differ, 'unknown': unknowns}
            if validity in ('INVALIDATED', 'SUPERSEDED'):
                tier = 'INVALIDATED'
            elif validity in ('REQUIRES_REVIEW', UNKNOWN):
                tier = 'REQUIRES_REVIEW'
            elif validity in ('NO_RESULT', 'WITHDRAWN'):
                tier = 'NO_RESULT'
            elif role not in EVIDENCE_ROLES:
                tier, item['note'] = 'RELATED', f"role {role}: not a strategy precedent"
            elif differ:
                tier = 'RELATED'
            elif unknowns:
                tier, item['note'] = 'CONDITIONAL', 'equivalent only if ' + '; '.join(unknowns)
            else:
                tier = 'DIRECT'
            tiers[tier].append(item)
    verdict = ('PRECEDENT_FOUND' if tiers['DIRECT'] else 'CONDITIONAL_PRECEDENT: missing information decides equivalence' if tiers['CONDITIONAL']
               else 'RELATED_ONLY: no equivalent precedent' if tiers['RELATED'] or tiers['INVALIDATED'] or tiers['REQUIRES_REVIEW'] or tiers['NO_RESULT']
               else 'NO_VERIFIED_MATCHING_PRECEDENT')
    return {'verdict': verdict, **tiers}
