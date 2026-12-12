"""Arca Desk v1.2 baseline agents: a deterministic catalyst grade (Agent 1) and a three-bullet critic (Agent 4).

They run on every --fetch, so the desk never shows 'ungraded' or 'Critic: not saved'. They read only what the fetch
already holds (Finnhub headlines and earnings actual vs estimate, SEC 8-Ks, the desk's own deterministic checks) and
invent nothing: no match gives catalyst type 'none' (grade C-), and every critic bullet cites a number or item from
the run. The desk-catalyst and desk-critic subagents, or the owner, may overwrite both (--catalysts FILE; saving
critic_<mode>.json). Settings: configs/arca_desk_fetch_v1_1.json "baseline_agents". Label: BASELINE_RULES_v1.
Critic bullets carry ratios, sizes and dollar risk only, never an absolute price (the portal's rule).
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence
from zoneinfo import ZoneInfo

from src.desk import five_agent as A

ET = ZoneInfo("America/New_York")
AUTHOR = "baseline_rules_v1"
BEARISH = ("offering", "guidance_cut", "earnings_miss", "downgrade")
# The company must be named before the verb for these (seen live 2026-12-11: "Eric Schmidt Lands Massive Amazon Rocket Deal"
# is Amazon buying, not winning, and "Amazon ... 70 Rocket Launches" is not a product launch by Amazon).
SUBJECT_FIRST = ("contract_win", "product_launch")
# (catalyst type, pattern over the lower-cased headline). Bearish types are checked first and win (long-only desk).
RULES = [
    ("offering", r"\b(public|secondary|stock|share|equity|convertible)\b.{0,30}\boffering\b|\bprices?\b.{0,40}\boffering\b"),
    ("guidance_cut", r"\b(cuts?|lowers?|slash(es)?|reduces?|trims?)\b.{0,40}\b(guidance|outlook|forecast)"),
    ("earnings_miss", r"\b(miss(es)?|falls? short of)\b.{0,40}\b(estimates?|expectations|consensus|forecasts?)"),
    ("downgrade", r"\bdowngrade[sd]?\b"),
    ("ma_target", r"\b(to be acquired|agrees? to be acquired|to acquire|agrees? to (buy|acquire)|takeover|buyout|merger agreement|deal to buy)\b"),
    ("fda_approval", r"\bfda\b.{0,40}\b(approv|clear)"),
    ("earnings_beat_raise", r"\b(beats?|tops?|surpass(es)?|exceeds?)\b.{0,60}\b(raises?|lifts?|boosts?|hikes?)\b.{0,30}\b(guidance|outlook|forecast)"),
    ("guidance_raise", r"\b(raises?|lifts?|boosts?|hikes?)\b.{0,40}\b(guidance|outlook|forecast)"),
    ("earnings_beat", r"\b(beats?|tops?|surpass(es)?|exceeds?)\b.{0,40}\b(estimates?|expectations|consensus|forecasts?)"),
    ("contract_win", r"\b(wins?|awarded|secures?|lands?)\b.{0,40}\b(contract|order|deal)"),
    ("upgrade", r"\bupgrade[sd]?\b"),
    ("product_launch", r"\b(launches|launched|unveils|unveiled|introduces|introduced|debuts|debuted)\b"),   # verbs only: "Makes Its Debut" is not a launch
]


def previous_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def window_start(day: date, mode: str, swing_days: int) -> datetime:
    """Day: since the previous weekday's 16:00 ET close. Swing: the news lookback (calendar days) at 00:00 ET."""
    if mode == "day":
        p = previous_weekday(day)
        return datetime(p.year, p.month, p.day, 16, 0, tzinfo=ET)
    s = day - timedelta(days=swing_days)
    return datetime(s.year, s.month, s.day, tzinfo=ET)


def about(headline: str, ticker: str, names: Sequence[str]) -> bool:
    """The headline names the company: the ticker as an upper-case word, or one of its lower-case names."""
    if re.search(rf"(?<![A-Za-z]){re.escape(ticker.upper())}(?![A-Za-z])", headline):
        return True
    h = headline.lower()
    return any(re.search(rf"\b{re.escape(n)}\b", h) for n in names)


def _subject_near(before: str, ticker: str, names: Sequence[str], max_words: int = 3) -> bool:
    """The company is named in `before` with at most max_words words between that mention and the verb (the subject).
    Seen live 2026-12-11: "Amazon Just Signed a Deal for Over 70 Rocket Launches" names Amazon 8 words before 'Launches'."""
    pats = [rf"(?<![A-Za-z]){re.escape(ticker.upper())}(?![A-Za-z])"] + [rf"(?i)\b{re.escape(n)}\b" for n in names]
    ends = [m.end() for p in pats for m in re.finditer(p, before)]
    return bool(ends) and len(re.findall(r"[\w$%.'-]+", before[max(ends):])) <= max_words


def classify_headline(headline: str, names: Sequence[str], ticker: str) -> Optional[str]:
    h = headline.lower()
    for kind, rx in RULES:
        m = re.search(rx, h)
        if not m:
            continue
        if kind == "ma_target":       # a target only if the company is named after the verb ("X to acquire <us>")
            after = headline[m.start():]
            if not ("to be acquired" in m.group(0) or about(after, ticker, names)):
                continue
        if kind in SUBJECT_FIRST and not _subject_near(headline[:m.start()], ticker, names):
            continue
        return kind
    return None


def _released_at(rep: Dict[str, Any]) -> Optional[datetime]:
    try:
        d = date.fromisoformat(str(rep.get("date"))[:10])
    except ValueError:
        return None
    hh = {"bmo": 8, "dmh": 12, "amc": 16}.get(str(rep.get("hour") or "").lower(), 16)   # unknown hour: the close (latest)
    return datetime(d.year, d.month, d.day, hh, 0, tzinfo=ET)


def baseline_catalyst(ticker: str, *, news: Optional[List[Dict[str, Any]]], filings: Optional[List[Dict[str, Any]]],
                      earnings: Optional[List[Dict[str, Any]]], now: datetime, day: date, mode: str, names: Sequence[str],
                      gap_atr: Optional[float], cfg: Dict[str, Any], swing_days: int = 7) -> Dict[str, Any]:
    """A catalyst dict in five_agent.grade_catalyst's schema, plus the matched evidence. Deterministic: the same inputs
    give the same grade. Earnings actual vs estimate (Finnhub) decides beat or miss; headlines add raise or cut."""
    t = ticker.upper()
    since = window_start(day, mode, swing_days)
    now_et = now.astimezone(ET)
    hits = []
    scanned = 0
    for n in news or []:
        try:
            at = datetime.fromisoformat(n["time_et"])
        except (KeyError, ValueError):
            continue
        if not since <= at <= now_et:
            continue
        scanned += 1
        if not about(n.get("headline", ""), t, names):
            continue
        kind = classify_headline(n["headline"], names, t)
        if kind:
            hits.append({"type": kind, "time_et": n["time_et"], "headline": n["headline"], "source": n.get("source")})
    k8 = [f for f in filings or [] if f.get("ticker") == t]
    rep = next((r for r in sorted(earnings or [], key=lambda r: str(r.get("date")), reverse=True)
                if r.get("eps_actual") is not None and r.get("eps_estimate") is not None
                and (_released_at(r) is not None and since <= _released_at(r) <= now_et)), None)
    wires = [w.lower() for w in cfg.get("primary_wires", [])]
    surprise = None
    if rep:
        act, est = float(rep["eps_actual"]), float(rep["eps_estimate"])
        surprise = round((act - est) / abs(est) * 100, 2) if est else None
        heads = {h["type"] for h in hits}
        kind = ("earnings_miss" if act < est else "guidance_cut" if "guidance_cut" in heads else
                "earnings_beat_raise" if heads & {"guidance_raise", "earnings_beat_raise"} else "earnings_beat")
        lead = next((h for h in hits if h["type"] == kind), None) or next((h for h in hits if h["type"] in
                                                                           ("earnings_beat", "earnings_beat_raise", "guidance_raise", "earnings_miss")), None)
        headline = (lead or {}).get("headline") or f"reported {rep['date']} {rep.get('hour') or ''}: EPS {act} vs estimate {est}".strip()
        confirmed = any(i.get("item") == "2.02" for f in k8 for i in f.get("items", []))
    elif hits:
        bear = [h for h in hits if h["type"] in BEARISH]
        lead = bear[0] if bear else max(hits, key=lambda h: A.CATALYST_BASE[h["type"]])
        kind, headline = lead["type"], lead["headline"]
        confirmed = bool(k8)
    else:
        kind, headline, lead, confirmed = "none", f"no matching headline, 8-K or earnings report since {since.isoformat(timespec='minutes')}", None, False
    if lead and any(w in str(lead.get("source") or "").lower() for w in wires):
        confirmed = True
    large = bool(kind in ("earnings_beat", "earnings_beat_raise") and surprise is not None and surprise >= cfg["large_surprise_eps_pct"])
    return {"type": kind, "confirmed_source": confirmed, "fresh": kind != "none", "large_surprise": large,
            "already_priced": bool(gap_atr is not None and gap_atr > cfg["already_priced_gap_atr"]),
            "headline": headline[:200], "author": AUTHOR,
            "evidence": {"window_start_et": since.isoformat(timespec="minutes"), "headlines_in_window": scanned,
                         "matched": hits[:5], "earnings": rep, "eps_surprise_pct": surprise,
                         "filings_8k": [{"filing_date": f.get("filing_date"), "items": [i.get("item") for i in f.get("items", [])]} for f in k8]}}


def catalyst_line(cat: Dict[str, Any]) -> str:
    g = A.grade_catalyst(cat)
    return f"{g['grade']} {cat['type']} ({AUTHOR}): {cat['headline']}"


# ---------------------------------------------------------------- Agent 4 baseline critic
def _day_bullets(s: Dict[str, Any], gate: Dict[str, Any], dcfg: Dict[str, Any]) -> List[str]:
    c = []
    causes = [r for r in gate.get("reasons") or [] if r != "no stock passed agents 1-2"]   # that one is a consequence
    if gate.get("verdict") != "TRADE_DAY" and (causes or gate.get("verdict") == "PENDING_OPEN"):
        c.append(f"BLOCK: gate {gate.get('verdict')}" + (f": {causes[0]}" if causes else ""))
    a1, a2 = s.get("agent1") or {}, s.get("agent2") or {}
    if s.get("status", "").startswith("SKIP"):
        c.append(s["status"])
    if a1:
        c.append(f"Catalyst {a1.get('grade')} ({a1.get('type')}, floor {dcfg['min_catalyst_grade']}): {str(a1.get('headline') or '')[:120]}")
    c += list(a2.get("fails") or []) + list(a2.get("flags") or [])
    if a2:
        c.append(f"Tape: gap {a2.get('gap_atr')} ATR (min {dcfg['min_gap_atr']}), RVOL {a2.get('rvol_5m')} (min {dcfg['min_rvol_5m']}), "
                 f"room {a2.get('room_to_level_atr')} ATR to the next level (min {dcfg['min_room_to_level_atr']})")
    z = s.get("agent3") or s.get("agent3_preview")
    if z:
        c.append(f"Stop {z.get('stop_bps')} bps ({dcfg['stop_atr_mult']} x ATR14): {z.get('shares')} shares risk ${z.get('position_risk_usd')}; "
                 "one fast flush through the opening-range high stops it")
    if s.get("status", "").startswith("NEEDS"):
        c.append(s["status"])
    return A.red_team(c, A.DAY_GENERIC)


def _pct(x: Any) -> str:
    return f"{x:+.1f}%" if isinstance(x, (int, float)) else "n/a"


def _swing_bullets(t: Dict[str, Any], scfg: Dict[str, Any]) -> List[str]:
    c = []
    a1, a2 = t.get("agent1") or {}, t.get("agent2") or {}
    e = a1.get("earnings") or {}
    if e.get("status") == "BLOCK":
        c.append(f"BLOCK: {e.get('reason')}")
    ov = (t.get("agent4") or {}).get("sector") or {}
    if ov.get("breach"):
        c.append(f"BLOCK: sector overlap: {ov.get('sector')} already held in {ov.get('open_in_sector')}")
    if a2.get("status") == "NEEDS_INPUT":
        c.append(f"Needs input: {a2.get('reason')}")
    v, ch = a2.get("values") or {}, a2.get("checks") or {}
    say = {
        "sma50_over_sma200": lambda: f"Trend: SMA50 is {_pct((v['sma50'] / v['sma200'] - 1) * 100)} vs SMA200 (needs above)",
        "sma60_over_sma200": lambda: f"Trend: SMA60 is {_pct((v['sma60'] / v['sma200'] - 1) * 100)} vs SMA200 (needs above)",
        "close_above_sma200": lambda: f"Close is {_pct((v['close'] / v['sma200'] - 1) * 100)} vs SMA200 (needs above)",
        "close_above_sma50": lambda: f"Close is {_pct((v['close'] / v['sma50'] - 1) * 100)} vs SMA50: the swing exit rule is already met",
        "rs_vs_spy_positive": lambda: f"Relative strength {_pct(v.get('rs_vs_spy_pct'))} vs SPY over {scfg['rs_lookback']} sessions (needs > 0)",
        "pullback_in_atr_band": lambda: (f"Pullback {v.get('pullback_atr')} ATR / {v.get('pullback_pct')}% off the 20-day high, outside "
                                         f"{scfg['pullback_atr_band'][0]}-{scfg['pullback_atr_band'][1]} ATR and {scfg['pullback_pct_max']}%"),
        "range_contracting": lambda: f"No contraction: ATR5/ATR14 {v.get('atr5_to_atr14')} (max {scfg['contraction_atr_ratio_max']})",
    }
    for k, ok in ch.items():
        if ok is False and k in say:
            try:
                c.append(say[k]())
            except (KeyError, TypeError, ZeroDivisionError):
                c.append(f"trend check failed: {k}")
    a3 = t.get("agent3") or {}
    if a3.get("status") == "REJECTED_OVER_BUDGET":
        c.append(f"Option leg: one contract risks ${a3.get('r_per_contract_usd')}, above the ${a3.get('budget_usd')} budget")
    elif a3.get("status") == "NO_CONTRACT":
        c.append(f"Option leg: no call passed the chain gates ({len(a3.get('rejected') or [])} quotes rejected)")
    elif a3.get("contract"):
        k = a3["contract"]
        c.append(f"Option leg: {k.get('dte')} DTE, delta {k.get('delta')}, spread {k.get('spread_pct')}% of mid; "
                 f"premium stop -{scfg['premium_stop_pct']:.0f}% = ${round(a3.get('r_per_contract_usd', 0) * scfg['premium_stop_pct'] / 100)} per contract")
    if str(a1.get("revisions")) == "down":
        c.append("EPS estimate revisions are down over 30 days (Alpha Vantage)")
    c += list((t.get("agent4") or {}).get("bear_case") or [])
    return A.red_team(c, A.SWING_GENERIC)


def baseline_critic(res: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    """{TICKER: [three bullets]} for every row of the run (the desk-critic subagent's format), plus _author and _note."""
    out: Dict[str, Any] = {"_author": AUTHOR, "_note": "deterministic baseline; desk-critic may overwrite this file",
                           "_date": res.get("date")}
    if res["mode"] == "day":
        for s in res.get("stocks", []):
            out[s["ticker"]] = _day_bullets(s, res.get("gate") or {}, cfg["day"])
    else:
        for t in res.get("tickers", []):
            out[t["ticker"]] = _swing_bullets(t, cfg["swing"])
    return out
