# Replay execution validation

**Active model for new research: `replay_resting_limit_v2`.** IOC and v1 stay for reproducing saved results only. The reference suite ran on synthetic data. Agreement between two minute-bar models shows they are consistent. It does not show that any fill could have happened in a real market, and the execution models stay classified **EXECUTION MODEL UNVERIFIED**.

## Method

`tests/reference/fill_reference.py` imports nothing from Arca. It works in whole ticks and cents, and takes no position on a same-minute conflict: it walks every price path a minute's OHLC allows and returns the set of outcomes. A production model must land on the worst outcome in that set, and must flag the trade if the set holds more than one. This catches an assumption the engine and its documentation share, which comparing against saved runs cannot.

`tests/test_replay_execution_reference.py`:

| Check | Size | Result |
|---|---|---|
| Hand-calculated scenarios, arithmetic written in the test | 27 tests, both engines where they apply | Pass |
| IOC against the reference, random minutes | 6,000 trials, 1 and 3 ticks, both sides | Agrees, apart from D1, the only class of difference |
| Resting limit against the reference | 6,000 trials | Agrees, no exceptions |
| Sizing against exact fractions | 4,000 random account states | 0 mismatches |
| Planted bugs in temporary engine copies | 13, such as target on touch, wrong slippage sign, no fees, order never expires | 13 of 13 caught. `reports/futures/replay/mutation_v1.json` |

Covered: limit eligibility, IOC versus resting, order timing, stop and target activation, same-minute conflicts, gaps, 0.25 and 0.10 ticks, $2 and $5 multipliers, commissions, 1 and 3 tick slippage, session boundaries, forced flat, and risk and liquidity caps.

**Not covered because the model does not have them:** market entry orders and partial fills. Exits at a stop, gap or forced flat behave as market orders. A test records that a 10-lot fills in full in a minute that traded 1 lot.

## Discrepancies found

| # | Finding | Effect | Action |
|---|---|---|---|
| D1 | **IOC defect.** A minute opening through the target and later reaching the stop is booked as a stop and flagged ambiguous. The open comes first, so a resting target would already have filled. Found only by the path reference | Conservative. All 112 trades in the 24 verified runs have zero ambiguous bars, and D1 always raises that flag, so no saved result is affected | Left in IOC, which stays frozen by version. Fixed in resting v1 |
| D2 | **IOC cancels on its own slippage.** An open exactly at the limit prices one tick past it and cancels, though a real marketable limit would fill | Mixes cost stress with fill eligibility. This is why 3-tick IOC runs fill so little (saved: 17% of MNQ, 0 of 120 MES) | Resting v1 caps at the limit |
| D3 | **IOC charges slippage on limit entries.** The specification applies slippage to market and stop fills only | Conservative, and differs from the specification | Documented. Resting v1 charges it only on marketable opens, capped |
| D4 | **IOC treats a fill through the stop as no trade.** The specification says gap-through-stop executions remain losses | Slightly flatters IOC | Resting v1 records the loss |
| D5 | **The $250 cap limits planned risk, not loss.** A gap test lost $622.20 on $232.20 planned | Applies to both models. The account floors still bound the account model only at the next observable price | Stated, not changed |
| D6 | **No size check on the fill minute.** The 1% cap reads the signal bar, and any quantity fills in full | Optimistic for both, at most 10 lots | Stated. Needs trade data |
| D8 | **Same-bar re-entry, in IOC and v1.** The specification says "no same-bar reentry after an exit", and the frozen lock lets a signal complete on the exit bar's own close. Found from the 2025-10-09 trade | One MNQ trade across six presets: +$1.56 on Structure Reclaim 5m. On MES Structure Reclaim 5m, v2 removes a +$393.96 same-bar winner on 2025-09-09, taking saved M1 from -$650 to -$1,044. IOC and M1 stay frozen, so saved results keep this | Fixed in `replay_resting_limit_v2`, refused as `SAME_BAR_REENTRY_BLOCKED` |
| D7 | **Registered M1 treats the whole fill minute as exposed**, including prices before the fill. Resting v1 does not | Confirmed on real data: v1 reproduces all 6 MNQ 2R M1 runs trade for trade. Excursion and drawdown bounds may still differ | Closed for exits |

Sizing, fees, tick arithmetic, forced flat, session boundaries and caps showed no defect.

**Status of each known item**

| Item | Resolution |
|---|---|
| D1 sequencing | Active model takes a target already through at the open first. IOC unchanged. 0 of 112 saved IOC trades affected |
| D2 stress and eligibility | Separated in `src/backtest/execution_reports.py`: cost on identical fills, order eligibility, fill probability. See the ladder below |
| D3 limit semantics | Active model never fills worse than the limit. Remaining: it charges slippage on a marketable open where the specification and native do not, which is conservative. It accounts for the 1-tick entry gaps seen on matched trades |
| D4 gap risk | Planned and realised loss are both reported, with trades over plan. 0 of 56 MNQ trades went over plan. The cap still bounds only planned risk |
| D5 sizing and flat | Checked against exact arithmetic and native: all 56 matched MNQ trades have equal size. Partial fills stay unsupported, recorded as a limitation |

**Fill ladder, identical signals, six MNQ 2R presets** (`reports/futures/claude_research/fill_ladder_v1/ladder.json`, on v1 rules):

| Preset | IOC 1t | IOC 3t | Resting 1t | Resting 3t | Same fills +2t | Touch fills | 2 ticks through | Market entry |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Opening range 5m | 3, -$209 | 1, -$146 | 3, -$209 | 3, -$212 | -$215 | 3, -$209 | 3, -$209 | 3, -$209 |
| Trend pullback 5m | 13, -$372 | 4, -$2 | 19, -$136 | 19, -$165 | -$192 | 19, -$136 | 19, -$136 | 19, -$140 |
| Structure reclaim 5m | 10, +$269 | 4, -$169 | 14, +$182 | 14, +$137 | +$88 | 14, +$182 | 14, +$182 | 14, +$174 |
| Opening range 15m | 1, -$143 | 0, untested | 1, -$143 | 1, -$144 | -$145 | 1, -$143 | 1, -$143 | 1, -$143 |
| Trend pullback 15m | 10, +$450 | 2, +$165 | 11, +$253 | 11, +$244 | +$217 | 11, +$253 | 11, +$253 | 11, +$248 |
| Structure reclaim 15m | 7, +$261 | 1, -$235 | 8, +$36 | 8, +$12 | -$8 | 8, +$36 | 8, +$36 | 8, +$31 |

Reading it: IOC's positive figures depend on which trades it skips, not on better execution. Fill-probability assumptions change nothing here, because no MNQ trade turns on a tick at the limit, and these samples are small. Costs alone move results by tens of dollars on the same fills.

## What minute bars cannot settle

| Question | Needs |
|---|---|
| Which came first inside a minute: stop, target or limit | Trades, or quotes and trades |
| Whether a touch fills a resting order, and queue position | Depth and queue data. Trades alone give only bounds |
| True slippage on stops and at the open | Top-of-book quotes, ideally real fills |
| Partial fills, and whether size was available | Trades with sizes |
| Latency between signal and order | Own order records |
| Whether fills match a real account | Independent native trade evidence, meaning broker statements. Broker execution stays disabled |
| Commission accuracy | Current fee schedule. $1.22 is the registered value |

## Local versus TradingView, trade by trade

Six MNQ 2R presets, registered first, against saved native exports at 1 tick. No new native run: Claude's TradingView grant is read-only. Evidence: `reports/futures/claude_research/native_reconciliation_v{1,2}/`.

| Model | Native trades | Local trades | Matched | Same entry time | Native only | Local only |
|---|---:|---:|---:|---:|---:|---:|
| IOC | 58 | 44 | 44 | 40 | 14 | 0 |
| `replay_resting_limit_v1` | 58 | 56 | 56 | 55 | 2 | 0 |
| `replay_resting_limit_v2` | 58 | 56 | 56 | **56** | 2 | 0 |

| Difference | Class | Evidence |
|---|---|---|
| IOC versus resting limit | **Genuine order semantics** | Accounts for 12 of the 14 IOC misses. The rule was taken from the specification, not tuned to native |
| 2025-10-09, Structure Reclaim 5m | **Local defect D8, fixed in v2** | Native fills the 10:05 signal after a 09:5x stop, because Pine line `lastExitBar != bar_index` and the specification forbid same-bar re-entry. v1 took the 10:00 signal on the exit bar. v2 matches: same time, same exit. Entry differs by one tick from D3: -$241.32 against -$238.32 |
| 2025-10-09, Trend Pullback and Structure Reclaim 15m | **Genuine order semantics** | The -$242.88 native loser that IOC skipped. Resting fills it exactly: 25279.25, 25249.50, -$242.88 |
| 2025-08-01, Opening Range 5m, short, -$241.22 | **Hourly construction** | Local trend 0, so filtered. With the 15:30 stub included the trend at that bar is -1. Measured directly |
| 2025-11-05, Structure Reclaim 5m, short, -$236.10 | **Hourly construction** | Same mechanism: local 0, with stub -1. Stub changes trend on 51 of 1,194 hourly bars |
| 2025-09-16, 967-tick entry gap | **Contract and roll** | MNQ1! had rolled before the recorded roll day. P&L differs by $12 |
| `calc_on_order_fills` | **Unresolved platform risk** | Native results stay potentially contaminated, and cannot support promotion |

Net against native on matched trades is within a few dollars, apart from the roll case. Both native-only trades are losers, so the six-hour local series flatters these two presets relative to native: -$208.66 against -$448.38 and +$183.22 against -$40.88. Which hourly construction is correct is a specification question, not settled here, and no rule was changed. This is agreement between two simulators on minute-level data, and neither is a real fill record.

The trades added by resting were net losers in saved results: MNQ -$1,074.26 on 16, MES -$1,384.90 on 18.
