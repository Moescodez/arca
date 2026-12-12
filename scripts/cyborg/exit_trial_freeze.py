#!/usr/bin/env python3
"""Freeze, register and (rarely) amend the forward trial CYBORG-LEADER-v1-EXIT-VS-ATR-TRAIL (Sleeve A, one trial).

    .venv/bin/python scripts/cyborg/exit_trial_freeze.py                       # print the spec; write nothing
    .venv/bin/python scripts/cyborg/exit_trial_freeze.py --write               # save the spec and its sha256
    .venv/bin/python scripts/cyborg/exit_trial_freeze.py --register --approval "<the owner's words>" \
        --exception "<the owner's words accepting the proposal checker's NEEDS_WORK flags>"
    .venv/bin/python scripts/cyborg/exit_trial_freeze.py --amend src/cyborg/data.py --reason "..." --approval "<the owner's words>"

The trial opens no historical price data. Its sample is the owner's future live trades, so it is registered before the
first one. --write refuses until the collector has stored real sessions (the code is pinned at the freeze, so it must
have met a real response first), the red-team review is saved, and every file the spec hashes is committed in git
exactly as it stands (two of them can never be amended, so an accidental edit must be recoverable). --register refuses
if the journal already holds a live entry, if the spec or any pinned file has changed, if the owner has not granted
the trial the use of the stored bars, or if the trial is already registered with another spec. --amend records a
defect fix in a pinned plumbing file, with the journal's length and last hash at that moment; the rule files
(src/cyborg/exit_trial.py, scripts/cyborg/exit_trial_run.py) and the config values the trial depends on
(exit_trial.FROZEN_CONFIG) can never be amended, except that the calendar may gain a closure on a date the store
holds no session for.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.cyborg import data, exit_trial, journal, rules  # noqa: E402

STUDY = "CYBORG-LEADER-v1"
SPEC = ROOT / "docs/cyborg/SPEC_CYBORG_EXIT_TRIAL_v1.json"
SHA = ROOT / "docs/cyborg/SPEC_CYBORG_EXIT_TRIAL_v1.sha256"
PROPOSAL = ROOT / "docs/research/proposals/CYBORG_EXIT_VS_ATR_TRAIL_v1.yaml"
RED_TEAM = ROOT / "docs/cyborg/RED_TEAM_PRE_REG_CYBORG_EXIT_TRIAL_v1.md"
APPROVAL = "CYBORG-LEADER-v1-EXIT-TRIAL-OWNER-APPROVAL"
AMENDMENT = "CYBORG-LEADER-v1-EXIT-TRIAL-AMENDMENT"
NEVER_AMENDED = ("src/cyborg/exit_trial.py", "scripts/cyborg/exit_trial_run.py")
PINNED = ("configs/cyborg_leader_v1.json", "src/cyborg/rules.py", "src/cyborg/universe.py", "src/cyborg/screen.py", "src/cyborg/data.py",
          "src/cyborg/journal.py", "src/cyborg/guard.py", "src/cyborg/app.py") + NEVER_AMENDED
FROZEN_CONFIG = exit_trial.FROZEN_CONFIG
PROTECTED = ROOT / "src/data_acquisition/protected.py"      # decides which symbols are guarded; not pinned, its hash is recorded


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _h(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def _rel(path: Path) -> str:
    return str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else path.name


def uncommitted() -> list[str]:
    """The files the spec hashes that git does not hold exactly as they stand on disk (untracked, modified or staged)."""
    paths = [*PINNED, _rel(PROPOSAL), _rel(RED_TEAM)]
    out = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", *paths], capture_output=True, text=True, check=False)
    if out.returncode != 0:
        return [f"git status failed: {out.stderr.strip()[:200]}"]
    return sorted(line[3:].strip() for line in out.stdout.splitlines() if line.strip())


def closures_on_stored_sessions(closures: dict) -> list[str]:
    """Full closures added to the calendar on dates the store holds a session for: the market was open that day."""
    return sorted({d.isoformat() for d in data.stored_sessions()} & set(closures.get("nyse_full_holidays", [])))


def collected() -> int:
    """Sessions in the CYBORG store. The freeze needs at least one: the collector must have met a real response."""
    return len(data.stored_sessions()) if data.load_reference() is not None else 0


def build() -> dict:
    cfg = rules.load()
    b, x = cfg["baseline"], exit_trial
    return {
        "id": x.TRIAL, "version": 1, "study": STUDY, "sleeve": "A", "trials": 1,
        "kind": "Forward comparison of two exit rules on the same entries. No edge is claimed and no strategy can be promoted from it.",
        "question": "On the owner's own long-call entries, do the owner's manual exits capture more or less of the underlying's move than "
                    "a passive 1.5 x ATR trailing stop?",
        "owner_approval": "2026-12-05: 'Forward comparison: Approved — register manual exits vs. 1.5× ATR underlying trail as 1 Sleeve A "
                          "forward trial before the first trade.'",
        "population": {
            "rule": "LIVE trades in data/journal/cyborg_leader_v1.jsonl whose ENTRY line comes after the journal's length at "
                    "registration and was recorded on or before the entry cutoff, in the order of those lines; the first 50. Membership "
                    "and order come from the journal's line numbers and its own clock, never from a typed time. An open trade holds its "
                    "place, so a slow loser cannot be skipped.",
            "journaling_rules": "An entry is journaled on the day of the fill or on the next session, on a contract with 21-45 days "
                                "to expiry on the entry day. A population trade that breaks either rule is unseen (JOURNALED_LATE, "
                                "DTE_OUTSIDE_BAND_AT_ENTRY): otherwise the owner could buy, watch, and decide with hindsight whether "
                                "the trade joins the sample. The journal's own clock decides lateness. One contract holds one open "
                                "trade at a time: a scale-in is a correction of that entry, and an expiry is dated by the journal on "
                                "the contract's expiry date.",
            "max_trades": x.MAX_TRADES, "min_trades": x.MIN_TRADES, "min_entry_weeks": x.MIN_CLUSTERS,
            "entry_cutoff": x.ENTRY_CUTOFF.isoformat(), "paper_trades": "never counted",
            "entry_cutoff_reason": "A 45-day call entered by the cutoff expires by 2027-12-27, so both legs settle before the deadline.",
            "coverage": "Coverage = usable trades / (usable + unseen). At the evaluation the owner's broker activity for the "
                        "period, normalized by scripts/research/owner_fills_normalize.py, is matched to the journal by contract and "
                        "entry day; the matched trades' exits must be the broker's, session by session and contract by contract. "
                        "Every 21-45 DTE long-call round trip on a symbol that is neither on the frozen ban list nor guarded by "
                        "src/data_acquisition/protected.py must have a LIVE trade. Unseen: a round trip with none (also one "
                        "journaled as PAPER, or taken after a rejected plan); a round trip whose trade was journaled too late to be "
                        "in the population (after the cutoff, or after the fiftieth trade and later than the session after its "
                        "entry day); and every population trade the comparison cannot use, whatever the reason: no exit recorded, "
                        "never settled, no stored bar, a split during the trade, a frozen line that settling again does not "
                        "reproduce, an entry or exit the broker does not show the same way, or a broken journaling rule. For a "
                        "settled trade the journal's side of the match is its frozen line, so a later correction cannot move it. "
                        "Fills carry no time of day, so a sale and a new purchase of one contract on one day are one round trip "
                        "at the broker; the journal's trades on that contract are added up to match it.",
            "min_coverage": x.MIN_COVERAGE,
        },
        "legs": {
            "unit": "ATR20 of the underlying: the 20-session simple mean of the true range as of the session before the entry session, "
                    "recomputed from the stored bars when the trade is settled. The figure on the plan is shown to the owner and is not "
                    "used, so a plan journaled late cannot put the entry day inside the unit.",
            "manual": "(contract-weighted underlying price at the owner's exits - underlying price at entry) / ATR20. Every exit counts, "
                      "whatever its reason (reversal sign, premium stop, invalidation, 7-DTE floor, target, expiry): the leg is the owner's "
                      "whole exit process under the CYBORG guardrails.",
            "baseline": {"rule": b["rule"], "atr_multiple": b["atr_multiple"], "slippage_bps_on_the_baseline_exit": b["slippage_bps"],
                         "measure": "(baseline exit price, less slippage - underlying price at entry) / ATR20",
                         "no_data_grace_sessions": b["no_data_grace_sessions"]},
            "frozen_when": "Both legs are written once to the journal as BASELINE_EXIT by the morning run after the owner's own exit, "
                           "when the stored bars reach that exit: the ATR, the entry price, the baseline's exit, and each of the owner's "
                           "exits as typed beside that session's stored close. The trial reads only that line. A correction recorded "
                           "later does not change it. Corrections before and after the line are counted for every population trade.",
            "verified_at_the_evaluation": "Each frozen line is settled again from the journal lines before it and the stored bars up to "
                                          "the session it was computed on. A line that is not reproduced exactly (written by hand, "
                                          "under another rule set, from other bars, or malformed) is not used and its trade is unseen. "
                                          "The same settlement on the values as first typed, corrections ignored, is the cross-check "
                                          "behind the CORRECTION_SENSITIVE flag.",
            "difference": "d = manual - baseline, one value per trade",
        },
        "decision_rule": {
            "test": "two-sided sign-flip test on the mean of d, flipping whole entry weeks (ISO week of the entry session), because "
                    "trades entered in the same week share market days",
            "alpha": x.ALPHA, "draws": x.DRAWS, "seed": x.SEED,
            "unseen_trades_rule": {
                "owner_exits_better": "Stands only when no unseen trade was in the owner's control, and the same test still reaches "
                                      "it after every unseen trade is added with the lowest d among the usable trades, all in one "
                                      "extra entry week.",
                "baseline_better": "Stands only when the same test still reaches it after every unseen trade is added with the "
                                   "highest d among the usable trades, all in one extra entry week.",
                "in_the_owners_control": "Every reason a trade is unseen except a missing stored bar (NO_DATA) and a split "
                                         "(SPLIT_DURING_TRADE): no exit recorded, not settled, a frozen line not reproduced, a "
                                         "broker mismatch, a broken journaling rule, an unjournaled round trip.",
                "why": "Adding the worst trade seen is not a worst case: a trade is hidden because it is worse than the ones shown. "
                       "In a simulation on random numbers (50 trades with no true difference, the k lowest hidden, 600 runs) the "
                       "rule without this condition called the owner's exits better in 10%, 13%, 24% and 53% of runs for k = 1, "
                       "2, 3 and 5 when one trade in ten was a large loss, against 9% with nothing hidden. So the label in the "
                       "owner's favour takes no gap the owner could have made.",
            },
            "labels": {x.LABELS[0]: "p <= 0.10 and mean d > 0, and it holds up under the unseen-trades rule",
                       x.LABELS[1]: "p <= 0.10 and mean d < 0, and it holds up under the unseen-trades rule",
                       "UNRESOLVED": "p > 0.10, or a directional result that does not hold up under the unseen-trades rule",
                       "INSUFFICIENT_SAMPLE": f"fewer than {x.MIN_TRADES} usable trades, or fewer than {x.MIN_CLUSTERS} entry weeks",
                       "INTEGRITY_LIMITED": f"usable / (usable + unseen) below {x.MIN_COVERAGE}; the statistical label is shown beside it",
                       "ABANDONED": f"no evaluation run by {x.ABANDON_AFTER.isoformat()}; the run script then writes this outcome "
                                    "and computes nothing"},
            "flags": {"TYPED_PRICE_SENSITIVE": "the label differs when the owner's exits are priced at that session's stored close",
                      "CORRECTION_SENSITIVE": "the label differs when every trade is settled from the values as first typed",
                      "COST_FRAGILE": "mean/SD of d falls by more than 30% under one more slippage unit against the result",
                      "COVERAGE_GAPS": "at least one unseen trade",
                      "DIRECTION_NOT_ROBUST_TO_UNSEEN": "a directional result was withdrawn by the unseen-trades rule"},
            "interval": "90% percentile interval of the mean from resampling entry weeks, reported with the label",
        },
        "evaluation_point": {
            "rule": "Once. Either when 50 population trades are settled, or after the deadline with the population as it then "
                    "stands: a trade still open or unsettled is dropped and counted as unseen. Before the deadline only 50 settled "
                    "trades open the run. Run by scripts/cyborg/exit_trial_run.py on the owner's approval. The run first appends "
                    "a registry row that marks the evaluation as consumed (label, main figures, hashes of the broker export and "
                    "of the result, the journal's tip), then writes the result file.",
            "sample_size_is_not_blind": "The run cannot be opened early, but the number of trades between 30 and 50 is in the "
                                        "owner's hands: the owner decides whether to keep trading in the band, and both legs of "
                                        "every settled trade are readable in the journal. A fixed-sample test is used although the "
                                        "stopping point is not blind. The owner's exception covers this.",
            "refuses_and_writes_nothing": "When the stored bars behind the settled trades cannot be read back (authorization "
                                          "revoked, a session missing, a stored symbol now guarded), when the broker export begins "
                                          "after the first population trade was journaled or ends before the last journaled exit, "
                                          "or when the owner's grant of the bars to this trial is missing. A fault of the store or "
                                          "of the export never spends the evaluation.",
            "deadline": x.DEADLINE.isoformat(), "abandoned_after": x.ABANDON_AFTER.isoformat(),
            "no_interim_look": "The tool never computes or shows the paired comparison before the evaluation, and never shows the "
                               "baseline for an open trade. This is a procedure, not a lock: the journal is clear text, so the owner "
                               "could work the comparison out by hand. The scorecard shows process counts and the owner's own option P&L.",
        },
        "unusable_trades_all_count_against_coverage": [
            "no exit recorded, or closed and never settled (EXIT_NOT_RECORDED, BASELINE_NOT_SETTLED)",
            "a split of the underlying executed after the ATR session and on or before the later of the two exits (SPLIT_DURING_TRADE)",
            "no stored bar on a session the baseline needs, after five sessions' grace, or an incomplete ATR window (NO_DATA)",
            "the frozen line is not reproduced when the trade is settled again (FROZEN_LINE_NOT_REPRODUCED)",
            "the broker does not show the trade, shows it entered on another day, or shows other exits (NOT_AT_BROKER, "
            "ENTRY_DAY_DIFFERS_FROM_BROKER, EXITS_DIFFER_FROM_BROKER)",
            "the entry was journaled later than the session after its day, or the contract was outside 21-45 days to expiry on "
            "that day (JOURNALED_LATE, DTE_OUTSIDE_BAND_AT_ENTRY)",
        ],
        "dropped_from_one_cross_check_only": "no stored close on one of the owner's exit sessions: dropped from the stored-close "
                                             "cross-check, kept in the verdict",
        "costs": {"modelled": f"{b['slippage_bps']} bps of price against the baseline's exit; the manual leg uses the underlying price the "
                              "owner records at the moment of the exit",
                  "cost_fragility": "mean/SD of d is reported at the modelled slippage, at double it on the baseline, with the same "
                                    "slippage also charged to the owner's leg, and at zero. The stress against the direction of the "
                                    "result decides the flag: a fall of more than 30% is COST_FRAGILE."},
        "report_only": ["the baseline at 0.75 x and 3.0 x ATR (0.5x and 2x the frozen multiple); a neighbour never replaces 1.5 x",
                        "the owner's exits priced at the stored close of each exit session",
                        "the owner's exits against holding the stock to the close of the exit-by date",
                        "mean d by exit reason, by the baseline's exit kind and by rule-set hash; mean holding days of both legs",
                        "the same test with whole entry months flipped",
                        "entry flags, minutes between fill and journal line, corrections before and after settlement for every "
                        "population trade",
                        "typed prices outside the session's stored range; calls outside the band; contract symbols that could not be "
                        "read; the first and last fill date of the broker export",
                        "every 21-45 DTE round trip skipped because its symbol is banned or guarded, and the hash of "
                        "src/data_acquisition/protected.py at the freeze and at the run"],
        "benchmarks": "The passive baseline on the same entries is the benchmark. Random-entry twins do not apply: both legs share "
                      "every entry and no entry rule is tested. The hold-to-exit-by leg stands in for a direction-only baseline, report only.",
        "power": {"design": "paired, two-sided alpha 0.10, 80% power",
                  "if_trades_were_independent": {"n_50": 0.36, "n_30": 0.47},
                  "by_entry_weeks": {"25_weeks": 0.51, "15_weeks": 0.68},
                  "unit": "detectable mean of d in SD units (of trades, or of weekly means), from the noncentral t distribution; "
                          "the normal approximation gives 0.35, 0.45, 0.50 and 0.64",
                  "reading": "Only a large difference will show. A smaller one will read UNRESOLVED, which is not evidence that the two "
                             "exits are equal.",
                  "count_basis_g3": {
                      "source": "reports/research/owner_fills_audit_v1/positions.csv: dates and counts only, no cost, proceeds or P&L read",
                      "period": "2026-01-06..2026-09-02 (about 8 months)",
                      "long_calls_on_symbols_not_banned": 28,
                      "by_days_to_expiry_at_first_buy": {"0-6": 15, "7-20": 7, "21-45": 4, "46-89": 0, "90+": 2},
                      "entry_weeks": {"all_28": 12, "the_4_in_band": 4}, "in_band_pairs_overlapping_in_time": 0,
                      "projection_to_the_cutoff": {"at_the_past_in_band_rate": "about 6 trades",
                                                   "if_every_single_stock_call_moves_into_the_band": "about 39 trades in about 17 entry weeks"},
                      "reading": "30 trades in 15 weeks needs the owner to move nearly all single-stock call trading into the 21-45 DTE "
                                 "band. Otherwise the label will be INSUFFICIENT_SAMPLE."}},
        "precedent_g1": {
            "searched": "2026-12-05: experiment registry (2,340 rows, 899 registrations), docs/research, DEAD_ENDS.md",
            "matches": ["PRE-EARN-OWNER-FILLS-AUDIT-v1 (rows 2328-2331): the owner's past fills, descriptive; its expired-worthless count "
                        "is the reason for the guardrails. It compared no exit rule.",
                        "Trailing exits on mechanical intraday futures entries (rows 498, 955-970, 1152-1163): historical bars, another "
                        "family."],
            "difference": "Forward only, the owner's discretionary single-stock entries, a paired comparison within each trade. No CYBORG "
                          "row existed before this spec.",
        },
        "gates": {
            "proposal_checker": "NEEDS_WORK",
            "flags": ["Expected discovery sample 39 < 60.", "Expected validation sample 0 < 100."],
            "also_not_met": ["No direction-only baseline as a benchmark: the hold-to-exit-by leg is report only (the checker accepts "
                             "the proposal's wording; the gap is stated here so that it is not hidden).",
                             "G7: no anytime-valid e-process. The trial has one fixed evaluation that cannot be opened early.",
                             "The stopping point is not blind: between 30 and 50 trades the owner decides whether to go on, and "
                             "both legs of each settled trade are readable in the journal. A fixed-sample test is used anyway."],
            "owner_exception": "Required. Registration refuses without the owner's own words accepting these five points; they are "
                               "recorded on the approval row beside this spec's hash.",
            "claude_rationale_not_owner_words": "The sample is bounded by how often the owner trades; no validation phase or promotion "
                                                "is claimed; both legs are long the same entries; an e-process would need the "
                                                "stopping rule written down, and the owner's trading has none.",
            "no_promotion": "Whatever the label, nothing here is a trading-candidate claim. Gates v3 G4-G6 do not apply.",
        },
        "data": {"journal": "data/journal/cyborg_leader_v1.jsonl (owner-entered fills and underlying prices; hash-chained, and its "
                            "length and last hash are kept in the registry at registration and at each amendment)",
                 "bars": f"Massive grouped daily bars of the traded underlyings, collected under {cfg['data']['collection_authorization']}. "
                         f"Registration and the run refuse unless the owner has granted this trial the use of those bars, in the "
                         f"registry row {data.TRIAL_USE_RECORD}.",
                 "protected_py_sha256_at_the_freeze": sha(PROTECTED),
                 "broker_export": "the owner's broker activity file for the period, supplied at the evaluation; its own completeness "
                                  "cannot be checked here",
                 "historical_price_data_opened": "none: the sample does not exist yet"},
        "amendment_rule": {
            "never_amended": list(NEVER_AMENDED), "frozen_config_values": list(FROZEN_CONFIG),
            "rule": "A defect in a pinned plumbing file (collection, storage, journal, guard, app) may be fixed after registration only "
                    "through a recorded amendment: a research_decision row with the file, its old and new hash, the reason, the owner's "
                    "words and the journal's length and last hash at that moment (scripts/cyborg/exit_trial_freeze.py --amend). The run accepts a "
                    "pinned file only at its pin or its last amendment and lists every amendment in the result. The two rule files and "
                    "the config's baseline, guardrails, options and screen blocks, its ban list and its calendar can never change: "
                    "that needs a new trial.",
            "calendar_exception": "The calendar may gain a closure (an unscheduled market holiday or early close), through an amendment "
                                  "of the config file. No date may be removed and its range cannot move. A full closure on a date the "
                                  "store holds a session for is refused. The result lists every closure added, to be checked against "
                                  "the exchange's notice."},
        "frozen_config": exit_trial.frozen_config(cfg),
        "known_limits": [
            "Underlying units ignore the option's time decay and convexity. A later baseline exit holds the option longer, so the "
            "baseline being ahead in ATR units does not by itself mean more option dollars. The manual leg's option result in R and the "
            "holding days of both legs are reported beside the verdict.",
            "The baseline has no 40% premium stop, which the owner's leg must obey. A result in the baseline's favour is therefore not a "
            "rule the owner can adopt as it stands.",
            "The owner knows the baseline's rule and sees ATR20 on the watchlist. The tool never shows the live trail for an open trade, "
            "but the owner could work it out. The trial measures manual exits as practised with that knowledge.",
            "The manual leg uses prices the owner types. They are cross-checked against the stored close and the stored range of the "
            "session, which catches an error of about one ATR, not a small one.",
            "Entry weeks are treated as independent. Holds of up to five weeks overlap across weeks, so the p-value is still somewhat "
            "optimistic; the entry-month version of the test is reported beside it.",
            "The entries are discretionary and unblinded; the result describes this owner's exits on this owner's entries, nothing wider.",
            "The ban list is frozen. A 21-45 DTE call on a fund that is not on it counts as an unjournaled trade, because the journal "
            "cannot take it and the match cannot tell it from a stock. Funds the owner expects to trade belong on the list before the "
            "freeze. The guarded list in src/data_acquisition/protected.py is not frozen, because other studies change it; every "
            "21-45 DTE round trip skipped as banned or guarded is listed in the result with the reason, and the file's hash at "
            "the freeze and at the run is reported.",
            "The broker match is strict. The entry day and every exit's session and contract count must equal the broker's; a typing "
            "slip found only after the trade is settled costs that trade. A scale-in is one trade: its entry is the first fill's day "
            "and its quantity the total.",
            "The journaling rules are strict too. An entry journaled later than the session after the fill, or filled outside 21-45 "
            "days to expiry, is unseen, and one unseen trade in the owner's control is enough to withhold the label in the owner's "
            "favour. A trade bought at 46 days or more and never journaled is outside the trial and changes nothing.",
            "Within the one session the rule allows, the owner still chooses the typed underlying entry price. It cancels in d but "
            "sets where the baseline's stop starts. Typed prices outside the session's stored range are listed.",
            "The fill for unseen trades uses the worst trade seen, which is not a bound: a hidden trade can be worse. That is why "
            "the label in the owner's favour allows no owner-controlled gap; for a missing bar or a split the fill is all there is.",
            "The sign-flip test assumes d is symmetric around zero when the two exits are equal. With a few large losses on one "
            "side it is not: in the simulation named in the unseen-trades rule, with nothing hidden, it called the owner's exits "
            "better in 9% of runs where 5% is nominal.",
            "The stored bars and the split list are not hash-chained. Settling a line again catches a line that was changed, not a "
            "store that was changed before the line was written.",
            "The journal's chain is checked against the registry only at registration and at each amendment. Lines written after "
            "the last of those could be rewritten and chained again by someone with the file; the broker match and the stored "
            "bars limit what that could change, the typed underlying prices they do not.",
            "The broker export's own completeness cannot be checked; its first and last fill dates are reported. After the deadline "
            "the owner decides when to run, so a trade closed late may or may not be settled by then; an unsettled one is unseen.",
        ],
        "rules_config": {"path": "configs/cyborg_leader_v1.json", "sha256": rules.sha(),
                         "change_rule": "Trades planned under another config hash stay in the population; the result shows mean d by hash."},
        "proposal": {"path": _rel(PROPOSAL), "sha256": sha(PROPOSAL)},
        "red_team": {"path": _rel(RED_TEAM), "sha256": sha(RED_TEAM) if RED_TEAM.exists() else None},
        "code_sha256": {p: sha(ROOT / p) for p in PINNED},
        "frozen_by": "scripts/cyborg/exit_trial_freeze.py",
    }


def _registered(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("event_type") == "experiment_registration" and r.get("strategy_id") == exit_trial.TRIAL]


def register(approval: str, exception: str) -> int:
    from src.research import experiment_registry as registry
    if not SPEC.exists() or not SHA.exists():
        raise SystemExit("write the spec first")
    digest = sha(SPEC)
    if digest != SHA.read_text().split()[0]:
        raise SystemExit("the spec differs from its recorded sha256")
    if len(approval.strip()) < 12:
        raise SystemExit("--approval needs the owner's words")
    if len(exception.strip()) < 12:
        raise SystemExit("--exception needs the owner's own words accepting the proposal checker's NEEDS_WORK flags and the G7 point")
    spec = json.loads(SPEC.read_text())
    drift = sorted(k for k, v in spec["code_sha256"].items() if sha(ROOT / k) != v)
    if drift:
        raise SystemExit(f"refused: files changed since the freeze: {drift}")
    if not spec["red_team"]["sha256"] or sha(RED_TEAM) != spec["red_team"]["sha256"]:
        raise SystemExit("refused: the red-team review named in the spec is missing or changed")
    lines = journal.read()
    live = [t for t in journal.state(lines, rules.load()).values() if t["mode"] == "LIVE" and t["entry"]]
    if live:
        raise SystemExit(f"refused: the journal already holds {len(live)} live entr(y/ies); the trial is registered before the first trade")
    rows = registry.read_registry()
    cfg = rules.load()
    name = cfg["data"]["collection_authorization"]
    auth = [r for r in rows if r.get("event_type") == "forward_collection_authorization" and r.get("name") == name]
    if not auth or not data.trial_use_granted(exit_trial.TRIAL, cfg, rows):
        raise SystemExit(f"refused: {name} is not recorded, or the owner has not granted this trial the use of its bars "
                         f"({data.TRIAL_USE_RECORD}, written by scripts/cyborg/cyborg_records.py --trial-use)")
    regs = _registered(rows)
    if any(r.get("spec_sha256") != digest for r in regs):
        raise SystemExit(f"{exit_trial.TRIAL} is registered with another spec hash; a change needs a new version")
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = {"spec_sha256": digest, "owner_statement": approval, "owner_exception_statement": exception, "trial": exit_trial.TRIAL,
               "sleeve": "A", "alpha_two_sided": exit_trial.ALPHA, "proposal_checker": spec["gates"]["proposal_checker"],
               "exception_covers": spec["gates"]["flags"] + spec["gates"]["also_not_met"]}
    event = {"event_id": _h({"event": "research_decision", "name": APPROVAL, "spec": digest}), "event_type": "research_decision",
             "name": APPROVAL, "strategy_id": STUDY, "sleeve": "A", "spec_sha256": digest, "recorded_at": now,
             "status": "OWNER_APPROVED_FOR_REGISTRATION", "payload": payload, "payload_sha256": _h(payload),
             "source": "scripts/cyborg/exit_trial_freeze.py", "broker_execution_enabled": False}
    present = {r.get("event_id") for r in rows}
    if event["event_id"] not in present and not registry.append_event(event):
        raise SystemExit("the approval row was not written")
    print(APPROVAL, "recorded" if event["event_id"] not in present else "already recorded")
    if regs:
        print(exit_trial.TRIAL, "already registered")
        return 0
    ok = registry.register_experiment(
        hypothesis=f"CYBORG-LEADER-v1 exit trial (Sleeve A): {spec['question']}", strategy_id=exit_trial.TRIAL, spec_sha256=digest,
        parameters={"sleeve": "A", "alpha_two_sided": exit_trial.ALPHA, "max_trades": exit_trial.MAX_TRADES, "min_trades": exit_trial.MIN_TRADES,
                    "min_entry_weeks": exit_trial.MIN_CLUSTERS, "entry_cutoff": exit_trial.ENTRY_CUTOFF.isoformat(),
                    "deadline": exit_trial.DEADLINE.isoformat(), "abandoned_after": exit_trial.ABANDON_AFTER.isoformat(),
                    "atr_multiple": spec["legs"]["baseline"]["atr_multiple"], "approval_event_id": event["event_id"],
                    "trial_use_grant": data.TRIAL_USE_RECORD,
                    "journal_rows_at_registration": len(lines), "journal_tip_at_registration": lines[-1]["hash"] if lines else None},
        instrument="US common stocks, single-stock long calls (owner's live trades)", timeframe="1D",
        partition=f"forward: live entries from the registration to {exit_trial.ENTRY_CUTOFF.isoformat()}", status="registered", timestamp=now,
        source="scripts/cyborg/exit_trial_freeze.py")
    if not ok:
        raise SystemExit(f"{exit_trial.TRIAL} registration was not written")
    print(exit_trial.TRIAL, "registered")
    return 0


def amend(path: str, reason: str, approval: str) -> int:
    """Record one defect fix in a pinned plumbing file. The file must already hold the fix."""
    from src.research import experiment_registry as registry
    rows = registry.read_registry()
    if not SPEC.exists() or not _registered(rows):
        raise SystemExit("refused: an amendment applies only to the registered trial")
    if any(r.get("event_type") == "experiment_outcome" and r.get("strategy_id") == exit_trial.TRIAL for r in rows):
        raise SystemExit("refused: the trial has its result; nothing is amended afterwards")
    spec = json.loads(SPEC.read_text())
    if path not in spec["code_sha256"] or path in NEVER_AMENDED:
        raise SystemExit(f"refused: {path} is not an amendable pinned file (the rule files never change; that needs a new trial)")
    if len(reason.strip()) < 20 or len(approval.strip()) < 12:
        raise SystemExit("refused: an amendment needs --reason (what was wrong) and --approval (the owner's words)")
    moved, closures = exit_trial.config_drift(rules.load(), spec["frozen_config"])
    if moved:
        raise SystemExit(f"refused: the config's rule blocks changed: {sorted(moved)}")
    if closures_on_stored_sessions(closures):
        raise SystemExit(f"refused: the calendar gained a full closure on {closures_on_stored_sessions(closures)}, but the store holds "
                         "a full session for that date")
    lines = journal.read()
    earlier = [r for r in rows if r.get("event_type") == "research_decision" and r.get("name", "").startswith(AMENDMENT)]
    accepted = ([spec["code_sha256"][path]] + [r["payload"]["to_sha256"] for r in earlier if r["payload"]["file"] == path])[-1]
    now_sha = sha(ROOT / path)
    if now_sha == accepted:
        raise SystemExit(f"nothing to amend: {path} equals its accepted hash")
    payload = {"file": path, "from_sha256": accepted, "to_sha256": now_sha, "reason": reason.strip(), "owner_statement": approval,
               "journal_rows_at_amendment": len(lines), "journal_tip_at_amendment": lines[-1]["hash"] if lines else None,
               "spec_sha256": sha(SPEC),
               "calendar_closures_added_since_the_freeze": closures}
    name = f"{AMENDMENT}-{len(earlier) + 1}"
    event = {"event_id": _h({"event": "research_decision", "name": name, "to": now_sha}), "event_type": "research_decision", "name": name,
             "strategy_id": STUDY, "sleeve": "A", "spec_sha256": payload["spec_sha256"], "status": "OWNER_APPROVED_AMENDMENT",
             "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "payload": payload, "payload_sha256": _h(payload),
             "source": "scripts/cyborg/exit_trial_freeze.py", "broker_execution_enabled": False}
    if not registry.append_event(event):
        raise SystemExit("the amendment row was not written")
    print(name, "recorded for", path)
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--register", action="store_true")
    ap.add_argument("--amend", metavar="PINNED_FILE")
    ap.add_argument("--approval", default="")
    ap.add_argument("--exception", default="")
    ap.add_argument("--reason", default="")
    a = ap.parse_args(argv)
    if a.register:
        return register(a.approval, a.exception)
    if a.amend:
        return amend(a.amend, a.reason, a.approval)
    spec = build()
    text = json.dumps(spec, indent=1, ensure_ascii=False) + "\n"
    if not a.write:
        print(text)
        print("DRY RUN: nothing written. Use --write.")
        return 0
    if SPEC.exists() and SPEC.read_text() != text:
        from src.research import experiment_registry as registry
        if _registered(registry.read_registry()):
            raise SystemExit("refused: the trial is registered; a changed spec needs a new version")
    if not RED_TEAM.exists():
        raise SystemExit("refused: save the red-team review first (it is pinned in the spec)")
    if not collected():
        raise SystemExit("refused: the store holds no session yet. Run the morning command once on real data before freezing: "
                         "the collector is pinned here and has never met a real response")
    dirty = uncommitted()
    if dirty:
        raise SystemExit(f"refused: commit these files first, exactly as they stand: {dirty}. Two of the pinned files can never be "
                         "amended, so an accidental edit after the freeze must be recoverable from git")
    SPEC.write_text(text)
    SHA.write_text(f"{sha(SPEC)}  {SPEC.name}\n")
    print("spec written:", sha(SPEC))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
