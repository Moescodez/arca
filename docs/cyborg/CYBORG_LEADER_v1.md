# CYBORG-LEADER-v1: single-stock leader watchlist and discipline journal (Sleeve A)

Owner approval: 2026-12-05. Rule set: [configs/cyborg_leader_v1.json](../../configs/cyborg_leader_v1.json).
Code: [src/cyborg/](../../src/cyborg/). Command: [scripts/cyborg/cyborg.py](../../scripts/cyborg/cyborg.py).

**Status, 2026-12-07.** Live. Your sign-offs of 2026-12-06 are recorded (registry rows 2341–2345) and your interim
warm-up rule of 2026-12-07 is row 2346. The store holds 24 sessions, 2026-11-02 to 2026-12-04.

- **The list is ranked by the interim rule, labelled `INTERIM_20D_WARMUP`,** while the store holds 20 to 63
  sessions: 20-session return, close above the 10-day average, the 10-day above the 20-day. It is a different rule
  from the full one and equally untested.
- **The full rule takes over by itself at 64 stored sessions.** Starting at 2026-11-02, the 64th is 2027-02-03, so
  the first full-rule list is the one for 2027-02-04. Nothing needs to be switched.
- **Earnings tags work on real SEC and Finnhub responses** (first met 2026-12-07). The SEC endpoint sometimes
  drops a response. The morning run asks up to three times, and a name it still cannot read gets a warning on
  every expiry.
- **Also works:** prior-day high and low, ATR20 and the 1.5 × ATR distance for any allowed stock (the `plan`
  command reads them), the journal, the guard checks and the scorecard.
- **No trial is registered for your exits** (your decision 4). You may journal trades now.
- **Paper week, 2026-12-07 to 12-11.** The `--paper` option journal is in, and the auto-paper tracker is registered
  as one forward paper trial, `CYBORG-PAPER-TRACKER-v1` (registry rows 2347–2349). Monday's list is recorded. See
  "Paper trading" below.

**What it is.** A morning list of liquid US common stocks in an uptrend, and a journal that refuses a trade plan
unless the guardrails are on it. **What it is not.** It is not a backtest and not evidence of an edge: the list is
labelled `RULE_SCREEN_UNTESTED`, and the nearest rules that were tested here (sector relative strength, daily
trend and pullback, 5-minute opening-range breaks) are dead ends. It places no orders. It never reads TradingView.

## The routine

| When | Command | What it does |
|---|---|---|
| Before the open | `.venv/bin/python scripts/cyborg/cyborg.py morning` | Stores yesterday's bars, prints the top 10, tags earnings, checks every open trade |
| Before you buy | `cyborg.py plan --ticker … --expiry … --strike … --bid … --ask … --oi … --volume … --delta … --underlying … --invalidation … --or-high … --or-low … --thesis "…"` | Checks the rules. A plan that fails is stored as rejected and cannot take an entry |
| After your fill | `cyborg.py enter --trade L-0001 --contracts N --price P --underlying U` | Fixes R, the premium stop and the exit-by date |
| At least once a day while open | `cyborg.py mark --trade L-0001 --bid B` | Checks the premium stop against the bid you see |
| After your exit | `cyborg.py exit --trade L-0001 --contracts N --price P --underlying U --reason reversal_sign` | Records the result and the reason |
| Any time | `cyborg.py status` | Journal check, open trades, discipline scorecard |

Times default to now. Add `--time 10:03` (Eastern, today) or a full ISO time if you journal later. Add `--paper`
to `plan` for a practice trade; paper trades never count in the exit comparison.

Rules for what you type. They keep the journal and the exit comparison honest:

- **Record a fill after it happens, on the day it happened.** The journal refuses a fill time that is in the future
  or not on a trading session.
- **Fix a typo straight away** with `cyborg.py correct --trade … --event … --set field=value --why "…"`. `enter`
  and `exit` print the event id. The original line stays in the journal. A correction made after the trade is
  settled does not reach the trial.
- **A scale-in is one trade.** Keep the first fill's day and correct the entry's contracts and average price to
  the total.
- **An option that expires** is an exit with `--reason expired --price 0`, timed on the expiry date.
- **The expiry must be a trading day.** The journal refuses any other date.

## Paper trading (`--paper`, from 2026-12-07)

Add `--paper` to any command. Paper trades are kept in their own file, `data/journal/cyborg_leader_v1_paper.jsonl`.
The live journal refuses a paper trade and the paper journal refuses a live one, so the two never mix.

| When | Command |
|---|---|
| Once every trading day, before 18:00 ET | `cyborg.py morning --paper` (also records the day's list for the tracker) |
| Before a paper buy | `cyborg.py plan --paper --ticker … --expiry … --strike … --bid … --ask …` and the rest, as for a live plan |
| When you take it | `cyborg.py enter --paper --trade P-0001 --contracts N --bid B --ask A --underlying U` |
| Once a day while open | `cyborg.py mark --paper --trade P-0001 --bid B` |
| When you close it | `cyborg.py exit --paper --trade P-0001 --contracts N --bid B --ask A --underlying U --reason reversal_sign` |
| Any time; Friday after 18:00 ET for the week | `cyborg.py scorecard --paper` (tracker table, then your option table) |

- **A paper entry is filled at the ask you type and a paper exit at the bid.** `--price` is refused. The mid is
  printed for reference and never used.
- **A paper fill is taken when you type it.** `--time` is refused, and the journal needs a regular session
  (09:30 to the close). This stops a paper trade from being placed with hindsight.
- A paper fill time cannot be corrected. A corrected paper price stays flagged on the scorecard.
- The same plan rules apply as for a live trade: 21–45 DTE, quote age, spread, open interest, delta, the
  earnings acknowledgement, the −40% premium stop and the 7-DTE floor.
- The scorecard gives the win rate, the ask-to-bid premium return, stop and DTE breaches, and your exits against
  the 1.5 × ATR trail. With one to three trades it is a record, not a rate.

### The auto-paper tracker (`CYBORG-PAPER-TRACKER-v1`)

Registered 2026-12-07 at 12:40 ET as one Sleeve A forward paper trial (registry row 2349). Your decisions and your
data-use grant are rows 2347 and 2348. Spec:
[SPEC_CYBORG_PAPER_TRACKER_v1.json](SPEC_CYBORG_PAPER_TRACKER_v1.json). Rule:
[src/cyborg/paper_tracker.py](../../src/cyborg/paper_tracker.py) and
[configs/cyborg_paper_tracker_v1.json](../../configs/cyborg_paper_tracker_v1.json).

**What you do.** Run `morning --paper` once every trading day, at any time before 18:00 ET on that day. The evening
before also works. Nothing else is typed. A day with no run has no list and is missing from the sample.

**What the run does.** It records the day's Top 10 with their levels and earnings group, and the other uptrend
names of the same screen (about 300), in `data/journal/cyborg_paper_tracker_v1.jsonl`, before that session's daily
bar exists. The first list recorded for a session is the one that counts. It then scores the earlier lists on the
stored bars. Results are on `scorecard --paper`.

**The rule, as you approved it.**

| Item | Value |
|---|---|
| Names | All 10 on each day's list. Clear names are the headline group; warning names are for comparison |
| Entry | The list's own session only: long if the high goes above the prior high. Fill at the prior high, or at the open if it opens above |
| Invalidation | The prior low. Fill there, or at the open if it gaps below |
| R | Entry minus the prior low, floored at 0.25 × ATR20. Results are also in % |
| Both levels on the entry day | A full loss: the lower of −1R and the priced result, flagged |
| Trail | Highest close since entry minus 1.5 × ATR20; a close below it exits at the next open |
| Time exit | The close of the last session of the entry's week |
| Costs | 5 bps slippage a side, and every figure again at 10 |
| Repeats | One open trade per ticker |
| Benchmarks | The same rule on every other uptrend name of the list, and a plain open-to-week-close hold of the Top 10 |

**Three things I fixed where your table was silent** (recorded as my notes in row 2347):

- **The time exit after this week.** Your table says "Friday 12-11 close". The sample runs past this week, so the
  rule is the close of the last session of the entry's calendar week.
- **Which lists count.** The trial judges the interim ranking, the rule in force this week. The full rule ranks
  from the list for 2027-02-04; those lists are tracked apart and are not in the sample. If the list for
  2027-02-03 passes with fewer than 100 clear-name entries, the sample is what exists.
- **The test.** Your words name the sample and the measures. The test is mine: one-sided at 0.10, flipping whole
  entry weeks, first against zero and then against the benchmark names.

**The sample and the labels.** The sample is the first 100 entries on clear names, by session then rank. Until
every one of them is closed, the label is `RUNNING_INTERIM_DESCRIPTIVE_NO_VERDICT` and each table is descriptive.

| Label | Meaning |
|---|---|
| `PAPER_SUPPORTED_DEVELOPMENT_ONLY` | Mean R above zero, and above the benchmark names |
| `RULE_POSITIVE_RANK_NOT_SHOWN` | Mean R above zero, but the Top 10 did no better than the other uptrend names |
| `NOT_SUPPORTED` | Mean R not reliably above zero |
| `INSUFFICIENT_SAMPLE` | Fewer than 60 closed entries, or fewer than 6 entry weeks |
| `INTEGRITY_LIMITED` | More than 10% of clear names could not be scored (no bar, or a split) |

**What it can and cannot show.**

- One hundred entries can show only a large edge, roughly 0.3R to 0.4R a trade. That figure rests on an assumed
  spread of results, not a measured one. A smaller true edge will most likely come out `NOT_SUPPORTED`.
- This Friday's table holds one market week. It cannot pass the 60-entry and 6-week floor, and it cannot be used
  to change the screen.
- The nearest rules tested here are dead ends (the five-year daily pattern study at −0.038R on 552 trades, daily
  trend and pullback, sector relative strength). The expected answer is no edge.
- There is no validation leg. The proposal checker flags this (`NEEDS_WORK`: no validation sample). The best label
  is development-level; a second, independent trial would be needed before any further claim.
- The spec was not red-teamed: you waived that review to meet the 18:00 ET cutoff.
- It scores stock breakouts on daily bars. It says nothing about your 21–45 DTE calls.

**Changing it.** The tracker runs only while its config and rule module are the registered files. If either
changes, it turns itself off and says so. A changed tracker rule is a new version and a new counted trial.

**Backup.** The paper journal is in `scripts/backup_thesisforge.py` (approved 2026-12-07) and is copied from your
next backup run. The tracker ledger is left out on your decision of the same day: it holds price levels derived from
Massive bars, so it does not go to iCloud.

## The watchlist rule

1. **Universe:** active US common stocks only (Massive type CS). Every index tracker, ETF, fund and ADR is out:
   SPY, QQQ, IWM, TQQQ, SQQQ, SOXL, SPX, SPXW, XSP, NDX, the Dow complex and the rest of the list in
   [protected.py](../../src/data_acquisition/protected.py), plus the config's ban list. Unknown means excluded.
   ADRs such as TSM and ASML are excluded in v1.
2. **Liquid:** close at least $10 and a 20-session median dollar volume of at least $100M.
3. **Uptrend:** close above the 20-day average, the 20-day above the 50-day, and both averages higher than five
   sessions ago.
4. **Rank:** 63-session price return among the liquid names. The top 10 uptrend names are shown.
5. **Levels:** the last session's high and low, ATR20 and 1.5 × ATR20. Opening-range levels do not exist before the
   open: read them off your chart and type them into the plan.
6. **Earnings tags:** `POST_EARNINGS` when the session is 1 to 15 sessions after the reaction day of the last
   SEC 8-K Item 2.02. This is a date tag: implied volatility is not measured. The pre-earnings line says which
   21–45 DTE expiries have earnings expected inside them (last year's release date plus 364 days, cross-checked
   with Finnhub when it answers). An unknown date counts as a warning.

Under the full rule a stock needs 64 stored sessions before it can be ranked. A stock that changed its ticker, or
listed recently, is missing until it has them.

### While the store holds 20 to 63 sessions: `INTERIM_20D_WARMUP`

Your rule change of 2026-12-07 (registry row 2346). Items 1, 2, 5 and 6 above are unchanged. Items 3 and 4 become:

3. **Uptrend:** close above the 10-day average and the 10-day above the 20-day. There is no rising-average
   condition: your words named none.
4. **Rank:** 20-session price return among the liquid names. The top 10 uptrend names are shown.

- A stock needs 21 stored sessions: a 20-session return needs 21 closes. A store of exactly 20 sessions shows no name.
- The report's heading, the table header and the saved JSON (`ranking_mode`) say which rule ranked the list. A
  plan you journal records it too (`watchlist_ranking`).
- A 20-session ranking follows last month's move. It turns over faster than the 63-session ranking will, and it
  favours stocks that just jumped on news. Read each name's last session before you plan a trade.
- From 64 stored sessions the full rule ranks by itself and this one is no longer used. The first full-rule list
  is the one for 2027-02-04.

## What a plan must pass

- The underlying is an allowed single stock.
- A call, 21 to 45 days to expiry.
- A quote you read off your broker's order ticket: timed, in the regular session, at most 20 minutes old, spread at
  most 10% of the mid, open interest at least 100, volume today at least 25, delta at least 0.45.
- An invalidation level below the current price, the opening-range high and low, and a one-sentence thesis.
- A pre-earnings warning, if there is one, acknowledged with `--ack-earnings`.

At the fill the journal computes, and you never type:

- **R** = the premium you actually paid (fill × 100 × contracts, plus fees). There is no cap (your decision 2).
- **Premium stop** = 40% below your fill.
- **Exit-by date** = the last session with 7 days left to expiry.

## What the guard does, and what it cannot do

Each morning it reads the journal and the stored daily bars and says what the rules require today:

- the stock closed below your invalidation level: exit today;
- a mark you recorded was at or below the premium stop: exit now;
- today is the exit-by date: exit today.

It cannot place or cancel an order, and it cannot see option prices. The premium stop is checked only against the
marks you record; a day without a mark is reported as unchecked. A breach you leave open is written to the journal
as a `VIOLATION`, also when the morning run finds it only after you have closed the trade. An option held to expiry
is flagged `EXPIRED`. A gap can still take more than 40%.

The scorecard counts what the rules cannot enforce: sessions held without a mark, exits below the premium stop,
entry flags (a fill journaled before its plan, a plan whose levels already held the entry day) and how far below
the entry your invalidation levels sit, in ATR.

## Your exits against the 1.5 × ATR trail

Your decision of 2026-12-06: the comparison runs inside the journal as a personal discipline metric, and no trial
is registered. It compares each of your manual exits with a passive 1.5 × ATR trailing stop on the same entry, in
ATR units of the underlying.

- **How it is computed.** After your exit, once the trail has exited too, the morning run writes both legs to the
  journal once: the ATR as of the session before your entry, the trail's exit, and your exit prices beside that
  session's stored close. A correction made later does not change that line.
- **Where you see it.** The scorecard at the bottom of the morning list and `cyborg.py status` show the number of
  settled trades, your average result, the trail's average result and the difference, with each trade listed.
- **Never for an open trade.** The trail's exit is computed only after you have closed, so it cannot steer you.
- **What it is not.** It is not a test and not evidence. No significance is computed, and nothing can be promoted
  from it. Fewer than about 30 trades in 15 different weeks cannot tell the two exits apart. From January to
  September 2026 you took 4 single-stock calls at 21–45 days to expiry, so expect a small sample for a long time.
- **What the unit hides.** It ignores option time decay, and the trail has no 40% premium stop. "The trail did
  better" is not by itself a rule you can adopt.
- **It reads your first 50 live trades.**

The registered-trial design stays in the repository, unused: the draft spec
[SPEC_CYBORG_EXIT_TRIAL_v1.draft.json](SPEC_CYBORG_EXIT_TRIAL_v1.draft.json), `scripts/cyborg/exit_trial_freeze.py`
and `scripts/cyborg/exit_trial_run.py`. Registering it later needs your new approval. It would count only trades
entered after the registration, and the figures you have already seen would not be part of it.

## Data

| Source | Use | Stored |
|---|---|---|
| Massive grouped daily | Daily bars for the screen and the guard, under `CYBORG-LEADER-v1-SCREEN-COLLECTION-AUTH-1` (registry row 2344), from 2026-11-02 | Allowed common stocks only, in `data/cyborg/leader_v1/` (gitignored). Never research evidence |
| SEC EDGAR | 8-K Item 2.02 dates | Acceptance times per ticker |
| Finnhub | Cross-check of the next earnings date | Not stored |
| Your broker ticket | Option bid, ask, open interest, volume, delta | In the journal, as you typed them |

The collector makes a request, and the store is read, only because three things exist:

- the authorization row with the first session you chose, 2026-11-02 (rows 2341–2345, written by
  `scripts/cyborg/cyborg_records.py`);
- no session on a sealed-holdout date (2026-10-30 or earlier), which would need your explicit words;
- three entries in `src/data_acquisition/protected.py` that record this store as a daily exposure of protected
  2026-H2 for the index, gold and context families. They unlock nothing: every guard refuses as before.

The baseline leg of the exit comparison reads the stored bars of the stocks you traded, on your words of
2026-12-06 (row 2345). Nothing else may use these bars: they are never research evidence.

The journal is `data/journal/cyborg_leader_v1.jsonl`: append-only and hash-chained. It is gitignored.
`scripts/backup_thesisforge.py` copies it from your next backup run (approved 2026-12-06). The stored bars are
market data and are not backed up.

## Changing a rule

A changed threshold is a new config version. The journal stamps every line with the config hash, so trades taken
under different rule sets stay distinguishable. The calendar ends 2028-01-31.
