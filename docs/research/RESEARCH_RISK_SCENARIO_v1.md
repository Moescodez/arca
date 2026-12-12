# Research risk scenario v1: $1,000 nominal risk per trade (adopted 2026-11-13)

**Direction (owner, 2026-11-13):**
- Use $1,000 nominal risk per trade as the primary illustrative sizing for new strategy research and backtesting. Compare $250 and $500 when useful.
- Keep the R-based thresholds. Never multiply hypothetical profits into "executable" returns.

**Scope:** research only, not authorisation for live trading.

**Unchanged:**
- MNQ-C1's frozen $250 rule;
- every registered trial;
- the paper-execution protocols;
- the R thresholds of [research admission gates v2](RESEARCH_ADMISSION_GATES_v2.md).

**Policy and code:**

| Item | Path |
|---|---|
| Policy | [configs/research_risk_scenarios_v1.json](../../configs/research_risk_scenarios_v1.json) |
| Sizing code | `src/research/risk_scenarios.py` (`size`, `resize`, `summarize`) |
| Tests | `tests/test_risk_scenarios.py` |
| Application to saved ledgers | `scripts/research/risk_scenario_report.py` |

## Method
- **Contracts:** floor(nominal risk ÷ planned risk per contract). Planned risk per contract = (stop distance + 2 reserve ticks) × tick value + round-trip fee, as in the paper kernel. Zero contracts means the trade is not executable at that risk.
- **Products and fees** (frozen research values):

  | Product | Round-trip fee |
  |---|---|
  | MNQ, MES | $1.22 |
  | MGC | $1.92 |
  | GC | $4.32 (whole tens of MGC become GC, which is cheaper) |

  NQ and ES fees are not on file, so index strategies are sized in micros only. Above a funded account's micro limit they would need minis, which have no fee on file.
- **Fills:** the saved ledger's fills (modelled slippage included), at the same price for every contract. There is no market impact beyond the liquidity check.
- **Stress:** 2 extra ticks on each side for every contract. That is harsher than the saved 3-tick arms: C1 Candidate B −0.134R against −0.117R saved, Fed-cycle −0.058R against −0.052R.
- **Liquidity:** contracts ≤ 1% of the prior 5-minute volume. That is NQ volume as a proxy for MNQ. Gold ledgers carry no volume, so liquidity is not evaluated for them.
- **Funded-account fit:** frozen research values, not current vendor rules.

  | Account | MLL | DLL | Micro limit | MGC limit |
  |---|---|---|---|---|
  | 50K | $2,000 | $1,000 | 50 | 30 |
  | 100K | $3,000 | $2,000 | 100 | 60 |
  | 150K | $4,500 | $3,000 | 150 | 90 |

  A strategy fits only if its max closed-trade drawdown is below the MLL, its worst stressed trade and worst day are below the DLL, and its contracts are within the limit. Touch counts as breach.
- **Capital:** 2 × max drawdown, so the historical worst is at most 50% of capital. Margin is not on file.
- **R:** stop-distance risk at entry, the same unit as the gates. A trade's R barely changes with size; only fees per contract change it.
- **Nominal is not a ceiling:** stop slippage beyond the 2 reserve ticks and the stress ticks can make a loss exceed the nominal risk.

## Applied to the saved ledgers
These are re-sized saved fills: no signal rerun, no bar read. Output: `reports/research/risk_scenarios_v1/RESIZED.json` (sha256 `a11ac91d…`). Registry decision: `ARCA-RESEARCH-RISK-SCENARIO-v1-RESIZE-1`.

**None of these is a candidate.** All failed or were never hypotheses. The tables show what the scenario reveals, not returns.

### Primary scenario: $1,000 nominal risk

| Strategy (ledger) | Contracts, mean (max) | Risk used | Net R | Net $/trade | Net $ total | Gross $ | Stressed net $ (R) | Max DD $ (R) | Worst losing streak | Worst day | Liquidity breaches | Capital for DD ≤ 50% | Funded fit |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| C1B/PRIMARY (MNQ) | 31.0 (148) | 97% | -0.062 | -48 | -25,230 | -5,356 | -57,810 (-0.134) | 50,062 (57.7R) | 10 trades, -9,657 | -1,966 | 77/526 | 100,124 | none |
| FOMCC/PRIMARY (MNQ) | 5.7 (9) | 92% | -0.045 | -41 | -15,419 | -12,798 | -19,717 (-0.058) | 21,657 (24.4R) | 11 trades, -10,422 | -996 | 1/374 | 43,315 | none |
| FOMCC/CONTROL (MNQ) | 5.9 (10) | 92% | +0.058 | +51 | +22,517 | +25,678 | +17,335 (+0.045) | 22,612 (26.4R) | 12 trades, -11,219 | -996 | 0/442 | 45,224 | none |
| FOMCC/ALL (MNQ) | 5.8 (10) | 92% | +0.010 | +9 | +7,098 | +12,881 | -2,382 (-0.002) | 24,490 (26.5R) | 23 trades, -21,641 | -996 | 1/816 | 48,980 | none |
| IMOM2/MNQ (MNQ) | 2.5 (3) | 82% | -0.029 | -25 | -4,253 | -3,730 | -5,111 (-0.035) | 5,982 (7.0R) | 8 trades, -1,682 | -907 | 0/171 | 11,963 | none |
| IMOM2/MES (MES) | 4.1 (5) | 93% | -0.037 | -34 | -5,634 | -4,800 | -9,054 (-0.060) | 5,956 (6.6R) | 6 trades, -1,890 | -987 | 0/168 | 11,913 | none |
| G3/A_QUIET (MGC) | 25.7 (80 incl. GC) | 97% | -0.061 | -54 | -23,225 | -15,339 | -67,865 (-0.176) | 42,474 (47.6R) | 9 trades, -7,985 | -980 | n/a | 84,948 | none |
| G3/A_UNFILTERED (MGC) | 23.3 (80 incl. GC) | 97% | -0.062 | -55 | -67,712 | -47,020 | -183,484 (-0.166) | 83,759 (94.8R) | 14 trades, -11,025 | -985 | n/a | 167,517 | none |
| G3/B_QUIET_MGC (MGC) | 19.4 (37 incl. GC) | 97% | -0.090 | -83 | -20,222 | -16,418 | -39,246 (-0.175) | 31,534 (34.6R) | 8 trades, -5,178 | -980 | n/a | 63,069 | none |

The table skips the $250 row for IMOM v2 MNQ because none of its trades fit within $250.

### $250, $500 and $1,000 compared

| Strategy | $250: net $/trade, max DD $, fit | $500: net $/trade, max DD $, fit | $1,000: net $/trade, max DD $, fit |
|---|---|---|---|
| C1B/PRIMARY | -10, 11,290, none | -24, 24,306, none | -48, 50,062, none |
| FOMCC/PRIMARY | -8, 4,348, 150K | -20, 9,914, none | -41, 21,657, none |
| FOMCC/CONTROL | +6, 5,209, none | +21, 10,417, none | +51, 22,612, none |
| FOMCC/ALL | -0, 5,999, none | +2, 11,439, none | +9, 24,490, none |
| IMOM2/MNQ | not executable | -8, 1,994, 50K, 100K, 150K | -25, 5,982, none |
| IMOM2/MES | -8, 1,407, 50K, 100K, 150K | -16, 2,813, 100K, 150K | -34, 5,956, none |
| G3/A_QUIET | -18, 11,862, none | -30, 22,381, none | -54, 42,474, none |
| G3/A_UNFILTERED | -18, 24,916, none | -31, 46,654, none | -55, 83,759, none |
| G3/B_QUIET_MGC | -22, 7,817, none | -44, 16,163, none | -83, 31,534, none |

## What the scenario shows
1. **Size does not change expectancy in R; it scales the dollars both ways.**
   - Fed-cycle odd weeks: +0.058R becomes +$51 a trade at $1,000.
   - That comes with a $22,612 drawdown (3.4 years of its average net) and a 12-trade losing streak of −$11,219.
   - The every-day benchmark turns negative under stress at every size.
2. **$1,000 of risk is executable in contract terms for these rules,** at 82–97% of the budget, but not inside the frozen funded-account limits.
   - **DLL:** under stress, one stop-out loses more than the nominal $1,000 (worst stressed trade −$913 to −$1,235). That reaches the 50K DLL.
   - **MLL:** losing streaks of 6–23 trades cost $1.7k–$21.6k against MLLs of $2,000–$4,500.
   - **Result:** no strategy fits any funded account at $1,000; the MLL alone rules out the 150K account. At $250, the Fed-cycle even-week arm fits only the 150K account, and it loses money. IMOM fits at $500 only because its trades rarely move far from entry relative to its very wide stops.
3. **Tight-stop rules hit contract and liquidity limits first.**
   - **C1 Candidate B at $1,000:** a mean of 31 micros, a maximum of 148. That breaches the 1% volume rule on 77 of 526 trades, and needs NQ minis above 50 or 100 micros. Their fee is not on file.
   - **Gold at $1,000:** needs GC (up to 8 GC with MGC). The cheaper GC fee lowers the fee drag, from −0.088R to −0.061R net for A_quiet. That does not change the sign.
4. **Integer sizing matters at small budgets.** At $250, Fed-cycle trades get 1 or 2 micros depending on the stop. Dollars per trade therefore do not track R: odd weeks are +0.058R but +$6 a trade.

## Reporting rule for new research (from 2026-11-13)
Every new strategy result reports the $1,000 scenario, and $250/$500 when useful, from the same saved fills, with:
- net expectancy in R and dollars;
- gross, net and stressed net;
- max drawdown in R and dollars;
- the worst losing streak and worst day;
- contracts, risk used and trades that are not executable;
- liquidity breaches;
- capital for drawdown ≤ 50%;
- funded-account fit.

Dollar figures are illustrations of sized risk, not executable returns. A strategy still has to pass qualification and independent validation.
