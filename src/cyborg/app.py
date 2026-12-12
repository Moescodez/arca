"""CYBORG-LEADER-v1 workflows behind scripts/cyborg/cyborg.py: the morning run and the inputs a plan needs."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional

from src.cyborg import data, earnings, exit_trial, guard, journal, rules, screen, universe

REPORTS = rules.ROOT / "reports/cyborg/leader_v1"


ATR_REACH_DAYS = 45          # calendar days before an entry session that hold the 21 sessions its ATR needs


def window(cfg: Mapping[str, Any], now: datetime, *, rows: Optional[list] = None, cover_from: Optional[date] = None) -> tuple[list[date], date]:
    """The sessions the screen reads: the last warm-up window ending at the last completed session, never earlier than
    the first session the owner authorized. `cover_from` (the earliest entry session not yet settled) stretches the
    window back so that the guard and the settlement see that trade's whole life and the ATR window before it.
    Returns (sessions, the session the list is for)."""
    last = rules.last_completed_session(now, cfg)
    auth = data.assert_authorized(last, last, cfg, today=now.date(), rows=rows)
    first = max(date.fromisoformat(auth["payload"]["first_session"]), date.fromisoformat(cfg["calendar"]["covered_from"]))
    days = rules.sessions(first, last, cfg)
    keep = int(cfg["screen"]["warmup_sessions"])
    if cover_from is not None:
        keep = max(keep, sum(d >= cover_from - timedelta(days=ATR_REACH_DAYS) for d in days))
    return days[-keep:], rules.next_session(last, cfg)


def full_rule_from(cfg: Mapping[str, Any], days: list[date]) -> Optional[str]:
    """The session whose list is the first one ranked by the full rule, while the store is still warming up.
    `days` starts at the first stored session then. None once the full rule ranks, or past the calendar."""
    need = int(cfg["screen"]["rs_lookback"]) + 1
    if len(days) >= need:
        return None
    ahead = rules.sessions(days[0], date.fromisoformat(cfg["calendar"]["covered_to"]), cfg)
    try:
        return rules.next_session(ahead[need - 1], cfg).isoformat() if len(ahead) >= need else None
    except ValueError:
        return None


def unsettled_from(trades: Mapping[str, Mapping[str, Any]], settling: bool = True) -> Optional[date]:
    """The earliest entry session among trades that are open, or (when the forward trial may settle) closed and not
    yet settled."""
    pending = [date.fromisoformat(t["entry"]["entry_session"]) for t in trades.values()
               if t["entry"] and (t["status"] == "OPEN" or (settling and not t["baseline_exit"]))]
    return min(pending) if pending else None


def trial_use(cfg: Mapping[str, Any], rows: Optional[list] = None, mode: str = "LIVE") -> bool:
    """Has the owner granted the baseline leg of the exit comparison the use of these bars? Live trades:
    data.trial_use_granted. Paper trades: the owner's separate words of 2026-12-07 (data.paper_use_granted)."""
    if mode == "PAPER":
        return data.paper_use_granted("paper_exit_comparison", cfg, rows)
    return data.trial_use_granted(exit_trial.TRIAL, cfg, rows)


def refresh(cfg: Mapping[str, Any], now: datetime, days: list[date], *, root: Path, journal_path: Path, client: Any = None,
            rows: Optional[list] = None, sleep: Callable[[float], None] | None = None, log: Callable[[str], None] = print,
            other_journal: Optional[Path] = None, also_held: Iterable[str] = ()) -> dict[str, Any]:
    """Bring the store up to date: the reference list (weekly), the missing sessions and the split list.
    The underlyings of journaled trades are always stored, from this journal and from `other_journal` (the other book),
    and so are the names in `also_held` (the paper tracker's recent lists)."""
    kw = {} if sleep is None else {"sleep": sleep}
    missing = [d for d in days if not data.bars_path(d, root).exists()]
    ref = data.load_reference(root)
    stale = ref is None or (now - ref[1]) > timedelta(days=int(cfg["data"]["reference_refresh_days"]))
    if not missing and not stale:
        return {"requested": 0, "reference_refreshed": False}
    for d in missing:
        data.assert_authorized(d, d, cfg, today=now.date(), rows=rows)
    cl = client or data.client(cfg)
    if stale:
        data.fetch_reference(cl, cfg, root=root, now=now, **kw)
    held = {t["plan"]["underlying"] for p in (journal_path, other_journal) if p is not None
            for t in journal.state(journal.read(p), cfg).values() if t["entry"]} | {str(x).upper() for x in also_held}
    out = data.collect(cl, days, cfg, root=root, today=now.date(), rows=rows, log=log, always=held, **kw)
    if missing:
        data.fetch_splits(cl, days[0], root=root, now=now, **kw)
    return {**out, "reference_refreshed": stale}


def _earnings_rows(tickers: list[str], ref: Mapping[str, Any], cfg: Mapping[str, Any], for_session: date, now: datetime, *, root: Path,
                   network: bool, http: Any = None, ua: Optional[str] = None, finnhub: Optional[Callable[[str, date], Optional[date]]] = None,
                   sleep: Callable[[float], None] | None = None) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    cache = root / "edgar"
    if network:
        kw = {} if sleep is None else {"sleep": sleep}
        filings = earnings.fetch(tickers, ref, cfg, cache=cache, now=now, http=http, ua=ua, **kw)
    else:
        filings = {t: json.loads((cache / f"{t}.json").read_text()) if (cache / f"{t}.json").exists()
                   else {"status": "NOT_FETCHED", "acceptances": []} for t in tickers}
    for t in tickers:
        f = filings[t]
        acc = [datetime.fromisoformat(a) for a in f.get("acceptances", [])]
        tag = earnings.tags(acc, for_session, cfg) if f.get("status") == "OK" else {
            "post_earnings": False, "reaction_day": False, "sessions_since_reaction": None, "last_release": None,
            "expected_next": None, "expected_status": "UNKNOWN", "expected_note": f"SEC filings not read ({f.get('status')})"}
        cross = (finnhub or (lambda s, d: earnings.finnhub_next(s, d)))(t, for_session) if network else None
        out[t] = {"sec_status": f.get("status"), "tag": tag, "cross_check": cross.isoformat() if cross else None,
                  "note": earnings.dte_window_note(tag, for_session, cfg, cross)}
    return out


def morning(cfg: Mapping[str, Any], now: datetime, *, root: Path = data.DATA, journal_path: Path = journal.PATH, out_dir: Path = REPORTS,
            network: bool = True, client: Any = None, http: Any = None, ua: Optional[str] = None,
            finnhub: Optional[Callable[[str, date], Optional[date]]] = None, rows: Optional[list] = None,
            sleep: Callable[[float], None] | None = None, log: Callable[[str], None] = print,
            other_journal: Optional[Path] = None, also_held: Iterable[str] = ()) -> dict[str, Any]:
    """One run: update the store, screen, tag earnings, check the open trades, write and return the report.
    The book (live or paper) is the journal file's: journal.book(journal_path). `other_journal` is the other book's
    file; it is read only to keep storing the bars of its trades' underlyings."""
    mode = journal.book(journal_path)
    settling = trial_use(cfg, rows, mode)
    days, for_session = window(cfg, now, rows=rows, cover_from=unsettled_from(journal.state(journal.read(journal_path), cfg), settling))
    collected = refresh(cfg, now, days, root=root, journal_path=journal_path, client=client, rows=rows, sleep=sleep, log=log,
                        other_journal=other_journal, also_held=also_held) if network else None
    panel = data.load_panel(days, cfg, root=root, today=now.date(), rows=rows)
    splits = data.load_splits(root)
    ref = data.load_reference(root)
    if ref is None:
        raise data.DataError("no reference list in the store: run once with the network on")
    allowed, excluded = universe.allow_list(ref[0], cfg)
    t = len(days) - 1
    wl = screen.screen(screen.adjust_splits(panel, splits, t), t, cfg, allowed)
    lines = journal.read(journal_path)                  # the lines every check and every settlement below is computed from
    trades = journal.state(lines, cfg)
    held = sorted({x["plan"]["underlying"] for x in trades.values() if x["status"] == "OPEN"})
    names = [r["ticker"] for r in wl["rows"]]
    earn = _earnings_rows(sorted(set(names) | set(held)), ref[0], cfg, for_session, now, root=root, network=network, http=http, ua=ua,
                          finnhub=finnhub, sleep=sleep)
    for r in wl["rows"]:
        e = earn[r["ticker"]]
        tag = e["tag"]
        r["tags"] = (["POST_EARNINGS"] if tag["post_earnings"] else []) + (["REACTION_DAY"] if tag["reaction_day"] else [])
        r["earnings"] = {"last_release": tag["last_release"], "sessions_since_reaction": tag["sessions_since_reaction"],
                         "expected_next": tag["expected_next"], "expected_status": tag["expected_status"], "cross_check": e["cross_check"],
                         "pre_earnings": e["note"], "sec_status": e["sec_status"]}
    g = guard.check(trades, panel, splits, cfg, settle=settling)
    written = []
    for kind, kw in g["events"]:
        if kind == "violation":
            if journal.violation(path=journal_path, cfg=cfg, now=now, **kw):
                written.append(f"{kw['trade_id']}: {kw['kind']}")
        else:                                           # skipped if the owner typed a fill or a correction meanwhile
            journal.baseline_exit(path=journal_path, cfg=cfg, now=now, seen=len(lines), **kw)
    report = {"id": cfg["id"], "sleeve": cfg["sleeve"], "evidence_label": cfg["evidence_label"], "book": mode, "generated_utc": now.isoformat(),
              "as_of_session": wl["as_of_session"], "for_session": for_session.isoformat(), "sessions_in_window": len(days),
              "warmup_complete": len(days) > int(cfg["screen"]["rs_lookback"]), "ranking_mode": wl["ranking_mode"],
              "ranking_rule": wl["rule"], "full_rule_first_list_for": full_rule_from(cfg, days), "counts": wl["counts"],
              "universe": {"allowed_common_stocks": len(allowed), "excluded": dict(excluded)}, "watchlist": wl["rows"],
              "open_trades": g["open"], "violations_recorded_now": written, "collection": collected,
              "forward_trial_settlement": "on" if settling else "off: the owner has not granted the baseline leg the use of these bars",
              "scorecard": guard.scorecard(journal.state(journal.read(journal_path), cfg), cfg, days[-1], mode), "rules_sha256": rules.sha(),
              "limits": (["INTERIM_20D_WARMUP is not the full rule. Twenty sessions is one month: the ranking follows last month's move and "
                          "changes faster than the 63-session ranking will. It is a different rule and equally untested."]
                         if wl["ranking_mode"] not in (screen.FULL_RULE, screen.NO_RULE) else []) + [
                         "An untested screen: no backtest supports this ranking. It narrows what to look at.",
                         "POST_EARNINGS is a date tag. Implied volatility is not measured.",
                         "Opening-range levels do not exist before the open: read them off your chart and type them into the plan.",
                         "The premium stop is checked only against the marks you record."]}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"watchlist_{for_session.isoformat()}.json").write_text(json.dumps(report, indent=1))
    (out_dir / f"watchlist_{for_session.isoformat()}.md").write_text(render(report))
    return report


def _comparison_line(c: Mapping[str, Any]) -> str:
    head = "Your exits against the 1.5 x ATR trail (a personal discipline metric, not evidence; no trial is registered):"
    n = c.get("settled_trades_used")
    if not n:
        return f"{head} no closed trade is settled yet."
    return (f"{head} {n} settled trade(s); your exits {c['mean_manual_atr']:+.2f} ATR, the trail {c['mean_baseline_atr']:+.2f} ATR, "
            f"difference {c['mean_difference_atr']:+.2f} ATR; your exit was better in {c['manual_exit_better_in']} of {n}. "
            "Fewer than about 30 trades cannot tell the two apart.")


def render(r: Mapping[str, Any]) -> str:
    how, mode = r["ranking_rule"], r["ranking_mode"]
    lines = [f"# CYBORG-LEADER-v1 watchlist for {r['for_session']} (bars to the close of {r['as_of_session']})", "",
             f"Label: {r['evidence_label']}. Ranking: {mode}. Sleeve {r['sleeve']}. {r['counts']['liquid']} liquid common stocks, "
             f"{r['counts']['in_uptrend']} in an uptrend, {r['counts']['shown']} shown.", ""]
    switch = f" The full rule takes over at 64 stored sessions: the list for {r['full_rule_first_list_for']}." if r.get("full_rule_first_list_for") else ""
    if mode == screen.NO_RULE:
        lines += [f"**Warm-up incomplete: {r['sessions_in_window']} sessions stored. The interim ranking needs 21 and the full rule 64. "
                  f"No ranking yet.**{switch}", ""]
    elif mode != screen.FULL_RULE:
        lines += [f"**{mode}: {r['sessions_in_window']} sessions stored, so this is the interim warm-up ranking, not the full rule.** "
                  f"Ranked on the {how['rs_lookback']}-session return among liquid names, with close > SMA{how['sma_fast']} > "
                  f"SMA{how['sma_slow']}.{switch}", ""]
    if r["watchlist"]:
        lines += [f"| # | Ticker | Close | {how['rs_lookback']}-session return | RS pct | Prior high | Prior low | ATR20 | 1.5x ATR | Tags | Earnings |",
                  "|---|---|---|---|---|---|---|---|---|---|---|"]
        for w in r["watchlist"]:
            e = w["earnings"]
            lines.append(f"| {w['rank']} | {w['ticker']} | {w['close']:.2f} | {w['rs_return_pct']:+.1f}% | {w['rs_percentile']:.1f} | "
                         f"{w['prior_day_high']:.2f} | {w['prior_day_low']:.2f} | {w['atr20']:.2f} | {w['atr_trail_distance']:.2f} | "
                         f"{', '.join(w['tags']) or '-'} | last {e['last_release'] or 'unknown'}; {e['pre_earnings']} |")
        lines.append("")
    lines += [f"## Open trades ({r.get('book', 'LIVE').lower()} journal)", ""]
    if not r["open_trades"]:
        lines += ["None.", ""]
    for o in r["open_trades"]:
        lines += [f"- **{o['trade_id']} {o['contract']}** x{o['open_contracts']} ({o['mode']}): {o['days_to_expiry']} days to expiry, exit by "
                  f"{o['exit_by']}; invalidation {o['invalidation_level']}, premium stop {o['premium_stop']}"
                  + (f"; last close {o['last_close']}" if "last_close" in o else "")]
        lines += [f"  - ACTION: {a}" for a in o["actions"]] + [f"  - note: {a}" for a in o["reminders"]]
    if r["violations_recorded_now"]:
        lines += ["", "Violations written to the journal in this run: " + "; ".join(r["violations_recorded_now"])]
    s = r["scorecard"]
    lines += ["", f"## Discipline scorecard ({s['book'].lower()} trades)", "",
              f"Closed {s['counts']['closed']}, open {s['counts']['open']}, rejected plans {s['counts']['rejected_plans']}. "
              f"Expired worthless {s['expired_worthless']}. Violations {s['violations'] or 'none'}. "
              f"Sessions held without a mark {s['sessions_held_without_a_mark']} of {s['sessions_held']}. "
              f"Exits below the premium stop {s['exits_below_the_premium_stop']}. Entry flags {s['entry_flags'] or 'none'}.",
              f"{_comparison_line(s['comparison'])} Baseline settlement of closed trades: {r['forward_trial_settlement']}.",
              "", "## Limits", ""] + [f"- {x}" for x in r["limits"]]
    return "\n".join(lines) + "\n"


def plan_inputs(cfg: Mapping[str, Any], now: datetime, ticker: str, expiry: date, *, root: Path = data.DATA, out_dir: Path = REPORTS,
                network: bool = True, rows: Optional[list] = None, http: Any = None, ua: Optional[str] = None,
                finnhub: Optional[Callable[[str, date], Optional[date]]] = None) -> dict[str, Any]:
    """What journal.plan needs from the store for one ticker: the reference list, the levels as of the last completed
    session, the pre-earnings warning for this expiry, and the ticker's rank on today's list with the rule that ranked it."""
    sym = ticker.upper()
    ref = data.load_reference(root)
    if ref is None:
        raise data.DataError("no reference list in the store: run the morning command first")
    days, for_session = window(cfg, now, rows=rows)
    today = now.astimezone(rules.ET).date()
    session = today if rules.is_session(today, cfg) else for_session
    lv, warn, rank, ranking = None, None, None, None
    if universe.exclusion_reason(sym, ref[0], cfg) is None:
        need = days[-(int(cfg["screen"]["atr_window"]) + 1):]
        panel = data.load_panel(need, cfg, root=root, today=now.date(), rows=rows)       # refuses a store that is behind
        t = len(need) - 1
        lv = screen.levels(screen.adjust_splits(panel, data.load_splits(root), t), t, sym, cfg)
        e = _earnings_rows([sym], ref[0], cfg, session, now, root=root, network=network, http=http, ua=ua, finnhub=finnhub)[sym]
        cross = date.fromisoformat(e["cross_check"]) if e["cross_check"] else None
        warn = earnings.expiry_warning(e["tag"], expiry, cfg, cross, session)
        path = out_dir / f"watchlist_{session.isoformat()}.json"
        if path.exists():
            listed = json.loads(path.read_text())
            rank = next((w["rank"] for w in listed["watchlist"] if w["ticker"] == sym), None)
            ranking = listed.get("ranking_mode") if rank is not None else None      # which rule ranked it: full or interim
    return {"reference": ref[0], "levels": lv, "earnings": warn, "watchlist_rank": rank, "watchlist_ranking": ranking}
