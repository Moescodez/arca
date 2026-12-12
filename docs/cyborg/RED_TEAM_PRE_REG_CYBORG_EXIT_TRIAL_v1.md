# Red-team review before registration: CYBORG-LEADER-v1-EXIT-VS-ATR-TRAIL (Sleeve A)

- **Reviewed:** 2026-12-05, by the `red-team-critic` agent (read-only; it ran nothing).
- **Material given:** the draft spec, the code under `src/cyborg/` and `scripts/cyborg/`, the config and the data manifest. Not the pitch.
- **Verdict:** FIX-BEFORE-FREEZE. Nine required fixes.
- **State after this document:** fixes 1 to 7 are in the code, with synthetic tests. Fixes 8 and 9 need the owner's own words. Nothing is recorded in the registry, no request has been made, the trial is not frozen and not registered.

Section 1 is the reviewer's report, word for word. Section 2 says what was done about each point. Section 3 lists what only the owner can decide.

## 1. The reviewer's report (verbatim)

**Verdict: FIX-BEFORE-FREEZE.** One trial, no historical data, and every flaw is fixable. I read the files; nothing was run. Registry: 899 registrations, no CYBORG rows; nearest precedent is PRE-EARN-OWNER-FILLS-AUDIT-v1.

Paths are under `<repo root>/` (`src/cyborg/`, `scripts/cyborg/`, `src/data_acquisition/`, `docs/research/`); "spec" is `docs/cyborg/SPEC_CYBORG_EXIT_TRIAL_v1.draft.json`.

**Required fixes, ranked**

1. **Corrections rewrite the sample.** `journal.py:38-39, 383-406`; `exit_trial.py:34-36`. Typed `fill_time` and underlying prices are correctable at any time. Moving an entry's `fill_time` before registration drops the trade; changing an exit price after BASELINE_EXIT changes d. Fix: take membership and order from the ENTRY row's `seq`; ignore, and list, corrections recorded after that trade's BASELINE_EXIT.

2. **Coverage is one typed integer and never changes the label.** `exit_trial_run.py:124-128`, spec line 15. Unjournaled, PAPER-labelled and rejected-but-taken trades vanish. `FILL_BEFORE_PLAN` (`journal.py:128-129`) reaches neither the result nor the scorecard, and a late plan puts the entry day inside ATR20 (`app.py:164-167`), a look-ahead. Fix: match each broker round trip to a LIVE trade; a mismatch sets the label; report flags and journaling lag.

3. **A split after the baseline's exit but before the owner's is kept.** `guard.py:34-37, 54`; `exit_trial.py:65`. A 4-for-1 gives roughly −28 ATR on one trade (148 to 37, ATR 4). An entry-day split also escapes (`screen.py:64`). Fix at `guard.py:77`: SPLIT_DURING_TRADE for any split after the ATR session through the later exit.

4. **The test assumes independent trades.** `exit_trial.py:82-85`. Overlapping holds in correlated leaders share market days, so p is too small; spec lines 57-64 are a best case. Fix: flip and resample by frozen entry-week cluster, with a minimum cluster count.

5. **Typed leg against stored leg.** `exit_trial_run.py:52-78` checks only the day's range, about 1 ATR. Fix: a frozen second manual leg at the exit session's stored close; disagreement adds TYPED_PRICE_SENSITIVE.

6. **The evaluation can deadlock or be chosen.**
   - `rules.py:48-51` fails on 2027-12-31 and line 35 refuses 2028, so a baseline capped that day never settles (`exit_trial.py:46-47`). Fix: an entry cutoff, for example 2027-11-12.
   - `exit_trial_run.py:44-46` refuses after any pinned edit, but the collector has never met a real response, and `app.py` (ATR, baseline writes) is unpinned (`exit_trial_freeze.py:31-32`). Fix: one real morning run before freezing, plus an amendment rule.
   - An unexited trade blocks forever, and stopping between 30 and 49 lets the owner pick n. Fix: fixed n at the deadline; an ABANDONED outcome after 2028-01-31.

7. **The spec promises what the code lacks.** Lines 81, 84 and 90 (holding days, exit-reason split, config-hash split; `journal.py:156-196` drops the hash). Line 45: `exit_trial.report` is callable at any time and BASELINE_EXIT is clear text. Implement or delete.

8. **Gates: a separate explicit owner exception is required.** `RESEARCH_ADMISSION_GATES_v2.md:65-68` covers qualification thresholds, not the checker. `exit_trial_freeze.py:158-162` files the agent's exception text under OWNER_APPROVED_FOR_REGISTRATION. The G1 precedent, a G3 count basis and G7 are also missing.

9. **Authorization.**
   - `cyborg_records.py:46-48` adds the baseline leg; the owner said "strictly for CYBORG screening".
   - `first_session` 2026-08-27 is a backfill recorded as "forward". The sealed check is vacuous: the label resolves to context (`forward_collection.py:45-56`), and the M2K holdout is not a window (`protected.py:40-42`).
   - The disclosure omits the sealed MGC holdout (`protected.py:43`); gold miners are stored.
   - Fix: one owner sentence, and index and gold EXPOSURES entries before the first request.

**Non-blocking**
- The scorecard hides guardrail defeats: unmarked sessions (`guard.py:129-131`), a far invalidation level (`journal.py:221`), violations written only while open (`guard.py:75-82`), exits below the premium stop, and entry flags.
- Labels should say underlying ATR. The baseline ignores the mandated premium stop, so BASELINE_BETTER is not adoptable as is. A report-only hold-to-exit-by leg would stand in for the direction baseline.
- NO_DATA freezes permanently (`guard.py:78`). Cost fragility stresses only BASELINE_BETTER (`exit_trial.py:99-101`). `data.py:206` reads without `guard_symbols`, and the ETF defence is Massive's type field, untested on real data.
- Clean on reading: `screen.py:69-115`, baseline truncation (`guard.py:34-56`), write-once (`journal.py:369-370`).

**Mechanism:** no edge is claimed and nothing is arbitraged. UNRESOLVED is the likely label.

**What would most change my mind:** an outcome-blind count from the owner's broker history of 21-45 DTE single-stock long calls per month and their overlap. It would show whether 30 trades and enough clusters are reachable.

## 2. What was done (Claude, 2026-12-05)

The line numbers above refer to the code as it was reviewed. The baseline and the whole decision rule now live in one file, `src/cyborg/exit_trial.py`.

| # | Finding | Disposition | Where | Test |
|---|---|---|---|---|
| 1 | Corrections rewrite the sample | **Fixed.** Membership and order come from the ENTRY line's number and the journal's own clock. At settlement both legs are frozen in the BASELINE_EXIT line and the trial reads only that line. A later correction is counted, not used | `exit_trial.population`, `exit_trial.settle`, `exit_trial.pairs`, `journal.state` (`late_corrections`) | `test_membership_and_order_come_from_the_journal_lines_never_from_a_typed_time`, `test_the_two_legs_are_frozen_only_after_the_owners_exit_and_then_never_change` |
| 2 | Coverage is a typed integer | **Fixed.** The run takes the normalized broker export and matches every round trip to a LIVE trade by contract. Unseen trades count against coverage; below 90% the label is INTEGRITY_LIMITED. Entry flags and the fill-to-journal lag are in the result and the scorecard. The trial's ATR is recomputed as of the session before entry, so a late plan cannot move it | `exit_trial.round_trips`, `exit_trial.coverage`, `exit_trial.report`, `exit_trial.atr_before` | `test_trades_the_journal_does_not_show_count_against_coverage_and_can_void_the_label`, `test_a_journal_trade_the_broker_does_not_show_or_shows_on_another_day_is_left_out`, `test_the_trial_atr_equals_the_screen_atr_of_the_session_before_entry_and_ignores_later_bars` |
| 3 | Split after the baseline's exit; entry-day split | **Fixed.** Any split after the ATR session, up to the later of the two exits, ends the comparison for that trade | `exit_trial.baseline`, `exit_trial.settle` | `test_a_split_before_the_later_exit_and_a_missing_bar_end_the_comparison_for_that_trade`, `test_baseline_time_cap_missing_bars_and_splits` |
| 4 | Independent trades assumed | **Fixed.** Signs are flipped and trades resampled by whole entry week. At least 15 entry weeks. The spec's power block now gives both readings | `exit_trial.evaluate` | `test_trades_that_move_together_within_a_week_count_as_one_observation`, `test_too_few_trades_or_too_few_entry_weeks_is_insufficient` |
| 5 | Typed leg against stored leg | **Fixed.** Each owner exit is frozen beside that session's stored close. The same test on the stored closes is reported; a different label adds TYPED_PRICE_SENSITIVE | `exit_trial.settle`, `exit_trial.report` | `test_exclusions_are_counted_and_the_typed_price_cross_check_can_flag_the_label` |
| 6a | Calendar ends on the deadline | **Fixed.** Entry cutoff 2027-11-12. The calendar now runs to 2028-01-31, from the same owner-approved NYSE file (one more holiday, 2028-01-17) | `exit_trial.ENTRY_CUTOFF`, `configs/cyborg_leader_v1.json`, `rules.next_session` | `test_calendar_skips_holidays_and_refuses_dates_it_does_not_cover` |
| 6b | Pinned code untested on real data; `app.py` unpinned | **Fixed in code; one step is still owed.** `app.py` is pinned. The freeze refuses until the store holds real sessions. A defect in a plumbing file is fixed only through a recorded amendment; the two rule files and the config's rule blocks can never change. **Owed:** the real morning run itself, which waits for the owner's data decision | `exit_trial_freeze.py` (`collected`, `amend`), `exit_trial_run.gate` | `test_the_freeze_waits_for_the_review_and_for_a_store_that_has_met_real_data`, `test_a_plumbing_defect_is_fixed_only_through_a_recorded_amendment_and_the_rule_files_never` |
| 6c | Deadlock; the owner can pick n | **Fixed.** Before the deadline only 50 settled trades open the run. After it, the run takes the population as it stands and counts an unexited or unsettled trade as unseen. After 2028-01-31 no run is allowed: ABANDONED | `exit_trial.ready` | `test_the_run_opens_at_fifty_settled_or_after_the_deadline_and_closes_for_good` |
| 7 | Promises without code | **Fixed.** Holding days, mean d by exit reason, by baseline exit kind and by rule-set hash are computed. "No interim look" is now described as a procedure, not a lock | `exit_trial.report`, spec `evaluation_point.no_interim_look` | `test_the_rule_labels_each_case_and_is_deterministic` |
| 8 | Owner exception | **Code fixed; the owner's words are owed.** Registration needs `--exception` with the owner's own words. Claude's reasons are stored under `claude_rationale_not_owner_words` in the spec and no longer on the approval row. The spec now holds the G1 precedent and the G3 count basis, and states that G7 is not met | `exit_trial_freeze.register`, spec `gates`, `precedent_g1`, `power.count_basis_g3` | `test_register_writes_the_approval_with_both_owner_statements_then_the_trial_once`, `test_register_refusals_write_nothing` |
| 9 | Authorization | **Code fixed; the owner's decisions are owed.** The first session has no default. A date inside the sealed M2K or MGC holdout needs the owner's words. The trial's baseline leg is a permitted use only with the owner's words, and registration refuses without it. The collector makes no request until `protected.EXPOSURES` names the store for the index and gold families. `protected.py` itself is not edited | `cyborg_records.py`, `data.assert_authorized`, `data.exposures_missing` | `test_sealed_holdout_dates_and_the_trial_use_need_the_owners_own_words`, `test_nothing_is_requested_or_read_until_the_protected_record_names_the_store` |

Non-blocking points:

| Point | Disposition |
|---|---|
| Scorecard hides guardrail defeats | **Fixed.** It now counts sessions held without a mark, entry flags, exits below the premium stop and the invalidation room in ATR. A breach found after the owner closed is still written as a VIOLATION (`guard.check`) |
| Labels should say underlying ATR | **Fixed.** `MANUAL_EXITS_BETTER_UNDERLYING_ATR`, `BASELINE_BETTER_UNDERLYING_ATR`; the result carries the unit |
| Baseline ignores the premium stop | **Stated** as a known limit in the config and the spec. Not changed: the owner approved an underlying trail |
| Hold-to-exit-by leg | **Added**, report only (`exit_trial_run.hold_to_exit_by`) |
| NO_DATA freezes permanently | **Fixed.** A missing bar has five sessions to arrive before the trade is written off |
| Cost fragility stresses one direction | **Fixed.** The stress is applied against the direction of the result |
| `load_panel` reads without `guard_symbols` | **Fixed** |
| ETF defence untested on real data | **Open** until the first real morning run: check that no ETF or fund reached the store |

Count basis asked for by the reviewer (outcome-blind; dates and counts only, no cost, proceeds or P&L column read): `reports/research/owner_fills_audit_v1/positions.csv`, 2026-01-06 to 2026-09-02.

| Long calls on symbols not on the ban list | 28 |
|---|---|
| Under 7 days to expiry at first buy | 15 |
| 7 to 20 days | 7 |
| **21 to 45 days (the CYBORG band)** | **4**, in 4 different weeks, none overlapping |
| 90 days or more | 2 |
| Entry weeks, all 28 | 12 |

At the past in-band rate the trial would hold about 6 trades by the cutoff. If every single-stock call moved into the band at the past pace, about 39 trades in about 17 entry weeks. So 30 trades in 15 weeks needs nearly all of the owner's single-stock call trading to move into the 21–45 DTE band. Otherwise the label will be INSUFFICIENT_SAMPLE.

## 3. What only the owner can decide

1. **First stored session.** The words were "including the ~70-session warm-up" and also "do NOT touch any sealed/protected historical windows". A 70-session warm-up starts 2026-08-27, inside the dates of the sealed M2K holdout (to 2026-10-23) and the sealed MGC holdout (to 2026-10-30).
   - (a) 2026-08-27, with the owner's explicit words for the sealed dates. Full ranking at once.
   - (b) **2026-11-02 (recommended).** The first session after both holdouts, the same date as the MGC forward authorization. Levels, ATR, the journal and the guard work at once. The ranking needs 64 sessions and starts about 2027-02-03.
   - (c) No backfill: start at the next session.
2. **The `protected.py` entries** (below), which the collector waits for under every option.
3. **Whether the trial's baseline leg may read the screening bars.** The words were "strictly for CYBORG screening, never as research evidence". Without this the trial cannot be registered.
4. **The exception for registration:** the checker says NEEDS_WORK (expected sample 39, below 60; no validation sample), there is no direction-only baseline as a benchmark, and gate G7's e-process is not met.
5. Adding `data/journal/cyborg_leader_v1.jsonl` to the list in `scripts/backup_thesisforge.py`.

Proposed `EXPOSURES` entries for `src/data_acquisition/protected.py`, shown for option (b). They add no window and change no refusal; `windows()` names them in the reason of the 2026-H2 window.

```python
    "CYBORG-LEADER-v1-INDEX-2026H2-DAILY-EXPOSURE-1": {
        "family": "index", "start": date(2026, 11, 2), "end": date(2028, 1, 31),
        "exposed": "Daily index information. data/cyborg/leader_v1 holds daily bars of liquid US common stocks from this date for "
                   "the CYBORG-LEADER-v1 screen (Sleeve A). No index instrument or tracker is stored, but the S&P 500, Nasdaq-100 "
                   "and Dow daily paths can be approximated from the large caps, and the owner and Claude see a daily ranked list.",
        "consequence": "Not clean for any later daily-horizon index or single-stock rule on these dates: such a study must "
                       "disclose this store. Research use is not granted. MNQ-C1 forward is unaffected.",
        "owner": "2026-12-05: 'authorize Massive grouped daily for common stocks only ... strictly for CYBORG screening, never as "
                 "research evidence'; <the owner's words approving this entry>",
        "registry": "research_decision CYBORG-LEADER-v1-2026H2-DAILY-EXPOSURE-1 (row and event id once written)",
    },
    "CYBORG-LEADER-v1-GOLD-2026H2-DAILY-EXPOSURE-1": {
        "family": "gold", "start": date(2026, 11, 2), "end": date(2028, 1, 31),
        "exposed": "Daily gold information by proxy. The same store holds the US-listed gold miners' daily bars.",
        "consequence": "Not clean for any later daily-horizon gold rule on these dates: such a study must disclose this store. "
                       "Research use is not granted. The MGC forecast journal is a frozen protocol and is unaffected.",
        "owner": "as above",
        "registry": "research_decision CYBORG-LEADER-v1-2026H2-DAILY-EXPOSURE-1 (row and event id once written)",
    },
```

Order once the owner has decided: `cyborg_records.py --apply` (three registry rows), the `protected.py` entries, one real `morning` run and a check that no ETF reached the store, a second red-team read of the frozen material, `exit_trial_freeze.py --write`, then `--register`.

## 4. The owner's decisions (2026-12-06) and what was done

The owner signed off all five points and said to run no further red-team pass. Registry rows 2341–2345 hold the
words (`scripts/cyborg/cyborg_records.py`).

| # | Decision | Done |
|---|---|---|
| 1 | First stored session 2026-11-02, "keeps M2K/MGC holdouts untouched" | Authorization row 2344. Any other date is refused by the records script |
| 2 | The three `protected.EXPOSURES` entries | Added for the index, gold and context families, 2026-11-02 to 2028-01-31. They name the store on each family's 2026-H2 window and unlock nothing |
| 3 | The baseline may read the screening bars, "for live forward comparison on my own trades" | Grant row 2345. Settlement of closed trades is on |
| 4 | "No formal registry trial registration needed": the comparison is a personal discipline metric in the journal | The trial is **not registered** and the freeze was not run. The scorecard shows the settled comparison, labelled `PERSONAL_DISCIPLINE_METRIC_NOT_EVIDENCE`, with no test and no label. Sections 1 to 3 describe a registered trial that does not exist |
| 5 | The journal in the backup | `data/journal/cyborg_leader_v1.jsonl` is in `scripts/backup_thesisforge.py` |

Facts the owner did not have when deciding:

- **The second red-team read left no verdict.** This file was last written before the last code revision of
  2026-12-05 (15:18 to 15:30), and no addendum was ever added. That revision is unreviewed: the unseen-trades rule,
  the grant as a row of its own, the commit check in the freeze, the refusal of an expiry that is not a session.
- **The build was not green.** 22 tests in `tests/test_cyborg_trial_scripts.py` did not pass (1 failure, 21 errors).
  All were stale against that revision; none showed a code defect. They were repaired on 2026-12-06. One of them
  also depended on the day it was run.
- **The first real run (2026-12-06, 24 sessions) found one universe leak.** Massive types preferred shares, notes
  and units as common stock: 89 of the 5,289 names. Three were liquid enough to be stored (GOOGM, GOOGN, MCHPP,
  depositary shares of convertible preferred stock). `src/cyborg/universe.py` now excludes such names. The three
  stay on disk (nothing is deleted) and are outside the screen. No ETF, fund, index tracker or ADR reached the
  store: all 2,273 stored symbols are type CS, in the allow list, in no guarded family and on no ban list.
- **The stored bars agree with a second source** on the points checked: Alpha Vantage's quote for 2026-12-04
  matches the stored NVDA bar (open, high, low, close, volume, previous close) and the stored META bar.

Still open: the Finnhub and SEC earnings paths have not met a real response, because no name was ranked.
