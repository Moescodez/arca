"""FLOWTREND-CL-v1 (Sleeve B): freeze the spec and the EIA fallback calendar, then register.

    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_freeze.py            # dry run: prints the spec
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_freeze.py --write    # calendar, SPEC_v1.json, sha256
    OMP_NUM_THREADS=1 .venv/bin/python scripts/research/flowtrend_cl_freeze.py --register # main session only, after the
                                                                                          # owner approves registration

Opens no price data and makes no network call. --register writes two registry rows: the experiment registration
(FLOWTREND-CL-v1) and the dataset acquisition registration (DATA-DATABENTO-CL-FLOWTREND-DISC-v1). Neither is a
purchase approval: scripts/research/flowtrend_cl_fetch.py refuses to fetch until PURCHASE_APPROVAL is recorded there.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.research import flowtrend_cl as ft  # noqa: E402

DOC = ROOT / "docs/research/flowtrend_cl"
SPEC = ROOT / ft.SPEC_REL
CALENDAR = ROOT / ft.CALENDAR_REL
SOURCE = "scripts/research/flowtrend_cl_freeze.py"
CODE = ["src/research/flowtrend_cl.py", "scripts/research/flowtrend_cl_stage0.py", "scripts/research/flowtrend_cl_run.py",
        ft.FETCH_REL, SOURCE, "tests/test_flowtrend_cl.py"]
OWNER = ("Owner 2026-12-08: 'Build and freeze FLOWTREND-CL-v1 as repaired. Have quant-engineer build the engine, roll "
         "handling, fallback EIA calendar (skipping Wednesday mornings and holiday-week Thursday mornings from "
         "09:00-11:15 ET), same-trend comparison entries, and counts-only gate on synthetic bars only'")
QUOTE = {"date": "2026-12-08", "usd": 25.23, "records": 6_911_222, "limit_usd": 26.50,
         "source": "reports/research/green_team_2026-12-08/DATABENTO_CL_DISCOVERY_QUOTES.json (free metadata endpoints)"}
DATA = {"vendor": "Databento", "dataset": "GLBX.MDP3", "schema": "ohlcv-1m", "symbols": "CL.v.0,CL.v.1",
        "stype_in": "continuous", "start": ft.DATA_START, "end_exclusive": ft.DATA_END_EXCLUSIVE}
LICENCE = ("Databento licence reading (reports/research/green_team_2026-12-08/DATABENTO_LICENCE_CHECK.md, databento.com "
           "pages read 2026-12-08): personal internal research with no redistribution is permitted on a reasonable "
           "reading of the User Agreement (1.1, 1.5(e)); use ends at termination (9.3). The question to Databento about "
           "later trading a funded account on this research is unsent. Private, gitignored, never uploaded.")
RED_TEAM = {"file": "reports/research/flowtrend_cl/RED_TEAM_PRE_REG_v1.md",
            "reviewed_spec_sha256": "fafe9fdb1b526a249d929d98bc03bd5873630f2930bd304f461c413e9340bf7d",
            "verdict": "FIX-BEFORE-FREEZE",
            "status": "fixes applied by the main session's instruction, not re-reviewed (owner: one pass)",
            "fixes": ["statistic: t_adjusted with the shared-twin SE inflation; the verdict reads it",
                      "gate: N_tw = n^2 / sum w_s^2 on twin candidates; the thinned distinct-bar count is report-only",
                      "power.expected: calendar-exact set for the frozen EIA variant; the repair set marked superseded",
                      "session calendar: April 2020 labelled an ex-post exclusion",
                      "EIA: the owner's literal rule frozen in the owner's words, with the dead-row label",
                      "G3 line", "fetch: string-literal approval, refuse HTTP 206 or x-warning, compression=none",
                      "loader: instrument_id span over 400 calendar days and missing columns fail closed",
                      "run report from the saved ledger: net R and d by fill kind, deflated Sharpe at 1 and 5 configurations",
                      "purchase text names the licence reading; the funded-account question is unsent"]}
OPEN_POINTS = [
    "EIA variant: the owner's literal rule is frozen by the main session's decision, pending the owner's confirmation at "
    "registration. The wide alternative (Thursday and Friday of a holiday week lose the whole window) is the one-line "
    "change EIA_VARIANT = 'wide' in the engine and needs a re-freeze before registration.",
    "Rows between 17:00 and 18:00 ET are dropped and counted (Globex energy traded to 17:15 ET before the 60-minute "
    "break; the spec defines the trade date as 18:00-17:00). Alternative: give them to the ending trade date.",
    "Juneteenth: 2021-06-18 is treated as a federal holiday (not a decision session). It was signed into law on "
    "2021-06-17 and CME traded normally.",
    "Fill minute: the target rule (close a tick beyond the target, stop not reached) is applied to every fill minute, "
    "as the brief states it. replay_resting_limit_v2 applies it to THROUGH fills only, so this is stricter.",
    "Eligibility also requires the risk unit to exist (14 prior trade dates with a true range). Not stated in the brief.",
    "A clean signal with fewer than 10 twin candidates in all history is dropped and counted, and still consumes "
    "spacing. n in the stage-0 gate and the direction-only baseline use the signals left after that drop.",
    "Equal prior-day volume: the held contract is kept if it is among the leaders, else the lowest instrument_id.",
    "Irregular roll (the old contract has no rows on d-1): the gap uses the old contract's most recent last close; "
    "counted in stage 0.",
    "Exits when a minute is missing: the time exit is the open of the first minute at or after fill + 90; if the 14:25 "
    "minute does not exist, the position is flat at the last traded close before it.",
    "Sharpe (cost fragility) is defined here as the daily sum of net R over evaluated sessions, x sqrt(252).",
    "Block bootstrap: blocks are consecutive runs of 20 eligible sessions from the evaluation start, empty blocks are "
    "kept, each resample is a ratio of sums. The shared-twin covariance it omits is carried by the SE inflation "
    "sqrt(1 + P / N_eff); the red team's 1,000-seed size check of that adjustment was not run.",
    "Hash pin of the fetch script: the single line 'PURCHASE_APPROVAL = ...' is normalised to None before hashing, so "
    "recording the owner's purchase approval there does not break the pin. Every other byte is pinned, and fetch "
    "refuses unless that line parses as a plain non-empty string literal.",
    "instrument_id uniqueness across 2010-2021 (including the 2017 MDP 3 migration) is NOT VERIFIED. The loader fails "
    "closed if any id spans more than 400 calendar days; a failure after purchase forces v2.",
    "Stage 0 stops before counting any signal when the roll count is outside 110-150.",
    "Under OWNER_DECIDES the run script needs a research_decision row named FLOWTREND-CL-v1-STAGE0-OWNER-GO, written "
    "by the main session with the owner's words. The name is set here.",
    "Twin bars may include earlier signal bars, and twins ignore spacing (each is an independent hypothetical trade).",
    "Raw file format (ts_event, instrument_id, open, high, low, close, volume with pretty_px and pretty_ts under "
    "continuous symbology) is NOT VERIFIED against a real file: no bar was opened. The loader fails closed on a "
    "missing column, an off-grid price or an unscaled price.",
    "The deflated Sharpe in the run report uses the house function src/research/deflated_sharpe.py, which is not "
    "hash-pinned here; it is report-only.",
]


def sha(p: Path) -> str:
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def calendar_text() -> str:
    return json.dumps(ft.calendar_document(), indent=1) + "\n"


def calendar_arithmetic() -> dict:
    """Calendar-only counts over the bought window (no bars), for both EIA variants: decision dates by rule, decision
    bars removed, and the expected signals and trades at the halved MNQ proxy rate."""
    start, end = date.fromisoformat(ft.DATA_START), date(2021, 6, 30)
    days = [start + timedelta(k) for k in range((end - start).days + 1)]
    decision = {d.isoformat() for d in days if ft.non_decision_reason(d) is None}
    slots = ft.PARAMS.slots
    total = len(decision) * len(slots)
    signals = (len(decision) - ft.PARAMS.eval_warmup) * 0.231

    def variant(name: str) -> dict:
        rows = [r for r in ft.eia_fallback_calendar(start, end, ft.eia_rule(name)) if r["date"] in decision]
        removed = len({(r["date"], s) for r in rows for s in slots if ft._mod(r["skip_from"]) <= s <= ft._mod(r["skip_until"])})
        delayed = [date.fromisoformat(r["date"]).weekday() for r in rows if r["reason"].startswith("holiday week")]
        left = signals * (1 - removed / total)
        return {"decision_bars_removed": removed, "share_removed": round(removed / total, 4),
                "holiday_week_thursdays_on_decision_dates": delayed.count(3),
                "holiday_week_fridays_on_decision_dates": delayed.count(4),
                "expected_signals": round(left), "expected_trades_at_80pct_fill": round(left * 0.8)}

    return {"decision_dates_by_rule": len(decision), "decision_bars": total, "expected_signals_before_eia": round(signals),
            "frozen_variant": ft.EIA_VARIANT, "variants": {name: variant(name) for name in ft.EIA_VARIANTS},
            "note": "Calendar arithmetic only. Uses the halved MNQ proxy rate 0.231 and assumes signals fall evenly over "
                    "decision bars and that the first 120 decision dates are the warm-up; neither is measured."}


def acquisition_payload(digest: str) -> dict:
    return {"instrument": "CL", "sleeve": ft.SLEEVE, "for": ft.ID, "spec_sha256": digest, **DATA,
            "quoted_usd": QUOTE["usd"], "quoted_records": QUOTE["records"], "quote_date": QUOTE["date"],
            "limit_usd": QUOTE["limit_usd"], "folder": ft.RAW_REL,
            "purchase": "NOT approved by this row. scripts/research/flowtrend_cl_fetch.py refuses until its "
                        "PURCHASE_APPROVAL records the owner's words, re-quotes first and refuses above the limit.",
            "not_bought": "The validation half 2021-07-01..2026-06-30 stays unbought and unopened.",
            "licence": LICENCE}


def build_spec() -> dict:
    p = ft.PARAMS
    exact = calendar_arithmetic()
    frozen, other = exact["variants"][ft.EIA_VARIANT], exact["variants"]["wide" if ft.EIA_VARIANT == "literal" else "literal"]
    need = math.ceil(441 / ft.GATE["assumed_fill_rate"])
    return {
        "id": ft.ID, "version": 1, "sleeve": ft.SLEEVE, "partition": "discovery only",
        "status": "FROZEN on synthetic bars only. No CL bar was opened, nothing was bought, nothing is registered. "
                  "The owner approved the build (2026-12-08); registration and the data purchase are NOT approved.",
        "owner_instruction": OWNER,
        "design_sources": ["reports/research/green_team_2026-12-08/GREEN_BUILDS.md (rule F)",
                           "reports/research/green_team_2026-12-08/RED_TEAM_INTEGRITY.md (required fixes)",
                           "reports/research/green_team_2026-12-08/GREEN_REPAIR_FLOWTREND_CL.md (repaired design)"],
        "precedent": "docs/research/DEAD_ENDS.md, 'commodity intraday momentum' row: owner ruling 2026-12-08 'Approved to "
                     "reopen strictly for FLOWTREND-CL-v1'. Registry on 2026-12-08: 0 FLOWTREND events.",
        "hypothesis": "On CL, a 30-minute push with volume and absolute momentum each between the 60th and 95th percentile "
                      "of the same clock slot, in the direction of the common 1h and 4h trend, continues for up to 90 "
                      "minutes by more than a same-trend entry at the same clock slot on other sessions.",
        "data": {**DATA, "quote": QUOTE, "folder": ft.RAW_REL + " (gitignored, private, never uploaded)",
                 "chunks": "calendar years, scripts/research/flowtrend_cl_fetch.py CHUNKS", "acquisition_id": ft.ACQUISITION,
                 "format": "ts_event is the minute's start in UTC; instrument_id; OHLC in dollars (pretty_px); volume",
                 "guards": ["protected.assert_permitted('CL', first date, last date) on every chunk and on the joined frame",
                            f"every ts_event < {ft.DATA_END_EXCLUSIVE}, checked on the timestamp column before any price "
                            "column of a chunk is parsed; fail closed",
                            "every raw chunk must match its acquisition receipt (sha256) in the registry",
                            f"every chunk must carry the columns {list(ft.RAW_COLUMNS)}; fail closed with a clear message",
                            f"no instrument_id may span more than {ft.MAX_INSTRUMENT_SPAN_DAYS} calendar days between its "
                            "first and last row (id reuse would defeat the no-roll-back rule); fail closed"],
                 "purchase": {"approved": False, "licence": LICENCE,
                              "fetch_refuses_unless": ["the PURCHASE_APPROVAL line parses (ast.literal_eval) to a non-empty "
                                                       "string", "the frozen pins match", "both registry rows exist for "
                                                       "this spec", "the window passes protected.py and ends at the frozen "
                                                       "end time", f"a fresh quote is at or below ${QUOTE['limit_usd']:.2f}"],
                              "chunk_refused_on": "HTTP 206 or any x-warning header; nothing of that chunk is kept",
                              "request": "compression=none, encoding=csv, pretty_px, pretty_ts, map_symbols"},
                 "labels": ["CL prices with MCL costs is a proxy: MCL was listed in 2021-07, after the window",
                            "MDP 2 era before 2017-05-21",
                            "Databento continuous prices are unadjusted, and `.v` ranks by the previous day's volume "
                            "(vendor documentation); Arca computes the held contract itself",
                            "The validation half 2021-07-01..2026-06-30 stays unbought and unopened"]},
        "clock": {"timezone": "America/New_York (zoneinfo)", "trade_date": "Globex session, 18:00 ET of the previous "
                  "calendar day to 17:00 ET", "tick": ft.TICK, "mcl_usd_per_tick": ft.TICK_USD_MCL,
                  "arithmetic": "integer ticks; additive only, no ratio of prices anywhere"},
        "held_contract": {
            "rule": "For trade date d, the instrument_id with the higher total volume on trade date d-1 among those "
                    "present; a change is allowed only to an instrument never held before (no roll-back). Computed by "
                    "Arca from instrument_id, not taken from the vendor's rank.",
            "missing": "If the held instrument has no rows on d, the session is ineligible and counted.",
            "roll_gap": "new minus old last close of d-1, in ticks, added to a cumulative offset from d on. Trend and "
                        "ATR state use raw price minus the offset as of each date, which equals adding the gap to the "
                        "carried state. Limits, stops and targets use raw prices of the held contract.",
            "stage0_stop": "roll count outside 110-150 over the window stops stage 0 (about 12 a year expected)"},
        "session_calendar": {"not_decision_sessions": ["weekends", "US federal holidays (observed)", "Good Friday",
                                                       "the day after Thanksgiving", "24 December",
                                                       "trade dates 2020-04-20, 2020-04-21, 2020-04-22"],
                             "note": "By rule. The holiday rules are known in advance. Trade dates 2020-04-20..22 are an "
                                     "ex-post exclusion (hindsight), not known in advance, affecting at most 6 signals. "
                                     "EMA and ATR state keep updating through all these dates."},
        "bars": {"five_minute": "from held-contract minutes, stamped at bar end; a bar exists if it has a minute",
                 "W": "the six 5-minute bars ending at t; all six must exist",
                 "V30": "volume in W summed over BOTH contracts (every row in the 30 minutes)",
                 "M30": "close(t) - open of W's first bar, held contract"},
        "decision_slots": {"first": "09:00", "last": "13:30", "step_minutes": 5, "count": len(p.slots)},
        "eia_fallback": {
            "variant": ft.EIA_VARIANT, "rule": ft.EIA_RULE, "calendar": ft.CALENDAR_REL,
            "owner_words": ft.EIA_OWNER_WORDS,
            "decision": "The owner's literal rule, frozen by the main session's decision, pending the owner's "
                        "confirmation at registration.",
            "a": "Every Wednesday: bar ends 09:00-11:10 are skipped; decisions resume at 11:15.",
            "b": "Thursday of any week with a federal holiday Monday-Thursday: bar ends 09:00-11:10 are skipped; "
                 "decisions resume at 11:15. No Friday rule.",
            "label": ft.EIA_LITERAL_LABEL + " Fallback by rule, not a release archive: shutdown or weather delays are not "
                     "captured. One-off federal closures (for example the 2018-12-05 day of mourning, a Wednesday) are "
                     "not in the rule.",
            "effect": "Skipped bars are not decision bars, leave the rank history, and are ineligible as twins.",
            "alternative_not_frozen": {"variant": "wide", "holiday_week": ft.EIA_HOLIDAY_WEEK_WIDE,
                                       "rule": "Thursday AND Friday of a holiday week lose the whole decision window "
                                               "(Wednesday keeps rule a). One-line change EIA_VARIANT = 'wide'; a "
                                               "re-freeze before registration, or a new versioned id after it."},
            "calendar_arithmetic": exact},
        "ranks": {"lookback": p.rank_lookback, "definition": "for slot t, the previous 40 eligible sessions at that slot "
                  "(decision session, held contract, R defined, bar not EIA-skipped, W complete), all 40 required. rankV "
                  "= share of those V30 strictly below today's; rankM likewise on |M30|.",
                  "signal": "0.60 <= rankV < 0.95 and 0.60 <= rankM < 0.95 and sign(M30) = D != 0 (integer counts: "
                            "24..37 of 40)"},
        "trend_D": {"state": "+1 when the last completed bar's close > EMA20 > EMA50 and EMA50 > its value 3 bars "
                             "earlier; mirror for -1; else 0. EMA = pandas ewm(span, adjust=False). 53-bar warm-up "
                             "(state 0 on the first 52 bars, as in research_workbench).",
                    "bars": "1h = clock-hour bars; 4h = bars anchored 18:00 ET (18-22, 22-02, 02-06, 06-10, 10-14, "
                            "14-17 stub); held contract, roll-adjusted",
                    "as_of": "a bar is usable at decision time t only if its end <= t",
                    "D": "the common sign of the 1h and 4h states, else 0"},
        "risk_unit": {"atr": "ATR14 = mean true range of the prior 14 trade dates (full Globex trade date, held "
                             "contract, roll-adjusted previous close)",
                      "R_ticks": "max(20, ceil(0.30 x ATR14 / 0.01))", "gates_v3_G2": "floor at 0.30 x ATR14 >= 0.25",
                      "mcl_contracts_info": "floor(400 / R_ticks) at $1 a tick; information only"},
        "spacing": "One position; the next decision is at least 120 minutes after the previous signal's time; at most 2 "
                   "signals a session. Unfilled signals still consume both.",
        "execution": {
            "model": "replay_resting_limit_v2 semantics, re-implemented in src/research/flowtrend_cl.py",
            "why_not_the_engine": "the frozen engines hard-code index-futures hours, the $250 cap and the Topstep account",
            "mirrored": ["src/backtest/replay_resting_limit.py lines 65-71 (fill at the open or one tick through)",
                         "lines 119-122 (target already through at the open)",
                         "lines 125-140 (fill-minute target needs the close a tick beyond it)",
                         "src/backtest/replay_engine.py lines 650-665 (touch stop, gap stop at the open, stop first "
                         "when a minute holds both, target one tick through)"],
            "entry": "Limit L = signal close, resting for the five minutes starting at t. A minute fills if it opens at "
                     "or through L in our favour, or trades at least one tick through L. Fill price is L in both cases.",
            "stop_target": "stop = L -/+ R, target = L +/- 2R. Stop triggers on touch; a gap through the stop exits at "
                           "that minute's open. Target needs one tick through.",
            "fill_minute": "a target counts only if the close is at least one tick beyond it and the stop was not "
                           "reached; stop reached in the fill minute = stop",
            "later_minutes": "any minute with both stop and target = stop first",
            "time": "time exit at the open of the first minute >= fill time + 90 minutes; forced flat at the open of the "
                    "14:25 minute (or the last traded minute's close before it if data ends). No order rests past 14:25.",
            "differences_from_engine": ["fill price is always L (the engine fills at-open orders at open + slip, capped "
                                        "at L)", "the fill-minute rule covers at-open fills too",
                                        "no per-exit slippage tick: cost is flat per round trip"]},
        "costs": {"ticks_per_round_trip": p.cost_ticks, "composition": "2.12 commission + 1 tick slippage a side (MCL)",
                  "stress_ticks": p.stress_cost_ticks, "stress": "double slippage", "result_unit": "R = ticks / R_ticks"},
        "twins": {"rule": "For each clean signal (session s, slot t, side D): every bar at slot t in the previous 120 "
                          "eligible sessions whose own D state equals D; if fewer than 10, extend further back until 10; "
                          "fewer than 10 in all history = signal dropped and counted.",
                  "properties": "No seed, no sampling, no conditioning on anything after the twin bar. Each twin is an "
                                "independent hypothetical trade with the identical limit, stop, target, time exit, flat "
                                "and cost, and its own session's R.",
                  "evaluation_start": "the 121st eligible session"},
        "statistic": {"d": "for each filled signal trade, its net R minus the mean net R of its filled twins (no filled "
                           "twin = dropped and counted)",
                      "t_unadjusted": "mean(d) / SE_boot, SE_boot from a block bootstrap over 20-session blocks",
                      "weights": "w_s = sum of 1/K_i over the paired signals with a filled twin in session s, K_i = that "
                                 "signal's filled twins; N_eff = P^2 / sum of w_s^2, P = number of pairs",
                      "t_adjusted": "mean(d) / (SE_boot x sqrt(1 + P / N_eff)). The verdict uses t_adjusted; both are "
                                    "reported.",
                      "why": "Signals within 120 sessions share twin sessions, and 20-session blocks drop that "
                             "covariance (red team, check 6).",
                      "resamples": p.resamples, "seed": p.seed, "block_sessions": p.block_sessions},
        "baseline": "Direction only, per clean signal: enter at the open of the first minute after t, hold 90 minutes, "
                    "no stop or target, flat 14:25, same R and cost.",
        "verdict": {"SUPPORTED_IN_DISCOVERY": "t_adjusted >= 3.0 AND mean net R of filled rule trades > 0 AND that mean > the "
                                              "baseline's mean net R over all clean signals",
                    "otherwise": "NOT_ESTABLISHED", "note": "Discovery support is not validation."},
        "stage0": {"what": "Outcome-blind and recorded once. Reads nothing after a signal bar: no fills, exits or later "
                           "prices. It is given the decision table only, prepared without minute paths, with the "
                           "simulator locked.",
                   "reports": ["eligible sessions", "clean signals n by year, side and slot", "twin candidates and N_tw",
                               "report only: distinct twin bars across all signals, thinned within a session to >= 120 "
                               "minutes apart",
                               "R_ticks quantiles", "decision bars removed by the EIA rule",
                               "ineligible-session and roll counts"],
                   "gate": {**ft.GATE, "formula": "delta50 = 4.2 x sqrt(1/(0.8 n) + 1/N_tw)",
                            "N_tw": "n^2 / sum of w_s^2 on twin CANDIDATES: w_s = sum of 1/K_i over the clean signals "
                                    "counted in n that have a twin candidate in session s, K_i = that signal's candidates",
                            "RUN": "delta50 <= 0.20R", "WITHDRAW": "delta50 > 0.25R: WITHDRAWN, NOT TESTED, zero outcome "
                            "trials, bars kept", "OWNER_DECIDES": "between, with no rule change"},
                   "record": f"research_decision {ft.STAGE0_EVENT}"},
        "run_report": ["fill count and unfilled signals first", "net R mean, d, t_adjusted and t_unadjusted, baseline",
                       "by year and side", "Sharpe at 4.12 and 6.12 ticks, labelled cost-fragile when the drop exceeds 30%",
                       "report-only neighbours",
                       "report-only, from the saved ledger: net R and d by fill_kind (AT_OPEN against THROUGH)",
                       "report-only, from the saved ledger: deflated Sharpe of filled trades' net R at 1 and at 5 "
                       "configurations (src/research/deflated_sharpe.dsr, Bailey and Lopez de Prado)"],
        "neighbours_report_only": {**ft.NEIGHBOURS, "rule": "They never enter the verdict. Choosing one afterwards is a "
                                   "new, counted trial."},
        "power": {"per_trade_sd_R_assumed": 1.4, "t_required": p.t_min,
                  "even_chance_at_0_20R": "441 x (1 + n / N_tw) trades, 441 = (3.0 x 1.4 / 0.20)^2",
                  "expected": f"{exact['decision_dates_by_rule']:,} decision dates by rule - {p.eval_warmup} = "
                              f"{exact['decision_dates_by_rule'] - p.eval_warmup:,} x 0.231 = "
                              f"{exact['expected_signals_before_eia']} signals; {frozen['expected_signals']} after the "
                              f"frozen ({ft.EIA_VARIANT}) EIA rule, which removes {frozen['share_removed']:.2%} of decision "
                              f"bars; {frozen['expected_trades_at_80pct_fill']} trades at an assumed 80% fill. Calendar "
                              f"arithmetic on the frozen rules; the other variant would give {other['expected_signals']} "
                              f"signals and {other['expected_trades_at_80pct_fill']} trades.",
                  "run_requirement": f"RUN needs n >= {need} at an assumed 80% fill before the twin term; expected stage-0 "
                                     "verdict OWNER_DECIDES",
                  "superseded": "Green Repair set, SUPERSEDED: 2,790 sessions - 120 = 2,670 x 0.231 = 617 signals, about "
                                "547 after an EIA rule removing 11.3% of decision bars, about 438 trades at 80% fill. It "
                                "used 252 sessions a year and a different EIA cost; it is not this spec's arithmetic.",
                  "label": "0.231 is a halved MNQ proxy count (FLOWTREND_CENSUS_MNQ_v1.json), not a CL frequency.",
                  "gates_v3_G3": "Met only by stage 0; registration precedes the count by owner exception; WITHDRAW "
                                 "closes the registration unrun.",
                  "calendar_exact": exact},
        "red_team_review": RED_TEAM,
        "params": asdict(p), "n_trials": 1, "registry_ids": [ft.ID],
        "calendar": {"file": ft.CALENDAR_REL, "sha256": hashlib.sha256(calendar_text().encode()).hexdigest()},
        "code_sha256": {rel: (ft.approval_normalised_sha(ROOT / rel) if rel == ft.FETCH_REL else sha(ROOT / rel)) for rel in CODE},
        "code_sha256_note": f"{ft.FETCH_REL} is hashed with its PURCHASE_APPROVAL line normalised to None.",
        "open_points": OPEN_POINTS,
        "broker_execution_enabled": False,
    }


def register() -> int:
    from src.backtest.gold import registry_events as events
    from src.research.experiment_registry import read_registry, register_experiment
    spec, digest = ft.verify_pins(ROOT)
    if any(r.get("event_type") == "experiment_registration" and r.get("strategy_id") == ft.ID for r in read_registry()):
        raise SystemExit(f"{ft.ID} is already registered; a change needs a new versioned id")
    new = register_experiment(
        hypothesis=spec["hypothesis"], strategy_id=ft.ID, spec_sha256=digest,
        parameters={"sleeve": ft.SLEEVE, "trials": 1, "stage0_first": True, "gate": spec["stage0"]["gate"],
                    "params": spec["params"], "eia_variant": spec["eia_fallback"]["variant"],
                    "eia_rule": spec["eia_fallback"]["rule"],
                    "calendar_sha256": spec["calendar"]["sha256"], "acquisition": ft.ACQUISITION},
        instrument="CL (GLBX.MDP3 CL.v.0, CL.v.1; MCL costs, proxy)", timeframe="5m",
        partition=f"discovery {ft.DATA_START}..{ft.DATA_END_EXCLUSIVE} (exclusive); validation 2021-07-01..2026-06-30 unbought",
        status="registered", timestamp=datetime.now(timezone.utc).isoformat(timespec="seconds"), source=SOURCE)
    print(ft.ID, "registered" if new else "already registered")
    row = events.record("dataset_acquisition_registration", ft.ACQUISITION, acquisition_payload(digest), source=SOURCE)
    print(ft.ACQUISITION, "recorded", row["event_id"][:12])
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--register", action="store_true")
    args = ap.parse_args()
    if args.register:
        return register()
    if SPEC.exists():
        raise SystemExit("SPEC_v1.json exists: the spec is frozen; a change needs v2")
    if CALENDAR.exists() and CALENDAR.read_text() != calendar_text():
        raise SystemExit(f"{ft.CALENDAR_REL} exists and differs from the rule in the engine")
    text = json.dumps(build_spec(), indent=1) + "\n"
    if not args.write:
        print(text)
        print("dry run: nothing written")
        return 0
    DOC.mkdir(parents=True, exist_ok=True)
    CALENDAR.write_text(calendar_text())
    SPEC.write_text(text)
    SPEC.with_suffix(".sha256").write_text(f"{sha(SPEC)}  SPEC_v1.json\n")
    print("calendar:", sha(CALENDAR))
    print("frozen:", sha(SPEC))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
