"""The paper week (owner, 2026-12-07): the paper scorecard, two tables one after the other.

Section A, the auto-paper tracker (the registered forward paper trial CYBORG-PAPER-TRACKER-v1): every recorded list
scored on the stored daily bars by the frozen rule in src/cyborg/paper_tracker.py. Until the sample is complete the
table is descriptive and carries no verdict.
Section B, the owner's option paper trades: read from the paper journal (src/cyborg/journal.py). Every entry was filled
at the ask the owner typed and every exit at the bid, at the moment typed. A handful of trades is a record, not a rate.
Nothing here is evidence of an edge, and nothing here places an order.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Optional

from src.cyborg import data, guard, journal, paper_ledger, rules

REPORTS = rules.ROOT / "reports/cyborg/leader_v1"


def tracker(cfg: Mapping[str, Any], now: datetime, *, root: Optional[Path] = None, rows: Optional[list] = None) -> dict[str, Any]:
    """The auto-paper tracker's figures, or why there are none. A refusal is reported, never raised."""
    try:
        return paper_ledger.settle(cfg, now, root=data.DATA if root is None else root, rows=rows)
    except (paper_ledger.TrackerError, data.DataError, PermissionError, ValueError, OSError) as exc:
        return {"status": "OFF", "reason": f"refused: {exc}"}


def scorecard(cfg: Mapping[str, Any], now: datetime, *, journal_path: Optional[Path] = None, root: Optional[Path] = None,
              out_dir: Optional[Path] = None, save: bool = True, rows: Optional[list] = None) -> dict[str, Any]:
    """The scorecard of one book (the paper journal unless another file is named), as of the last stored session.
    The paper book's scorecard starts with the auto-paper tracker's table. `rows` is the registry (read when None).
    It is saved under `out_dir` (reports/cyborg/leader_v1) unless `save` is false."""
    journal_path = journal.PAPER_PATH if journal_path is None else journal_path
    out_dir = (REPORTS if out_dir is None else out_dir) if save else None
    mode = journal.book(journal_path)
    stored = data.stored_sessions(data.DATA if root is None else root)
    as_of = stored[-1] if stored else None
    card = guard.scorecard(journal.state(journal.read(journal_path), cfg), cfg, as_of, mode)
    report = {"id": cfg["id"], "book": mode, "generated_utc": now.isoformat(), "as_of_session": as_of.isoformat() if as_of else None,
              "journal": journal.verify(journal_path), "options": card, "rules_sha256": rules.sha()}
    if mode == "PAPER":
        report["tracker"] = tracker(cfg, now, root=root, rows=rows)
    if out_dir is not None:
        import json
        out_dir.mkdir(parents=True, exist_ok=True)
        stem = f"{mode.lower()}_scorecard_{now.astimezone(rules.ET).date().isoformat()}"
        (out_dir / f"{stem}.json").write_text(json.dumps(report, indent=1))
        (out_dir / f"{stem}.md").write_text(render(report))
    return report


def _options(card: Mapping[str, Any]) -> list[str]:
    o, paper = card["outcomes"], card["book"] == "PAPER"
    buy, sell = ("Ask paid", "Bid sold") if paper else ("Entry price", "Exit price")
    lines = [f"## {'B. Your option paper trades' if paper else 'Your option trades'} ({card['book'].lower()} journal)", ""]
    if paper:
        lines += ["Every entry is filled at the ask you typed and every exit at the bid, at the moment you typed them. The mid is never used.", ""]
    if not o["trades"]:
        return lines + ["No trade entered yet.", ""]
    lines += [f"| Trade | Contract | Qty | Entered | {buy} | Exited | {sell} | Premium return | P&L | R | Reason | Breaches and flags |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for t in o["trades"]:
        row = f"| {t['trade_id']} | {t['contract']} | {t['contracts']} | {t['entry_session']} | {t['entry_price']:.2f} | "
        if t["status"] == "CLOSED":
            row += (f"{t['exit_session']} | {t['exit_price']:.2f} | {t['premium_return_pct']:+.1f}% | ${t['pnl_usd']:,.2f} | "
                    f"{t['r_multiple']:+.2f} | {', '.join(t['exit_reasons'])} | ")
        else:
            row += "open | - | - | - | - | - | "
        lines.append(row + f"{', '.join(t['violations'] + t['flags']) or '-'} |")
    win = f"{o['wins']} of {o['closed']} closed trades made money ({o['win_rate_pct']:.0f}%)" if o["closed"] else "No closed trade yet"
    ret = (f" Mean premium return {o['mean_premium_return_pct']:+.1f}%, median {o['median_premium_return_pct']:+.1f}%, mean R {o['mean_r']:+.2f}."
           if o["closed"] else "")
    c = card["comparison"]
    n = c.get("settled_trades_used")
    trail = (f"{n} settled trade(s): your exits {c['mean_manual_atr']:+.2f} ATR, the trail {c['mean_baseline_atr']:+.2f} ATR, difference "
             f"{c['mean_difference_atr']:+.2f} ATR; your exit was better in {c['manual_exit_better_in']} of {n}" if n
             else "no closed trade is settled yet (a trade is settled by the morning run once the trail has also exited)")
    lines += ["", f"- {win}.{ret}",
              f"- Premium-stop breaches: {card['violations'].get('PREMIUM_STOP_UNACTIONED', 0)} left open after a mark at or below the stop; "
              f"{card['exits_below_the_premium_stop']} exit(s) below the stop price.",
              f"- 7-DTE floor breaches: {card['violations'].get('EXIT_BY_DATE_PASSED', 0)} held past the exit-by date; "
              f"{card['closed_after_exit_by_date']} closed after it. Expired worthless: {card['expired_worthless']}.",
              f"- Invalidation left unacted: {card['violations'].get('INVALIDATION_UNACTIONED', 0)}. Sessions held without a mark: "
              f"{card['sessions_held_without_a_mark']} of {card['sessions_held']}. Plans rejected: {card['counts']['rejected_plans']}.",
              f"- Your exits against the 1.5 x ATR trail, in ATR of the stock ({c['label']}): {trail}.",
              f"- Fill prices corrected after typing: {o['fill_prices_corrected']}.",
              "- A few trades are a record, not a rate: nothing here says which exit is better or what your win rate is.", ""]
    return lines


def _num(value: Any, spec: str, suffix: str = "") -> str:
    return "-" if value is None else f"{value:{spec}}{suffix}"


def _tracker(t: Mapping[str, Any]) -> list[str]:
    lines = ["## A. Auto-paper tracker: the system's own list (CYBORG-PAPER-TRACKER-v1)", ""]
    if t.get("status") != "ON":
        return lines + [f"Off: {t.get('reason')}.", ""]
    rep, e = t["report"], t["report"]["evaluation"]
    counted = [x for x in t["lists"] if x["timely"] and x["in_rule"]]
    lines += [f"Rule: a long entry when the session's high breaks the prior-day high, out at the prior-day low, on a 1.5 x ATR trail, "
              f"or at the week's last close; 5 bps slippage a side. {len(counted)} list(s) counted, scored through "
              f"{t['scored_through'] or 'no session yet'}.", "",
              f"**{e['label']}: {e['primary_entries']} of {e['target']} clear-name entries, {e['usable']} closed.** "
              + ("The table below is descriptive. It carries no verdict and cannot be used to change the screen."
                 if e["label"].startswith("RUNNING") else "This is the registered evaluation; a paper result is development-level at most."), "",
              "| Group | Names | Entries | Breakout rate | Closed | Wins | Win rate | Mean R | Mean R at 10 bps | Mean % | Both levels on entry day |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for name, g in rep["groups"].items():
        lines.append(f"| {name} | {g['candidates']} | {g['entries']} | {_num(g['breakout_rate_pct'], '.0f', '%')} | {g['closed']} | "
                     f"{_num(g.get('wins'), 'd')} | {_num(g.get('win_rate_pct'), '.0f', '%')} | {_num(g.get('mean_r'), '+.2f')} | "
                     f"{_num(g.get('mean_r_stress'), '+.2f')} | {_num(g.get('mean_pct'), '+.2f', '%')} | {g['both_levels_entry_day']} |")
    flat = rep["plain"]["Top 10, all names"]
    clear = rep["plain"]["Clear names"]
    lines += ["",
              f"- Benchmark, plain hold (open to the week's last close, no breakout rule): Top 10 {_num(flat['mean_pct'], '+.2f', '%')} on "
              f"{flat['closed']} name-days ({_num(flat['up_share_pct'], '.0f', '%')} up); clear names {_num(clear['mean_pct'], '+.2f', '%')} on {clear['closed']}.",
              "- Rank accuracy is the gap between the Top-10 rows and the benchmark row, and between rank 1-5 and 6-10. A win rate alone, in "
              "one market week, says nothing about the ranking.",
              f"- Most positions open at once: {rep['max_concurrent_clear']} clear, {rep['max_concurrent_top10']} in the whole Top 10 "
              f"(your Sleeve A limit is 10).",
              f"- Names the tracker could not score (no bar or a split): {rep['groups']['Top 10, all names']['unseen']}. Skipped because the "
              f"name was already in a trade: {rep['groups']['Top 10, all names']['skipped_open_trade']}. Awaiting bars: "
              f"{rep['groups']['Top 10, all names']['pending']}."]
    if rep["lists"]["not_counted"]:
        lines.append(f"- Lists outside the sample (late, or ranked by another rule): {', '.join(rep['lists']['not_counted'])}.")
    if "mean_r" in e:
        lines.append(f"- Evaluation: mean R {e['mean_r']:+.2f} (SD {e['sd_r']:.2f}), one-sided p {e['p_one_sided_rule']:.3f}; against the "
                     f"benchmark, mean weekly difference {_num(e['mean_weekly_difference_vs_pool_r'], '+.2f')}R, p "
                     f"{_num(e['p_one_sided_rank'], '.3f')}. Cost-fragile: {e['cost_fragile']}.")
    for n in rep.get("sensitivity_report_only", []):
        lines.append(f"- Report only, {n['setting']} = {n['value']}{' (frozen)' if n['frozen'] else ''}: mean R {_num(n['mean_r'], '+.2f')} on "
                     f"{n['closed']} closed. The verdict uses only the frozen setting.")
    lines += ["- A verdict needs at least 60 closed clear-name entries from at least 6 entry weeks. Below that the label is "
              "INSUFFICIENT_SAMPLE whatever the figures show, and one week cannot reach it.", ""]
    return lines


def render(r: Mapping[str, Any]) -> str:
    head = "paper scorecard" if r["book"] == "PAPER" else "scorecard"
    j = r["journal"]
    lines = [f"# CYBORG-LEADER-v1 {head} (as of the close of {r['as_of_session'] or 'no stored session'})", "",
             f"Journal: {j['status']}, {j.get('events', 0)} events. Nothing here is evidence of an edge.", ""]
    return "\n".join(lines + (_tracker(r["tracker"]) if "tracker" in r else []) + _options(r["options"])) + "\n"
