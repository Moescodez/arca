# Arca 5-Agent Trading Desk v1: playbook

**Status:** v1, built 2026-12-10 at the owner's request. Sleeve A (the personal account) only. $0 spend, no trial registered.
**Evidence label:** `DISCRETIONARY_PROCESS_UNTESTED`. This is a checklist and a journal, not a strategy. Nothing here is evidence of an edge.
**Code:** [`src/desk/five_agent.py`](../../src/desk/five_agent.py) (the agents), [`scripts/arca_desk.py`](../../scripts/arca_desk.py) (the command line).
**Config:** [`configs/arca_desk_v1.json`](../../configs/arca_desk_v1.json) and [`configs/desk_watchlist.json`](../../configs/desk_watchlist.json).
**Tests:** [`tests/test_arca_desk_five_agent.py`](../../tests/test_arca_desk_five_agent.py).

## Boundaries

- **Offline.** Nothing is fetched, scraped or bought. No network library is imported, which a test checks. No broker connection, no orders.
- **Inputs.** The desk reads only three things:
  - the owner's own input file: observations from your broker or chart, with quote times;
  - the latest existing CYBORG-LEADER-v1 watchlist report;
  - the configs.
- **Isolation.** `src/data_acquisition/protected.py`, the research registry and Arca's research data stores are never read or changed.
  - The trend filter needs about 200 sessions, and Arca's own stores for that span include the sealed 2026-H1 window. So the desk takes those bars from your own broker export.
- **Rules apply in full.** It is long-only, and options are long calls only. It runs inside the [existing Desk risk rules](DESK_V1_ARCHITECTURE.md): options are bought at the ask, and R is the full premium plus fees.
- **Discipline.** There is no discretionary size input. Agent 3's size can only go down, through the IML cushion cap in day mode.
- **Storage.** The journal (`data/journal/arca_desk_v1.jsonl`) and the reports (`reports/desk/arca_desk_v1/`) are gitignored. Back them up with `scripts/backup_thesisforge.py`.

## Daily rhythm

| When | Command | What you bring |
|---|---|---|
| 08:45–09:35 ET | `--template day` once, then `--mode day --inputs FILE` | SPY/QQQ prior close, open, last and ATR14; macro prints with release times; for each stock in play: catalyst facts, prior close, open, ATR14, 09:30–09:35 high, close and volume, 14-day average first-5-minute volume, daily resistance levels |
| Evening / weekend | `--mode swing --inputs FILE` | At least 201 daily bars (h, l, c) for each name you want reviewed, 64+ SPY closes, next earnings date, revisions, and call quotes (30–60 DTE, about 0.70 delta) with quote times |
| After every decision | `--log-trade ...` | TAKEN, SKIPPED or CLOSED; rules followed or broken; three bear bullets for a TAKEN entry; P&L only on CLOSED |
| Weekly | `--journal-summary` | — |

## Mode `day`: stocks in play, pre-market to 09:35 ET

**Agent 1, Market-Mover & Catalyst.** Grades each overnight catalyst from A+ to C−.

- **Score, 0 to 8:**
  - start from the type's base: beat and raise, M&A target or FDA approval 6; guidance raise 5; earnings beat 4; contract win or upgrade 3; product launch 2; sympathy or macro 1;
  - +1 for a confirmed primary source (8-K, press release, FDA letter), −2 if unconfirmed;
  - +1 if fresh since the prior close;
  - +1 for a large surprise;
  - −1 if already priced (a gap above 3 ATR).
- **Grade:** score 8 = A+ … 0 = C−. Bearish types (miss, guidance cut, downgrade, offering) are skipped because the desk is long-only.
- **Bar:** the grade must be at least B−.

**Agent 2, Regime & Structure, the hard Trade Day / No-Trade Day gate.**

- **Market: NO_TRADE_DAY if any of:**
  - a macro event is marked blocking;
  - SPY and QQQ are both below their prior close *and* their open (tone −2 each);
  - SPY's opening gap exceeds 1.5 ATR14;
  - no stock passes.
- **Stock: all of:**
  - open above $5;
  - gap ≥ 0.25 ATR14 (flagged above 2 ATR);
  - first-5-minute RVOL ≥ 1.5;
  - the 09:30–09:35 bar closes above the open;
  - the nearest daily resistance is at least 0.5 ATR above the entry.
  - The entry is the 5-minute high + $0.01.

**Agent 3, Execution & Risk (the Sosnoff rule).**

- **Sizing:**
  - risk = min(fixed $400, 1% of account);
  - stop = 0.25 × ATR14, which is also reported in bps;
  - shares = floor(risk ÷ stop).
- **Floor:** risk below 0.5% of the account is flagged.
- **Intraday Margin Level cushion:** after the trade, 1 − (open notional + new notional) ÷ leverage (4×) ÷ equity must be ≥ 25%. Otherwise the share count is cut to the largest that keeps the cushion. That is the only size change.

**Agent 4, Red Team:** exactly three reasons to skip. The setup's own flags come first, then standing ones.

## Mode `swing`: swing options, evening or weekly

**Universe:** the latest CYBORG-LEADER-v1 top 10 (`reports/cyborg/leader_v1/watchlist_*.json`) plus the 3–5 core leaders in `configs/desk_watchlist.json`.

**Agent 1, Catalyst & Calendar.**
- **Hard BLOCK, to avoid IV crush, if:**
  - the next earnings date falls between today and the planned exit (the earlier of 21 DTE and 30 sessions); or
  - the date is unknown.
- The date comes from your input, or from CYBORG's SEC-based estimate.
- Revisions and catalysts are recorded as you enter them.

**Agent 2, CTA Trend & Pullback Filter.** The owner's rule of 2026-12-10: no RSI-14, MACD or ROC. Pullbacks are measured directly in ATR and percent.

- **Trend:** SMA50 > SMA200, SMA60 > SMA200, close > SMA200, and close > SMA50 (added in v1.1, owner 2026-12-11: a close below the 50-DMA already meets the swing exit rule, so it is never an entry).
- **Strength:** 63-session return minus SPY's 63-session return > 0.
- **Pullback:** (20-session high − close) ÷ ATR14 between 1.0 and 3.0, and no more than 15% off that high.
- **Contraction:** ATR5 ÷ ATR14 ≤ 0.85. The 5-session high–low range is also reported in ATR14.
- **ATR:** the simple mean of true range. Every value uses only bars up to the latest, which a test checks.

**Agent 3, Options Structurer.**

- **Contract:**
  - calls only;
  - 30–60 DTE preferred, up to 120 allowed ("60+");
  - delta 0.60–0.80, aiming for 0.70;
  - in the money against the last close, with the ask at least intrinsic value;
  - spread ≤ 10% of mid, open interest ≥ 100;
  - IV ÷ HV20 ≤ 1.5 when HV is given;
  - a quote time is required.
- **Pricing and size:**
  - bought at the ask;
  - R = ask × 100 + fees to open and to close at $0.01 (the Desk's Robinhood fees);
  - contracts = the most whose R fits within 2% of the sleeve ($500 at $25k).
- **Rejection:** zero contracts means REJECTED_OVER_BUDGET. That is common for 70-delta calls on large caps; the desk never rounds up.
- **Exits:**
  - a stop on a daily close below the 50-DMA, or the premium down 40%;
  - a time exit at 21 DTE or 30 sessions.

**Agent 4, Red Team.**
- Gives three bullets.
- Then checks sector correlation against the open swings in the journal: more than 2 in one sector blocks.
- Also checks the 10-position limit.

## Agent 5: Post-Trade & Process Auditor (shared)

- **Format:** append-only and hash-chained JSONL. Every line carries `seq`, `prev_sha256` and `sha256`. An edited line breaks the chain, and reading refuses the file.
- **Logged:** TAKEN *and* SKIPPED setups are both logged, so skipped trades count in the process score.
- **Process and P&L kept apart:**
  - `process` holds rules followed or broken, and a broken entry must name its rule(s).
  - `outcome` holds P&L and R, allowed only on a CLOSED entry.
  - The summary reports the rule-following rate and total P&L side by side, never blended. It carries a small-sample flag below 30 closed trades.

## Role prompts (reusable)

Use these as written for a person, a subagent or a future checklist. Each agent answers only its own questions and passes the next agent a verdict, never a recommendation.

1. **Catalyst agent.** "List each overnight catalyst with its type, primary source and release time. Score it with the rubric in this playbook and give the grade. Say if it is bearish. Do not predict price."
2. **Regime agent.**
   - Day: "From the inputs, state SPY and QQQ tone, SPY's gap in ATR, each stock's gap in ATR, RVOL and room to resistance. Output TRADE_DAY or NO_TRADE_DAY with the rule that fired."
   - Swing: "Report SMA50/60/200, RS vs SPY, the pullback in ATR and percent, and ATR5/ATR14. PASS only if every check passes; no oscillators."
3. **Execution agent.** "Apply the formula: risk = min(fixed $, 1% of account), stop = 0.25 × ATR14, shares = floor(risk ÷ stop), then the IML cushion. For options, R = full premium + fees and contracts = the most within 2% of the sleeve. Do not accept a size from anyone."
4. **Red-team agent.** "Give exactly three reasons not to take this trade, specific to this setup first. Check sector overlap with open swings. You have no veto on taste, only on a broken rule."
5. **Auditor agent.** "Log the decision, whether every rule was followed, which were broken, and the bear case. Record P&L only when the trade is closed. Report process and P&L separately."

## v1.1: live fetch and subagents (2026-12-11)

| When | Command | What it does |
|---|---|---|
| Evening | `/desk-swing`, or `.venv/bin/python scripts/arca_desk.py --mode swing --fetch` | CYBORG top 10 + core leaders: daily bars and earnings fetched, v1 checks run; v1.2: for trend-passing names the call quotes (Yahoo) and EPS revisions (Alpha Vantage) are fetched, the call leg priced, the share fallback computed beside it |
| Evening, your quotes | `... --mode swing --fetch --chain FILE` | Optional since v1.2: your own quotes (`{TICKER: [{expiry, strike, right, bid, ask, delta, iv, open_interest, quote_time}]}`) replace the fetched chain for those tickers |
| Pre-market | `/desk-day`, or `... --mode day --fetch` | Prior bars, ATR14, auto levels, quotes, 8-Ks, headlines, macro; gate PENDING_OPEN, PREVIEW sizes |
| After 09:36 ET | `... --mode day --fetch` (or Fetch day in the portal) | v1.2: the 09:30–09:35 bar, SPY/QQQ opens and same-source RVOL from Yahoo; baseline catalyst grades; the full v1 gate and the Sosnoff sizer. An earlier, unfinished intraday cache is refetched automatically. `--catalysts FILE` and `--set T.field=..` still override |

- **Where files go:** everything lands in `data/desk/live_cache/<date>/` (`*_inputs.json`, the result, `candidates_*.json`, `raw/`). Bars are cached per day; quotes and news are refreshed on every run. `--refresh` refetches bars.
- **Subagents:** `desk-catalyst` (grades) and `desk-critic` (three bear bullets). They are read-only, and they read only `candidates_*.json`, so they see passing names only.
- **Baseline agents (v1.2, `src/desk/baseline_agents.py`):** every fetch grades each day name from Finnhub headlines since the prior close, Finnhub earnings actual vs estimate and SEC 8-Ks (no match = type `none`, C-), and writes `critic_<mode>.json` with three bullets per row. Without an 8-K or press-wire source a headline caps at C+, below the B- floor, so a keyword false positive cannot make a candidate. Subagent or owner output overwrites both; an overwritten subagent critic is kept as `critic_<mode>.prev.json`.
- **Source caveats (v1.2):** Yahoo Finance's public JSON is unofficial and keyless; option quotes may be delayed up to 15 minutes, and delta/IV are Black-Scholes values solved from the mid (r = ^IRX, no dividend). RVOL never mixes sources: vendors' 09:30 volumes differ materially. Alpha Vantage's free tier allows 25 revision requests a day. Macro is a static list.
- **Share fallback:** the same $500 budget, a stop at the 50-DMA (never closer than 1×ATR14), notional at most 20% of the account. It also refuses a close at or below the 50-DMA, which the trend filter now rejects first.

## Known limits

- **Every threshold is a starting value, not an optimised one.** Changing one is a config change: note it in the config's history before using it.
- **The day mode measures breakouts that Arca's own data has just priced.** SIP-ORB5-SLIPCENSUS-v2 (2026-12-11) found the opening-range stop-limit entry fills poorly: 77% of the order went unfilled at Q_A, with a round-trip cost of 0.12R. So treat the day-mode entry price as optimistic and log fills honestly.
- **CYBORG's list is `INTERIM_20D_WARMUP` until 2027-02-04,** and it is `RULE_SCREEN_UNTESTED`.
- **Ask-price R makes most 70-delta large-cap calls too big for $500.** The desk reports that instead of resizing.
