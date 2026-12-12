"""Research index (M3, owner approved 2026-11-17): one machine-readable row per registered experiment.

Read-only over the experiment registry. Classification is by ordered, explicit rules on the strategy id and hypothesis
text (most specific families first); a registration no rule matches gets family None and is listed for owner review
rather than guessed. Plan: docs/research/ALPHA_RESEARCH_FACTORY_PLAN_2026-11-17.md (M3).
"""
from __future__ import annotations

import re

# (family, mechanism, regex over 'strategy_id | hypothesis' lowercased); first match wins
FAMILIES = [
    ('d1_trend_pullback_calendar', 'daily trend breakout, pullback within a daily trend, turn of month', r'd1 longer|d1 h5|h5 pullback|h4 trend|h6 tom'),
    ('overnight_gap', 'overnight inventory unwind or follow-through at the cash open', r'overnight gap|overnight inventory|overnight.{0,40}gap|gaps? (fade|follow|fill)|opening gaps?|\bgaps? (up|down|higher|lower)\b'),
    ('cross_market_nonconfirmation', 'a new extreme not confirmed by a related market', r'nonconfirmation|non confirmation|not confirm|unconfirmed|divergence between'),
    ('cross_asset_lead_lag', 'one asset leads another after a shock', r'dxy|lead lag|catches up|dollar index|lags? (behind )?the dollar'),
    ('chart_pattern_wedge', 'chart pattern with indicator condition', r'wedge|pattern indicator'),
    ('calendar_fomc', 'FOMC-cycle calendar effect', r'fomc'),
    ('calendar_turn_of_month', 'turn-of-the-month calendar effect', r'turn of (the )?month|month end|month start|end of (the )?month|first (trading )?days? of (the |each )?month|\btom\b|\bh6\b'),
    ('calendar_generic', 'other calendar or seasonal effects (broad)', r'calendar effect|seasonal|day of (the )?week effect|weekday effect|holiday effect'),
    ('trend_following_breakout', 'multi-day channel breakout / time-series momentum', r'channel breakout|trend following|time series momentum|donchian|turtle|trend breakouts?|\d+ day (channel |high |low )?breakouts?|\d+ day (highs?|lows?)|h4n\d\d|h4 '),
    ('round_number_rejection', 'fading the first rejected approach to a round number', r'round r\d|round number'),
    ('exit_design', 'exit rules on fixed entries (MFE capture, trailing, scaled stops)', r'stage1 exit|exits give|mfe capture|f1s exits|exit design'),
    ('forecast_model', 'point-in-time model forecasting direction', r'f1 direction|forecasts the'),
    ('feature_attribution', 'which causal features explain fixed-entry outcomes', r'feature attribution'),
    ('data_capability', 'what the held data can measure (order flow)', r'order flow capability'),
    ('trade_first_A_orb', 'trade-first batch A (opening-range retest)', r'(family|claude) [a-z]+ a\d( |$)'),
    ('trade_first_B_pullback', 'trade-first batch B (pullback reclaim, trailing exit)', r'(family|claude) [a-z]+ b\d( |$)'),
    ('prior_session_levels', 'reaction at prior-session or overnight levels (open, high, low, close)', r'(prior|previous|yesterday.?s?) (day|session|days|sessions).?s? (open|high|low|close|levels?|range)|(prior|previous) (day|session) (open|close) (and|or) (open|close|high|low)|yesterday.?s (open|high|low|close)|overnight (high|low)|pdoc|pdh|pdl|prior session open|session levels'),
    ('level_sweep_reclaim', 'prior-session level sweep, failed breakout or reclaim', r'(^|[^a-z])c1([^a-z0-9]|$)|mnq c1|sweep|reclaim|failed breakout|polarity|structure reclaim|previous session|prior (session|day).?s? (high|low)|stop run|liquidity grab|pdoc|level events'),
    ('opening_range_breakout', 'opening-range breakout, break-and-retest', r'\borb\d*\b|opening range|or retest|close breakout|break retest|^u[012] |confirmed breakout|confirmed or breakout|first (5|15|30|60) minutes?|first (half )?hour.?s? (range|high|low)|initial balance|opening drive|range of the first'),
    ('trend_pullback', 'intraday pullback within a higher-timeframe trend', r'trend pullback|pullbacks?|trend duration|\bdips?\b|dip buying|buy(ing)? the dip|retracement in (an )?(up|down)?trend'),
    ('ma_retest', 'moving-average retest', r'ema20|ema50'),
    ('vwap_reversion', 'reversion to VWAP after a stretch', r'vwap|volume weighted average'),
    ('intraday_momentum', 'late-day continuation of the day return', r'momentum|1515|imom|regime continuation|continuation on volatile|into the close|last (half )?hour|late (session|day)|end of (the )?day|closing (half )?hour|day.?s return'),
    ('gold_session', 'gold session-timing behaviour', r'gold session|session g\d|lbma|london|asia(n)? (session )?range|(^|[^a-z0-9])g\d([^a-z0-9]|$)'),
    ('volatility_magnitude', 'forecasting large moves or volatility regimes', r'explosive|magnitude| mag |quiet|compression|vcp|regime|move size|movement size|size of (the )?move|big moves?|large moves?|volatility forecast|expected range|straddle|stop bracket|oco'),
    ('candlestick_chart_pattern', 'candlestick or chart pattern', r'candle|harami|engulf|doji|census|chart|retracement|pattern|head and shoulders|triangle|flag|pennant|double (top|bottom)'),
    ('cross_sectional_rs', 'relative strength across sectors', r'sector|relative strength rotation|rotation'),
    ('target_filter_gate', 'filter refusing trades with unreachable targets', r'reachable target'),
    ('behaviour_survey', 'descriptive survey, generates no rule', r'survey|anatomy|info screen|signal info|precursor'),
    ('data_execution', 'data, fills, rolls, settlement, tester mechanics (broad unless the question is about data)', r'\broll(s|over|ed)?\b|parity|settlement|daily close|back ?adjust|slippage|\bfills?\b|tester|date range|symbol not auth|data feed|price mismatch|mismatch'),
    ('sizing_account', 'position sizing, funded-account rules (broad unless the question is about sizing)', r'topstep|funded|size up|sizing|contracts? per|risk per trade|overnight holds?|account rule'),
    # Added 2026-11-30 for registrations no family matched (VOLMAN_ES_W1_V2_1, QQQ-LEVEL-ATLAS-v1-4H/-W). Kept last and narrow
    # so every row that already had a family keeps it.
    ('volatility_managed_exposure', 'exposure scaled by inverse recent volatility', r'managed es|volatility managed|vol managed|sigma star'),
    ('support_resistance_levels', 'higher-timeframe support/resistance levels as the owner draws them', r'level atlas|support resistance levels'),
    # Added 2026-12-11 for the registrations of 2026-12-01..04 that no family matched (MNQ-QQQFLOW-SUPPORT-v1-H1/H2/H3/H5,
    # ARCA-LEVEL-BREAK-FORECAST-v1-P0-D2, PRE-EARN-DRIFT-v1-T1-ALL, ALPHA-SCAN-v2-AS03-NEWS8K-LONG). Kept last and narrow, as
    # on 2026-11-30, so every row that already had a family keeps it.
    ('orderflow_at_support', 'footprint order flow at a support touch: break versus rejection', r'footprint|support touch(es)?'),
    ('event_pre_earnings', 'pre-announcement drift into an expected earnings date', r'pre earn|expected earnings date'),
    ('event_8k_news_drift', 'post-filing drift after an abnormal reaction to a non-earnings 8-K', r'news8k|non earnings 8 k'),
]
KIND = [('forward_paper', r'tf paper'), ('engineering', r'recon|ladder|parity|crosscheck|reproduc|native .*repair|execution sensitivity|order sema|order flow capability'),
        ('sizing', r'sizing|fixed q\d|resize'), ('descriptive', r'descriptive|survey|anatomy|screen|stage1|generates hypotheses|tests none')]
MARKETS = [('NQ', r'(^|[^a-z])m?nq|nasdaq|qqq'), ('CRUDE', r'crude|\bwti\b|\bcl1|\bcrude oil'), ('ES', r'(^|[^a-z])m?es([^a-z]|$)|spy|s&p|s and p'), ('RTY', r'rty|m2k|iwm|russell'),
           ('GOLD', r'gold|xau|mgc|(^|[^a-z])gc'), ('SILVER', r'xag'), ('EQUITIES', r'nvda|jpm|smh|amd|soxl|soxs|nyse|sector|equity')]
CLOSED = re.compile(r'reject|not_|no_|fail|insufficient|superseded|closed|comparator|direction_skill_not|proxy_not|no_promotion|zero_trades|blocked')


def norm(text):
    """Lower-case; hyphens, underscores, slashes and colons become spaces; whitespace collapsed."""
    return ' '.join(re.sub(r'[-_/:|]+', ' ', str(text).lower()).split())


def _first(rules, text):
    for name, *rest in rules:
        if re.search(rest[-1], text):
            return name
    return None


def _all(rules, text):
    return [name for name, *rest in rules if re.search(rest[-1], text)]


def classify(reg):
    sid = str(reg.get('strategy_id', ''))
    text = norm(sid + ' | ' + str(reg.get('hypothesis', '')))
    inst = norm(str(reg.get('instrument', '')) + ' ' + sid)
    tf = str(reg.get('timeframe', '')).lower()
    fam = _first(FAMILIES, text)
    families = _all(FAMILIES, text)          # every family the text names: a multi-trial registration gets one tag per trial type
    kind = _first(KIND, text) or 'trial'
    horizon = 'forward' if kind == 'forward_paper' else 'daily' if re.match(r'^(1d|1 day|daily)', tf) or tf.startswith('1d ') else 'intraday'
    markets = sorted({m for m, rx in MARKETS if re.search(rx, inst)})
    return {'family': fam, 'families': families, 'mechanism': next((m for f, m, _ in FAMILIES if f == fam), None), 'kind': kind, 'horizon': horizon, 'markets': markets}


# ---------------------------------------------------------------- evidence validity (memory v3)
# Every result is an evidence object (experiment_id, result_sha256). Validity, strongest link first:
#   exact hash:  experiment_outcome_correction.superseded_result_sha256, experiment_defect_notice.result_sha256
#   disposition: experiment_disposition status SUPERSEDED_*
#   exact name:  research_decision named '<strategy_id>-SUPERSEDED|WITHDRAWN|...-n' (applies to results recorded before it)
#   text only:   research_decision whose payload names the strategy_id (not as the replacement), integrity_limitation,
#                look-ahead experiment_correction -> REQUIRES_REVIEW, never a guessed state
# A decision never touches results recorded after it (e.g. a crashed attempt followed by a valid rerun).
VALIDITY = ('CURRENT', 'CORRECTED', 'NO_RESULT', 'WITHDRAWN', 'REQUIRES_REVIEW', 'INVALIDATED', 'SUPERSEDED')
NOT_CURRENT = {'INVALIDATED', 'SUPERSEDED', 'REQUIRES_REVIEW'}
DECISION_KIND = [('SUPERSEDED', r'SUPERSEDED'), ('WITHDRAWN', r'WITHDRAWN'), ('INVALIDATED', r'TECHNICAL-FAILURE(?!.*CORRECTION)|DEFECT|INVALID'),
                 ('REQUIRES_REVIEW', r'LOOKAHEAD|LOOK-AHEAD')]
# Owner-documented validity rules that the registry does not yet record per study. Each names its source; each yields
# REQUIRES_REVIEW (never a guessed INVALIDATED), and only for registrations the rule identifies exactly.
DOCUMENTED_RULES = [
    {'name': 'FROZEN-CONTROLLER-15M-SIGNALS', 'source': 'CLAUDE.md (Daily workflow 3); docs/TAKEOVER_CHECKPOINT.md',
     'reason': 'Arca controller frozen signals omit the 10:00 15-minute bar; its 15-minute results are not to be read as correct',
     'match': lambda r: str(r.get('source')) == 'arca_controller' and str(((r.get('parameters') or {}).get('request') or {}).get('timeframe')) == '15'},
]
REPLACEMENT_KEYS = ('by', 'superseded_by', 'replacement', 'replaced_by', 'successor')


def _decision_links(rows, sids):
    """[(kind, strength, strategy_id, recorded_at, name)] for invalidating research_decision events."""
    import json
    out = []
    for pos, e in enumerate(rows):
        if e.get('event_type') != 'research_decision':
            continue
        name = str(e.get('name') or '')
        kind = next((k for k, rx in DECISION_KIND if re.search(rx, name, re.I)), None)
        if not kind:
            continue
        pay = e.get('payload') if isinstance(e.get('payload'), dict) else {}
        repl = json.dumps([pay.get(k) for k in REPLACEMENT_KEYS], default=str)
        text = json.dumps({k: v for k, v in pay.items() if k not in REPLACEMENT_KEYS}, default=str)
        listed = json.dumps(pay.get('superseded') or pay.get('applies_to_ids') or [], default=str)
        base = re.sub(r'-(SUPERSEDED|WITHDRAWN|TECHNICAL-FAILURE|METHOD-DEFECT|DEFECT|INVALID|[A-Z-]*LOOKAHEAD)[A-Z0-9-]*$', '', name)
        for sid in sids:
            bounded = r'(?<![A-Za-z0-9_-])' + re.escape(sid) + r'(?![A-Za-z0-9_-])'
            if re.match(re.escape(sid) + r'-[A-Z]', name) or (re.search(bounded, listed) and sid not in repl):
                out.append((kind, 'exact', sid, pos, name))
            elif base != name and sid.startswith(base + '-'):
                out.append(('REQUIRES_REVIEW' if kind != 'WITHDRAWN' else 'WITHDRAWN', 'family', sid, pos, name))
            elif re.search(r'(?<![A-Za-z0-9_-])' + re.escape(sid) + r'(?![A-Za-z0-9_-])', text) and sid not in repl:
                out.append(('REQUIRES_REVIEW' if kind != 'WITHDRAWN' else 'WITHDRAWN', 'text', sid, pos, name))
    return out


def evidence_validity(rows):
    """experiment_id -> {validity, reason, current_result, results: [{result_sha256, recorded_at, status, validity, by}], history}."""
    regs = [(pos, r) for pos, r in enumerate(rows) if r.get('event_type') == 'experiment_registration']
    sids = {r.get('strategy_id') for _, r in regs if r.get('strategy_id')}
    res, hist = {}, {}
    hash_bad = {}                                   # sha -> (validity, by)
    defect_eid = {}                                 # experiment_id -> [(recorded_at, reason)] for notices whose hash names no outcome
    for pos, e in enumerate(rows):
        t, eid = e.get('event_type'), e.get('experiment_id')
        if t == 'experiment_outcome' and eid:
            res.setdefault(eid, []).append({'result_sha256': e.get('result_sha256'), 'recorded_at': e.get('recorded_at'), 'pos': pos, 'status': e.get('status') or
                                            ((e.get('outcome') or {}).get('status') if isinstance(e.get('outcome'), dict) else None)})
        elif t == 'experiment_outcome_correction':
            hash_bad[e.get('superseded_result_sha256')] = ('SUPERSEDED', f"outcome correction {e.get('status')}; replacement {str(e.get('replacement_result_sha256'))[:12]}")
            hist.setdefault(eid, []).append(f"correction {e.get('status')}: {str(e.get('reason'))[:120]}")
        elif t == 'experiment_defect_notice':
            hash_bad[e.get('result_sha256')] = ('INVALIDATED', f"defect notice {e.get('status')}: {str(e.get('reason'))[:120]}")
            defect_eid.setdefault(eid, []).append((pos, f"defect notice {e.get('status')}: {str(e.get('reason'))[:120]}"))
            hist.setdefault(eid, []).append(f"defect notice {e.get('status')}")
    # results recorded as research_decision events: '<strategy_id>-RESULT-n' (exact) or '<family>-STAGE-X-GATE-n' / '-DISPOSITION-n' /
    # '-RESULT-n' covering registrations '<family>-...' (family level). They count as results, ordered by chain position.
    sid_eids = {}
    for _, r in regs:
        sid_eids.setdefault(r.get('strategy_id'), []).append(r['experiment_id'])
    for pos, e in enumerate(rows):
        if e.get('event_type') != 'research_decision':
            continue
        name = str(e.get('name') or '')
        m = re.match(r'^(.*?)-(RESULT|DISPOSITION|STAGE-[A-Z]-GATE|GATE)-\d+$', name)
        if not m:
            continue
        base, pay = m.group(1), (e.get('payload') if isinstance(e.get('payload'), dict) else {})
        status = pay.get('verdict') or pay.get('status') or pay.get('disposition') or f"{m.group(2)} recorded"
        targets = sid_eids.get(base, []) or [eid for sid, eids in sid_eids.items() if sid and sid.startswith(base + '-') for eid in eids]
        for eid in targets:
            res.setdefault(eid, []).append({'result_sha256': pay.get('file_sha256') or pay.get('result_sha256') or f"decision:{name}",
                                            'recorded_at': e.get('recorded_at'), 'pos': pos, 'status': str(status)[:80],
                                            'recorded_as': f"research_decision {name}" + ('' if base in sid_eids else ' (family level)')})
    review = {}                                     # strategy_id -> reasons (whole-study limitations)
    for e in rows:
        t, sid = e.get('event_type'), e.get('strategy_id')
        if t == 'integrity_limitation' and sid in sids:
            review.setdefault(sid, []).append(f"integrity limitation {e.get('name')}: {e.get('effect')}")
        elif t == 'experiment_correction' and sid in sids and re.search(r'look.?ahead', str(e.get('correction')), re.I) and 'UNKNOWN' in str(e.get('correction')):
            review.setdefault(sid, []).append(f"look-ahead status unknown: {str(e.get('correction'))[:100]}")
    links = _decision_links(rows, sids)
    disp = {}
    for e in rows:
        if e.get('event_type') == 'experiment_disposition' and e.get('experiment_id'):
            disp[e['experiment_id']] = e
    out = {}
    for reg_pos, r in regs:
        eid, sid = r['experiment_id'], r.get('strategy_id')
        results = []
        for o in res.get(eid, []):
            v, by = hash_bad.get(o['result_sha256'], ('CURRENT', None))
            results.append({**o, 'validity': v, 'by': by})
        for at, why in defect_eid.get(eid, []):
            for o in results:
                if o['validity'] == 'CURRENT' and o['pos'] < at:
                    o['validity'], o['by'] = 'INVALIDATED', why
        notes, state, reason = list(hist.get(eid, [])), None, None
        for kind, strength, lsid, at, name in links:
            if lsid != sid:
                continue
            if reg_pos > at:
                continue                             # registered after the decision (chain order): a later version, not affected
            affected = [o for o in results if o['validity'] == 'CURRENT' and o['pos'] < at]
            later = [o for o in results if o['validity'] == 'CURRENT' and o['pos'] > at]
            notes.append(f"{name} ({strength} link, {kind})")
            if later and not affected:
                continue                             # decision predates the valid result
            for o in affected:
                o['validity'], o['by'] = (kind if strength == 'exact' else 'REQUIRES_REVIEW'), name
            if not results and ((kind in ('WITHDRAWN', 'SUPERSEDED', 'INVALIDATED') and strength == 'exact') or kind == 'WITHDRAWN'):
                state, reason = kind, name
        for rule in DOCUMENTED_RULES:
            if rule['match'](r):
                notes.append(f"documented rule {rule['name']} ({rule['source']})")
                if not state:
                    state, reason = 'REQUIRES_REVIEW', f"{rule['name']}: {rule['reason']} [{rule['source']}]"
        d = disp.get(eid)
        cur = [o for o in results if o['validity'] == 'CURRENT']
        bad = [o for o in results if o['validity'] in ('INVALIDATED', 'SUPERSEDED')]
        rev = [o for o in results if o['validity'] == 'REQUIRES_REVIEW']
        if d is not None and str(d.get('status', '')).upper().startswith('SUPERSEDED'):
            state, reason = 'SUPERSEDED', f"disposition {d.get('status')}: {str(d.get('reason'))[:120]}"
        elif state:
            pass
        elif results and not cur and bad and not rev:
            state, reason = bad[-1]['validity'], bad[-1]['by']
        elif rev and not cur:
            state, reason = 'REQUIRES_REVIEW', rev[-1]['by']
        elif sid in review:
            state, reason = 'REQUIRES_REVIEW', review[sid][0]
        elif cur and (bad or rev):
            state, reason = 'CORRECTED', f"{len(bad) + len(rev)} earlier result(s) not current; current result {str(cur[-1]['result_sha256'])[:12]}"
        elif cur or d is not None:
            state = 'CURRENT'
        else:
            state = 'NO_RESULT'
        out[eid] = {'validity': state, 'validity_reason': reason, 'current_result': cur[-1]['result_sha256'] if cur else None,
                    'results': results, 'history': notes + review.get(sid, [])}
    return out


def build(rows):
    """Status = the latest disposition, else the latest outcome that is still valid. A correction never becomes the study's
    status. Each row carries its evidence validity (see evidence_validity) and the full result history."""
    regs = [r for r in rows if r.get('event_type') == 'experiment_registration']
    val = evidence_validity(rows)
    bad = {o['result_sha256'] for v in val.values() for o in v['results'] if o['validity'] in ('INVALIDATED', 'SUPERSEDED')}
    latest, corrections = {}, {}
    for r in rows:
        eid = r.get('experiment_id')
        if not eid:
            continue
        t = r.get('event_type')
        if t == 'experiment_outcome_correction':
            corrections.setdefault(eid, []).append({'status': r.get('status'), 'superseded_result_sha256': r.get('superseded_result_sha256'),
                                                    'replacement_result_sha256': r.get('replacement_result_sha256'), 'reason': str(r.get('reason', ''))[:200]})
        elif t == 'experiment_disposition' or (t == 'experiment_outcome' and r.get('result_sha256') not in bad):
            prev = latest.get(eid)
            if t == 'experiment_disposition' or prev is None or prev[0] != 'experiment_disposition':
                latest[eid] = (t, r.get('status'), r.get('recorded_at'))
    out = []
    for r in regs:
        c = classify(r)
        ev = latest.get(r['experiment_id'])
        v = val[r['experiment_id']]
        dec = [o for o in v['results'] if o.get('recorded_as') and o['validity'] in ('CURRENT', 'REQUIRES_REVIEW')]
        if dec and (ev is None or ev[1] is None or ev[0] == 'experiment_outcome'):     # a recorded verdict outranks a raw outcome status
            ev = ('research_decision', dec[-1]['status'], dec[-1]['recorded_at'])
        status = ev[1] if ev else None
        cor = corrections.get(r['experiment_id'], [])
        out.append({'experiment_id': r['experiment_id'], 'strategy_id': r.get('strategy_id'), 'registered_at': r.get('experiment_timestamp') or r.get('recorded_at'),
                    **c, 'instrument': r.get('instrument'), 'timeframe': r.get('timeframe'), 'partition': r.get('dataset_partition'),
                    'latest_status': status, 'latest_event': ev[0] if ev else None,
                    'corrections': cor, 'original_analysis_superseded': bool(cor),
                    'validity': v['validity'], 'validity_reason': v['validity_reason'], 'current_result': v['current_result'],
                    'evidence_history': v['history'], 'results': v['results'],
                    'status_note': (f"{v['validity']}: {v['validity_reason']}" if v['validity'] != 'CURRENT' and v['validity_reason'] else None),
                    'counted_trials': int((r.get('parameters') or {}).get('trials')) if str((r.get('parameters') or {}).get('trials', '')).isdigit() else 1,
                    'closed': bool(status and CLOSED.search(status.lower())) or (ev is not None and c['kind'] != 'forward_paper' and ev[0] == 'experiment_disposition'),
                    'source': r.get('source'), 'hypothesis': str(r.get('hypothesis', ''))[:300]})
    return out


def _ts(x):
    from datetime import datetime, timezone
    try:
        d = datetime.fromisoformat(str(x).replace('Z', '+00:00'))
    except ValueError:
        return None          # unknown registration time: never excluded by a cutoff
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _blob(row):
    return (' '.join(str(row.get(k) or '') for k in ('family', 'mechanism', 'kind', 'horizon', 'strategy_id', 'hypothesis', 'instrument', 'timeframe',
                                                      'observation', 'context', 'applies_when'))
            + ' ' + ' '.join(row.get('families') or []) + ' ' + ' '.join(row.get('markets') or [])).lower()


def search(index, terms, *, before=None):
    """Rows whose classification or text contains every term (case-insensitive); optionally registered before a date."""
    terms = [w.lower() for t in terms for w in str(t).split()]      # a quoted phrase is split into words
    cutoff = _ts(before) if before else None
    hits = []
    for row in index:
        t = _ts(row.get('registered_at'))
        if cutoff is not None and t is not None and t >= cutoff:
            continue
        blob = _blob(row)
        if all(t in blob for t in terms):
            hits.append(row)
    return hits


def family_summary(rows):
    s = {}
    for r in rows:
        f = s.setdefault(r['family'] or 'UNCLASSIFIED', {'registrations': 0, 'trials': 0, 'closed': 0, 'markets': set(), 'horizons': set()})
        f['registrations'] += 1
        f['trials'] += r['kind'] == 'trial'
        f['closed'] += r['closed']
        f['markets'] |= set(r['markets'])
        f['horizons'].add(r['horizon'])
    return {k: {**v, 'markets': sorted(v['markets']), 'horizons': sorted(v['horizons'])} for k, v in sorted(s.items(), key=lambda kv: -kv[1]['registrations'])}


STOP = set('the a an and or of to in on for with by at from is are was were be been this that these those it its as into than then over under after '
           'before per each should would could can we our their his her they them about which what when where who whom whose how why not no yes '
           'all any some more most less least very also only just new old one two three trade trades trading strategy rule rules shows showed show '
           'earned earning recommend proposal propose proposes someone today conclude same other while days day'.split())


def retrieve(text, index, *, k=10, before=None):
    """Plain-language retrieval: rank index rows (registrations and, when present, findings) for a situation described
    in words. Score = 3 x shared family tags (from classifying the text) + 2 x shared markets + 1 per distinct content
    word found in the row. Deterministic; no model."""
    probe = classify({'strategy_id': '', 'hypothesis': text, 'instrument': text, 'timeframe': '1d' if re.search(r'\bdaily|week|multi-day', text.lower()) else '5m'})
    fams, mkts = set(probe['families']), set(probe['markets'])
    words = {w for w in re.findall(r'[a-z][a-z0-9_-]{2,}', text.lower()) if w not in STOP}
    cutoff = _ts(before) if before else None
    scored = []
    for row in index:
        t = _ts(row.get('registered_at'))
        if cutoff is not None and t is not None and t >= cutoff:
            continue
        blob = _blob(row)
        s = 3 * len(fams & set(row.get('families') or [])) + 2 * len(mkts & set(row.get('markets') or [])) + sum(1 for w in words if w in blob)
        if s:
            scored.append((s, row.get('kind') == 'finding', row))
    scored.sort(key=lambda x: (-x[0], not x[1]))
    return [{'score': s, **r} for s, _, r in scored[:k]]


def build_with_findings(rows, *, draft=None):
    """Registrations plus findings (current version of each, from the registry). `draft` (a list of finding dicts not yet
    written) is added marked provisional, for testing before the owner approves them."""
    from src.research import research_findings as rf
    idx = build(rows) + rf.index_rows(rf.current(rows))
    if draft:
        for r in rf.index_rows([{**f, 'status': f.get('status', 'ACTIVE'), 'recorded_at': None} for f in draft]):
            idx.append({**r, 'provisional_draft': True})
    return idx


# ---------------------------------------------------------------- evidence tiers (memory v2; plan EVAL_PLAN_v2_FROZEN.md)
BROAD = {'candlestick_chart_pattern', 'behaviour_survey', 'calendar_generic', 'data_execution', 'sizing_account', 'd1_trend_pullback_calendar'}
ENGINEERING = {'data_execution', 'sizing_account'}
POSITIVE = re.compile(r'promot|supported_for|beats_random|further_testing|confirmed\b|pass\b|magnitude_skill')


# Umbrella families group distinct mechanisms; alone they never establish equivalence. A finer sub-mechanism must match.
UMBRELLA = {'gold_session': [('gold_auction_fix', r'lbma|\bfix(ing)?\b|auction'), ('gold_session_breakout', r'london (open|breakout|session)|asia(n)? (session )?range|session breakout'),
                             ('gold_settlement', r'settle(ment)?|comex close')],
            'volatility_magnitude': [('vol_magnitude_forecast', r'magnitude|move size|movement size|size of (the )?move|big moves?|large moves?|explosive|volatility forecast|expected range|straddle|stop bracket|oco'),
                                     ('vol_compression', r'quiet|compression|vcp|contraction|narrow range|inside day'),
                                     ('vol_regime', r'regime')]}
INTRADAY_TERMS = r'\bintraday\b|same (day|session)|by the close|flat (by|at|before)|cash open|\bthe open\b|opening|first (half )?hour|\b\d{1,2}:\d{2}\b|morning|afternoon|scalp|last (half )?hour|into the close|\b\d+ ?(m|min|minute) (bars?|candles?|chart|signals?)\b|\b(1|5|15|30)m\b|auction'
DAILY_TERMS = r'\bdaily (bars?|chart|candles?|closes?|signals?|data|timeframe)\b|multi ?day|\bswing\b|hold(ing|s)? (for )?(\d+|several|a few) (days|weeks|months)|\b\d+ (day|week) (hold|breakout|high|low|channel|moving average)s?\b|\bweekly\b|\bmonthly\b|overnight holds?|held overnight|position trade'


def timeframes(text, *, field=False):
    """Bar timeframes in minutes (daily = 1440). For free text only explicit bar wording counts ("5m", "15-minute bars"); a
    duration such as "first 30 minutes" is not a bar timeframe. `field=True` reads a structured timeframe field."""
    t = norm(text)
    if field:
        out = {int(n) * (60 if u.startswith('h') else 1) for n, u in re.findall(r'\b(\d+)\s?(minutes?|mins?|m|hours?|h)\b', t)}
    else:                                          # singular unit = a bar size ("5-minute", "15m", "5 min bars"); plural = a duration
        raw = str(text).lower()
        out = {int(n) for n in re.findall(r'\b(\d+)(?:-| )?(?:m|min|minute)\b(?!s)', raw)}
        out |= {int(n) * 60 for n in re.findall(r'\b(\d+)(?:-| )?(?:h|hour)\b(?!s)', raw)}
    if re.search(r'\b(1d|daily bars?|daily chart|daily candles?|day bars?)\b' if not field else r'\b(1d|daily|day bars?|1 day)\b', t):
        out.add(1440)
    return out


def range_minutes(text):
    """Opening-range length in minutes when stated ('first 30 minutes', 'first hour', 'orb15', 'OR5'); else None."""
    t = norm(text)
    m = re.search(r'first (\d+) min', t) or re.search(r'\bo(?:r|rb) ?(\d+)\b', t) or re.search(r'(\d+) ?min(?:ute)? opening range', t)
    if m:
        return int(m.group(1))
    if re.search(r'first half hour', t):
        return 30
    if re.search(r'first hour|initial balance', t):
        return 60
    return None


def _sub(family, text):
    return {name for name, rx in UMBRELLA.get(family, []) if re.search(rx, text)}


def probe(text, *, markets=None, horizon=None, keywords=(), timeframe=None):
    """Conditions of a situation or proposal, each with provenance: specified (a structured field), inferred (explicit wording
    in the text) or unknown. Nothing unstated is filled in."""
    t = norm(f"{text} {' '.join(keywords)}")
    fams = _all(FAMILIES, t)
    spec = [f for f in fams if f not in BROAD]
    broad = [f for f in fams if f in BROAD]
    if not spec and broad and set(broad) & ENGINEERING:           # a question about data, fills or sizing: those families are its subject
        spec = [f for f in broad if f in ENGINEERING]
        broad = [f for f in broad if f not in ENGINEERING]
    if markets:
        mk, mk_p = set(markets), 'specified'
    else:
        mk = {m for m, rx in MARKETS if re.search(rx, t)}
        mk_p = 'inferred' if mk else 'unknown'
    if horizon in ('intraday', 'daily'):
        hz, hz_p = horizon, 'specified'
    else:
        i, d = bool(re.search(INTRADAY_TERMS, t)), bool(re.search(DAILY_TERMS, t))
        hz, hz_p = ('intraday', 'inferred') if i and not d else ('daily', 'inferred') if d and not i else ('unknown', 'unknown')
    tf = timeframes(str(timeframe), field=True) if timeframe else timeframes(t)
    return {'specific': spec, 'broad': broad, 'sub': {f: sorted(_sub(f, t)) for f in spec if f in UMBRELLA},
            'markets': mk, 'horizon': hz, 'timeframes': tf,
            'provenance': {'mechanism': 'inferred' if spec else 'unknown', 'markets': mk_p, 'horizon': hz_p,
                           'timeframe': ('specified' if timeframe else 'inferred') if tf else 'unknown'},
            'words': {w for w in re.findall(r'[a-z][a-z0-9]{2,}', t) if w not in STOP}}


def _validity(row):
    if row.get('kind') == 'finding':
        st = str(row.get('latest_status') or '').upper()
        return 'SUPERSEDED' if st == 'SUPERSEDED' else 'CONTRADICTED' if st == 'CONTRADICTED' else 'CURRENT'
    return row.get('validity') or 'CURRENT'


def assess(text, index, *, markets=None, horizon=None, keywords=(), timeframe=None, before=None, k=8):
    """Tiered evidence (memory v3).
    DIRECT: same specific mechanism (for an umbrella family, the same sub-mechanism), a stated market shared, the horizon equal
      (or unstated and unambiguous across the matching studies), the timeframe equal when both state one, and valid evidence.
    RELATED: same mechanism but a condition differs or cannot be established, or an umbrella/broad family only.
    WEAK: shared words only. INVALIDATED: invalidated, superseded or contradicted (never DIRECT). REQUIRES_REVIEW: validity
    cannot be established from the registry. Unknown conditions are reported, never invented."""
    p = probe(text, markets=markets, horizon=horizon, keywords=keywords, timeframe=timeframe)
    cutoff = _ts(before) if before else None
    rows = []
    for row in index:
        t = _ts(row.get('registered_at'))
        if cutoff is not None and t is not None and t >= cutoff:
            continue
        rows.append(row)
    # horizons present among studies of the same mechanism and market: an unstated horizon is unambiguous only if one exists
    cand_h = {r.get('horizon') for r in rows if set(r.get('families') or []) & set(p['specific']) and set(r.get('markets') or []) & p['markets']}
    cand_h.discard('any'); cand_h.discard('forward')
    tiers = {'DIRECT': [], 'RELATED': [], 'WEAK': [], 'INVALIDATED': [], 'REQUIRES_REVIEW': []}
    for row in rows:
        rf = set(row.get('families') or [])
        rm = set(row.get('markets') or [])
        rh = row.get('horizon') or 'any'
        rtf = timeframes(str(row.get('timeframe') or '') + ' ' + str(row.get('context') or ''), field=True)
        words = sum(1 for w in p['words'] if w in _blob(row))
        spec_hit = rf & set(p['specific'])
        broad_hit = rf & set(p['broad'])
        row_text = norm(f"{row.get('strategy_id')} {row.get('hypothesis') or ''} {row.get('title') or ''} {row.get('observation') or ''}")
        exact_mech = {f for f in spec_hit if f not in UMBRELLA or (set(p['sub'].get(f, [])) & _sub(f, row_text))}
        why, unknown = [], []
        if spec_hit:
            why.append(f"shares mechanism {sorted(spec_hit)}")
            if not exact_mech:
                why.append('umbrella family only: sub-mechanism not shown to match')
            if p['provenance']['markets'] == 'unknown':
                mkt = False
                unknown.append('market')
            else:
                mkt = bool(p['markets'] & rm) or (row.get('kind') == 'finding' and not rm)
                if not mkt:
                    why.append(f"different market {sorted(rm) or '?'}")
            if p['horizon'] == 'unknown':
                same_h = len(cand_h) <= 1
                if not same_h:
                    unknown.append(f"horizon (studies exist at {sorted(cand_h)})")
            else:
                same_h = rh in ('any', p['horizon']) or (p['horizon'] == 'intraday' and rh == 'forward')
                if not same_h:
                    why.append(f"different horizon ({rh})")
            tf_ok = not (p['timeframes'] and rtf) or bool(p['timeframes'] & rtf)
            if not tf_ok:
                why.append(f"different timeframe {sorted(rtf)}")
            if 'opening_range_breakout' in spec_hit:
                pr, rr = range_minutes(text), range_minutes(row_text)
                if pr and rr and pr != rr:
                    tf_ok = False
                    why.append(f"different opening-range length ({rr} vs {pr} minutes)")
                elif pr and not rr:                  # stated by the situation, not by the study: equivalence not established
                    tf_ok = False
                    why.append('not established: the study does not state its opening-range length')
            if unknown:
                why.append('not established: ' + ', '.join(unknown))
            tier = 'DIRECT' if (exact_mech and mkt and same_h and tf_ok) else 'RELATED'
        elif broad_hit:
            tier, why = 'RELATED', [f"broad family only {sorted(broad_hit)}"]
        elif words >= 2:
            tier, why = 'WEAK', [f"{words} shared words, no mechanism match"]
        else:
            continue
        v = _validity(row)
        if v in ('INVALIDATED', 'SUPERSEDED', 'CONTRADICTED'):
            tier, why = 'INVALIDATED', why + [f"{v}: {row.get('validity_reason') or row.get('latest_status')}"]
        elif v == 'REQUIRES_REVIEW':
            tier, why = 'REQUIRES_REVIEW', why + [f"validity not established: {row.get('validity_reason')}"]
        elif v in ('NO_RESULT', 'WITHDRAWN'):
            why.append('registered, no result' if v == 'NO_RESULT' else 'withdrawn, never run')
        score = 5 * len(spec_hit) + 3 * len(exact_mech) + 2 * len(broad_hit) + words
        tiers[tier].append({'score': score, 'why': '; '.join(why), 'validity': v, **{x: row.get(x) for x in (
            'strategy_id', 'experiment_id', 'kind', 'title', 'latest_status', 'status_note', 'validity_reason', 'current_result', 'evidence_class',
            'markets', 'horizon', 'timeframe', 'families', 'sources', 'source_experiments', 'provisional_draft', 'closed')}})
    for v in tiers.values():                                   # items with a result before registrations without one
        v.sort(key=lambda r: (r['validity'] in ('NO_RESULT', 'WITHDRAWN'), -r['score'], r['kind'] != 'finding'))
    out = {x: v[:k] for x, v in tiers.items()}
    out['SUPERSEDED'] = out['INVALIDATED']                       # v2 name, kept for callers
    out['counts'] = {x: len(v) for x, v in tiers.items()}
    pos = [r for r in out['DIRECT'] + out['RELATED'] if r['kind'] != 'finding' and POSITIVE.search(str(r['latest_status']).lower())]
    neg = [r for r in out['DIRECT'] + out['RELATED'] if r['kind'] != 'finding' and r.get('closed')]
    with_result = [r for r in out['DIRECT'] if r['validity'] not in ('NO_RESULT', 'WITHDRAWN')]
    out['verdict'] = ('PRECEDENT_FOUND' if with_result else 'PRECEDENT_REGISTERED_NO_RESULT' if out['DIRECT'] else 'RELATED_ONLY: no equivalent precedent' if out['RELATED']
                      else 'NO_VERIFIED_MATCHING_PRECEDENT')
    out['mixed_evidence'] = bool(pos and neg)
    out['probe'] = {**p, 'markets': sorted(p['markets']), 'timeframes': sorted(p['timeframes']), 'words': sorted(p['words'])[:20]}
    return out
