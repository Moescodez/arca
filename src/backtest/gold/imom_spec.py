"""GOLD-IMOM-SPEC-v1: gold intraday momentum into the COMEX settlement (Baltussen, Da, Lammers & Martens, JFE 2021).

STATUS: APPROVED by the owner on 2026-11-06 ("Approve registration", in answer to "Register TF-GOLD-IMOM-SETTLE-v1 as
drafted?"), so the drafted market-order model is accepted too. Drafted the same day on the owner's instruction ("Draft the
COMEX gold settlement-momentum strategy specification only"); no bar was read while drafting it. SPEC and SOURCE are
unchanged from the draft except the status field: DRAFT_SHA256 is the draft's hash, checked in tests/test_gold_imom_spec.py.
The economics below come from the paper's published statistics, the frozen cost table and calendar arithmetic only.
Rule and engine: imom_rules.py; statistics: imom_analysis.py; runner: scripts/gold/imom_v1.py.
Human-readable version, with the independent-review checklist: docs/xauusd/IMOM_SETTLEMENT_MOMENTUM_PREREGISTRATION_DRAFT.md.

Binding only once the owner approves it and it is registered, before any 13:00-13:30 ET return on 2019-2024 is computed.
Any change after registration is a new versioned spec and a new counted trial.
"""

from __future__ import annotations

from src.backtest.gold.registry_events import digest

NAME = "GOLD-IMOM-SPEC-v1"
TRIAL = "TF-GOLD-IMOM-SETTLE-v1"
STATUS = "APPROVED"
DRAFT_STATUS = "DRAFT_NOT_REGISTERED"
DRAFT_SHA256 = "d3c6971033d5445daceac316de74a1e0957e75df0950075d5760b10a4c1bbf9a"
APPROVAL = "owner, 2026-11-06 ('Approve registration', answering 'Register TF-GOLD-IMOM-SETTLE-v1 as drafted?')"
SEED = 20261106
SIGN_FLIP_DRAWS = 100_000
BOOTSTRAP_DRAWS = 10_000
NEWEY_WEST_LAGS = 5
STOP_FRACTION = 0.0075                    # catastrophic stop, 0.75% of the actual entry price
ENTRY_ORDER_END_ET = "13:05"
STAGES = {"R_replication": ("2019-01-02", "2020-12-31"), "P_post_publication": ("2021-01-04", "2024-10-31")}
STAGE_R_SPLIT = {"inside_paper_sample": ("2019-01-02", "2020-05-01"), "after_paper_sample": ("2020-05-04", "2020-12-31")}
STRICT_POST_ONLINE = ("2021-05-04", "2024-10-31")   # the journal article went online 2021-05-04
MIN_SESSIONS = {"R_replication": 350, "P_post_publication_executed": 700}
MIN_EXECUTABILITY = 0.80

SOURCE = {
    "paper": "Baltussen, G., Da, Z., Lammers, S., Martens, M. (2021). Hedging demand and market intraday momentum. "
             "Journal of Financial Economics 142(1), 377-403. Received 16 Jan 2020, accepted 23 Sep 2020, online 4 May 2021",
    "read": "Full text read 2026-11-06 from the published article's PDF (text extracted locally); figures below are quoted from it",
    "gold_definition": "COMEX gold (GC), trading hours 08:20-13:30 local (New York) time, 9,044 daily observations 1984-01-05 to 2020-05-01 (Table 1/A3)",
    "returns": "Trading day t = 24 hours from the close of t-1 to the close of t. r_ROD = P(c-30,t) / P(c,t-1) - 1 "
               "(13:30 ET yesterday to 13:00 ET today); r_LH = P(c,t) / P(c-30,t) - 1 (13:00 to 13:30 ET)",
    "data": "Tick Data LLC one-minute intervals (open, close, volume); most liquid contract, rolled when the next contract's "
            "daily tick volume exceeds it; Barndorff-Nielsen et al. (2008) filters",
    "timing_rule": "Eq. (12): eta(r) = r_LH if r > 0, otherwise -r_LH. Holds the last half hour only",
    "gold_estimates": "Table B3, GC alone: beta_ROD 1.09 (t 2.95), R2 0.25%, out-of-sample R2 0.08%; beta_ONFH 1.43 (t 2.98), R2 0.23%, OOS R2 0.18%",
    "pooled_estimates": "Metals pooled beta_ROD 1.19 (t 4.50), R2 0.26%. Commodity 1/N timing portfolio eta(r_ROD): 4.34% a year, "
                        "volatility 3.05%, Sharpe 1.42, success rate 0.56; Always Long -0.68%",
    "costs_in_paper": "'we do not consider transaction costs'; the authors say the effect 'might not be exploitable' to many investors "
                      "after costs, and show a positive net Sharpe only for S&P 500 futures at one tick",
    "inference_in_paper": "t-statistics clustered on time and market; OOS R2 from an expanding window of at least 500 observations",
    "mechanism": "Hedging of short-gamma positions (options dealers, leveraged ETFs) trades with the day's move near the close",
}

SPEC = {
    "name": NAME, "trial": TRIAL, "status": STATUS,
    "classification": "CONFIRMATORY historical test of one published rule, on GC signals with MGC execution. A pass is not validation: "
                      "independent forward validation is required before any promotion. Broker execution stays disabled",
    "hypotheses": {
        "H_R": "Replication: in 2019-2020, the sign of r_ROD predicts r_LH in GC (slope beta > 0), as the paper reports for 1984-2020",
        "H_P": "Profitability (primary): in 2021-2024, trading MGC 13:00-13:30 ET in the direction of r_ROD earns a positive mean "
               "net return per contract under stress costs",
    },
    "fixed_from_the_paper": ["13:00 and 13:30 ET window edges", "r_ROD definition", "timing rule eq. (12)", "no session filter by news or size"],
    "deviations_from_the_paper": [
        "Roll: Arca's frozen roll rule v2 (liquid months G J M Q Z, volume crossover, forced 3 business days before first notice); "
        "roll sessions are excluded from evaluation. The paper rolls on daily tick volume",
        "Data: Databento GLBX.MDP3 one-minute trade bars (GOLD-GC-HIST-ADMISSION-v1-history, GOLD-MGC history admission v2), not Tick Data; "
        "no Barndorff-Nielsen filter beyond the admission's bar-quality rules",
        "r_ROD = 0 exactly: no trade (the paper goes short). Expected to be very rare; counted",
        "Execution adds a 1-tick-adverse market entry at the 13:00 minute open, a catastrophic stop, MGC fees and the MGC liquidity cap; "
        "the paper's eta uses close prices, no costs and no stop",
        "Holiday rule excludes US federal holidays, Good Friday, the day after Thanksgiving, 24 and 31 December",
    ],
    "data": {
        "signal": "GC front contract by roll rule v2, Databento GLBX.MDP3 ohlcv-1m, GOLD-GC-HIST-ADMISSION-v1-history "
                  "(2019-12-31 cut at 13:54Z: that date is excluded by the holiday rule)",
        "execution": "MGC front contract by roll rule v2, Databento GLBX.MDP3 ohlcv-1m, admission v2 (deterministic snapshots)",
        "partition": "GOLD-MGC-HIST-PARTITION-PLAN-v1 validation partition 2019-01-02..2024-10-31; one 13:29 ET reference minute from the "
                     "warm-up partition (2018-12-28) for the first session",
        "licence": "Databento usage drawn from the owner's credit; private research only; nothing published",
        "never": ["2026-H2 sealed holdout", "2026-H1 (consumed by F1)", "2025 (spent development data) for any strategy output",
                  "any new purchase or download", "Massive data mixed with Databento"],
        "timestamps": "Bars are stamped at their start, UTC; all window edges are America/New_York and follow daylight saving",
    },
    "sessions": {
        "session": "Arca session date t (18:00 ET on t-1 to 17:00 ET on t)",
        "eligible": "a weekday not excluded by the holiday rule (hist_calendar.excluded_sessions) and not a roll session",
        "prior_session": "the most recent earlier weekday not excluded by the holiday rule (a roll session counts as a prior session)",
        "required_minutes": "GC minute starting 13:29 ET on the prior session and GC minute starting 12:59 ET on t, both on t's front "
                            "contract; else MISSING_REFERENCE or MISSING_SIGNAL_MINUTE (no fallback, counted by year)",
        "calendar_counts": "Holiday rule only, before roll and data-gap exclusions: Stage R 495 sessions (331 inside the paper's sample, "
                           "164 after it), Stage P 952 (869 after the article went online). About 5 roll sessions a year are excluded too",
    },
    "signal": {
        "r_ROD": "close(GC minute starting 12:59 ET, t) / close(GC minute starting 13:29 ET, prior session) - 1, same contract",
        "decision_time": "13:00:00 ET, after the 12:59 minute is complete (completed-bar guard); nothing after 13:00 is visible",
        "direction": "long if r_ROD > 0, short if r_ROD < 0, no trade if r_ROD == 0",
        "causality": "Uses only minutes that end at or before 13:00 ET on t. Causal coverage and the completed-bar guard of the gold engine apply",
    },
    "execution": {
        "engine": "gold_dual_stream_v1 (DualStreamEngine): GC signal stream, MGC execution stream; no edit to replay_gold.py or replay_dual.py",
        "entry": "market order at 13:00 ET; fills at the open of the first MGC minute starting in [13:00, 13:05) ET + 1 adverse tick; "
                 "none: ENTRY_MINUTE_MISSING",
        "exit": "time exit at 13:30 ET: close of the last MGC minute seen starting before 13:30 ET - 1 adverse tick (engine convention). "
                "The fill time and exit minute are recorded",
        "stop": "catastrophic stop 0.75% of the actual entry price, rounded away from entry to the 0.10 tick, judged on MGC minutes, "
                "filled 1 tick beyond (engine rule). It is meant to bind rarely; every stop exit is reported",
        "quantity": "1 MGC contract per eligible session, fixed. Planned risk = stop distance x $10 + costs; under the $250 cap for any price below about $3,300",
        "liquidity_limit": "qty <= int(1% of MGC volume over [12:55, 13:00) ET), the frozen cap; 0 means LIQUIDITY_CAP_REJECTED. "
                           "MGC volume over [13:25, 13:30) ET is reported for the exit, not used",
        "one_trade_per_session": True, "flat_by": "13:30 ET, well before Topstep's 3:10 PM CT", "overnight": False,
        "order_type_note": "Time-triggered market orders. replay_resting_limit_v2 is the index-futures limit-order model and does not apply to "
                           "a fixed-time entry; the gold engine's market-fill model is used as in G3-QUIET v2. For owner confirmation",
    },
    "costs": {
        "table": "GOLD-MGC-COSTS-v1 (status PUBLISHED_RATE_UNCONFIRMED_FOR_ACCOUNT)",
        "base_per_contract": "$1.92 round turn + 1 adverse tick a side ($1 each) = $3.92 = 0.392 points",
        "stress_per_contract": "$2.50 round turn + 2 adverse ticks a side = $6.50 = 0.650 points (base + $2.58)",
        "spread": "One-minute trade bars carry no quotes, so the spread is assumed (1 tick a side base, 2 stress), not observed",
    },
    "parts": {
        "B_primary_mgc_execution": "GC signals, MGC fills, liquidity cap, 1 contract, base and stress costs. The primary endpoint",
        "A_gc_proxy": "GC signals and GC fills (same rules, same ticks), MGC point value and costs, no liquidity cap, all eligible sessions. "
                      "Labelled GC PROXY",
        "eta_gross": "Paper-style eta(r_ROD) on GC closes (12:59 close to 13:29 close), no costs, no stop: the replication series",
    },
    "account_risk": {
        "primary_ledger": "fixed_risk_ledger_v1, 1 contract, dollars per contract and basis points of notional; R = net / planned risk also reported",
        "frozen_account": "frozen_research_v1 thresholds ($250 per-trade cap, $500 daily lock, $2,000 trailing floor): frozen research values, "
                          "not current Topstep rules. 'Not breached' means only that the floor was not hit",
        "limits": ["one position, one contract, no adds", "no trading outside 13:00-13:30 ET", "broker execution disabled"],
    },
    "economics_before_data": {
        "basis": "Paper estimates, frozen costs, public annual-average gold prices (about $1,393 in 2019, $1,770-1,800 in 2020-2022, "
                 "$1,941 in 2023, $2,386 in 2024) and assumed mean absolute 13:00-13:30 moves of 7, 10 and 14 bp. No Arca bar was read",
        "identity": "Under a bivariate normal model, E[sign(r_ROD) x r_LH] = rho x E|r_LH|. Break-even needs rho > cost / E|r_LH|",
        "break_even_rho": "0.12-0.40 at base costs and 0.19-0.67 under stress across those scenarios, against the paper's GC estimate of "
                          "0.050 in-sample (R2 0.25%) and 0.028 out of sample (R2 0.08%)",
        "expected_gross_per_contract": "$0.28-$1.67 at the paper's estimates, below the $1.92 fee alone in every scenario and far below "
                                       "$3.92 base or $6.50 stress",
        "win_rate_note": "A win rate is not a sufficient statistic: the break-even rate depends on whether correct calls coincide with "
                         "larger moves. The registered analysis computes the mean of sign x move directly. The Phase 2 package's 56%/60% "
                         "figures used 2025 magnitudes only and are superseded by this section",
        "power": "Stage P has about 930 sessions. To pass at 50% power under stress needs a mean net of about $0.9-1.8 a contract, i.e. "
                 "rho of about 0.30-0.54. Power to detect the paper's gross slope: Stage R 0.30 (rho 0.05) / 0.15 (rho 0.028); "
                 "Stage P 0.46 / 0.22",
        "prior_expectation": "A pass needs a gold effect 6-11 times the paper's in-sample estimate. The expected outcome is NO_EDGE or "
                             "GROSS_EFFECT_NOT_ECONOMIC. The test's main value is closing the hypothesis with a preregistered result",
        "full_distribution": "Computed only in the registered run: the empirical distribution of sign x move per session (mean, quantiles, "
                             "tails), the break-even round-trip cost (the cost at which the mean net is zero) with a bootstrap CI, and "
                             "net figures at the actual entry prices",
    },
    "stage_R": {
        "period": "2019-01-02..2020-12-31. 2019-01-02..2020-05-01 lies inside the paper's own sample; 2020-05-04..12-31 is after the sample "
                  "and before the article went online",
        "test": "OLS r_LH = a + b r_ROD on Part A GC returns (12:59 close to 13:29 close); one-sided H1 b > 0 with Newey-West "
                "standard errors (5 lags); eta_gross mean with a one-sided sign-flip p",
        "verdicts": {"REPLICATED": "b > 0, p < 0.05", "CONSISTENT_NOT_SIGNIFICANT": "b > 0, p >= 0.05", "NOT_REPLICATED": "b <= 0",
                     "INSUFFICIENT_SAMPLE": "fewer than 350 sessions"},
        "reported": "b, t, R2 beside the paper's 1.09 (t 2.95) and 0.25%; both sub-windows; net figures for information only",
        "role": "Does not gate Stage P (power 0.30) and can never support an EDGE verdict",
    },
    "stage_P": {
        "period": "2021-01-04..2024-10-31, post-publication (the article went online 2021-05-04; strict sub-window reported)",
        "primary_endpoint": "Mean net dollars per contract per executed session, Part B, stress costs",
        "primary_test": "One-sided sign-flip randomization on per-session stress net (100,000 draws, seed 20261106), alpha 0.05; "
                        "95% bootstrap CI (10,000 draws)",
        "test_assumption": "Lag-1 autocorrelation of stress net within +/- 2/sqrt(n); if not, the Newey-West (5 lag) t-test must also give p < 0.05",
        "minimum": "700 executed sessions and executability >= 80% of eligible sessions",
        "gates_for_EDGE_CONFIRMED_HISTORICAL": [
            "primary p < 0.05",
            "base-cost mean net > 0",
            "Part A (GC proxy) stress mean net > 0",
            "no calendar year contributes more than 50% of total stress net, and stress mean net > 0 in at least 3 of 2021, 2022, 2023, 2024",
            "paired gross difference against Always Long and against Always Short both > 0 on the same sessions (direction-exposure check)",
            "frozen account not breached",
        ],
        "verdicts": {"EDGE_CONFIRMED_HISTORICAL": "every gate holds",
                     "GROSS_EFFECT_NOT_ECONOMIC": "eta_gross on executed sessions has one-sided p < 0.05 but a gate fails",
                     "NO_EDGE": "otherwise, with the minimum met",
                     "INSUFFICIENT_EXECUTION": "executability below 80%",
                     "INSUFFICIENT_SAMPLE": "fewer than 700 executed sessions"},
        "strong_label": "If the primary t-equivalent is >= 3.0 (Harvey, Liu & Zhu hurdle), the result is also labelled STRONG",
    },
    "secondary_reported": [
        "S1 Newey-West slope b on Stage P", "S2 eta_gross mean and sign-flip p", "S3 strict post-online sub-window 2021-05-04..2024-10-31",
        "S4 Part A minus Part B paired difference (cost of MGC execution)", "S5 pooled 2019-2024 net (descriptive)",
        "S6 by-year table: sessions, net, mean, win rate, profit factor, drawdown", "S7 break-even round-trip cost with bootstrap CI",
        "S8 payoff distribution of sign x move: quantiles, tails, stop exits", "S9 GC versus MGC r_ROD sign agreement (forward feasibility)",
        "S10 rejections by reason and year, exit-minute volume, fill-minute distribution",
    ],
    "multiple_testing": {
        "confirmatory": "One primary hypothesis (H_P), one endpoint, alpha 0.05. Stage R tests a different hypothesis (gross replication) and cannot yield an edge",
        "secondary": "S1-S3 Holm-adjusted as a family; no secondary can rescue a failed primary",
        "no_variants": "No other window, no r_ONFH signal, no same-sign filter, no size or news filter, no other stop or sizing. Each would be "
                       "a new versioned spec and a counted trial",
        "programme": "The project has 740 registrations; this would be the 741st. The registry count, the number of gold trading "
                     "registrations and the Bonferroni-equivalent threshold across them are reported beside the result as context",
        "single_run": "One execution, fixed seeds, code hashed at registration; never re-run",
    },
    "independent_validation": {
        "required_before_promotion": "Even after EDGE_CONFIRMED_HISTORICAL: a separately preregistered forward test",
        "forward": "GOLD-IMOM-FORWARD-v1 (to be drafted only on a historical pass): MGC sessions after its registration date, from the "
                   "Massive forward stream; MGC-only signal and execution (justified by S9), identical rules and costs, code hash unchanged; "
                   "250 eligible sessions, one final analysis, same primary test; a safety-only futility look at 125 sessions",
        "requires": ["a scheduled forward collector (not scheduled now)", "the Topstep MGC fee confirmed from the account",
                     "an independent recomputation of the historical result in separate code, as done for G3-QUIET v2"],
        "holdout": "2026-H2 stays sealed. It may serve as a one-shot confirmation only after a historical pass and the owner's explicit approval",
        "independence": "Different period, different vendor (Massive, not Databento), data that did not exist when the rule was frozen",
        "xauusd": "No transfer is implied. Spot XAUUSD has no COMEX settlement; any spot analogue is a separate hypothesis in the unbuilt XAUUSD lane",
    },
    "prior_use_disclosure": {
        "databento_2018_2024": [
            "Downloaded and admitted 2026-11-05/06: full-session structural checks (ordering, geometry, coverage, roll rule v2), "
            "GC feasibility counts and the 2025 vendor reconciliation",
            "G3-QUIET v2 ran on 2019-01-02..2024-10-31 (verdict PROXY_NOT_CONFIRMED). G3 trades 08:55-11:30 ET, so no G3 position spans 13:00-13:30",
            "F1 forecasts were computed on GC for those years; F1's features read the close before 13:30 ET (08:20-13:30 horizon), "
            "as inputs to a range forecast",
            "Arca's records and code contain no computation of the 13:00-13:30 return or its relation to r_ROD on these years. "
            "Claude and the owner know G3-QUIET's results by year and gold's public price history",
        ],
        "massive_2025_2026": [
            "2025 (spent development): the Phase 2 package computed 13:00-13:30 move magnitudes (median 2.50, mean 3.43 points) without direction",
            "G4 used the prior session's 13:29 ET close as its reference; G5 (exit 15:45) and G6 (exit 13:30) could hold through the window; all on 2025",
            "F1 direction (08:20-13:30) was NOT_DEMONSTRATED on 2026-H1",
        ],
        "consequence": "2019-2024 is not pristine data. It is unseen for this hypothesis: no statistic of this rule exists on it",
    },
    "preserved": "G3-QUIET v2 PROXY_NOT_CONFIRMED, its sealed evidence and the independent audit; G1-G6, Stage A, F1 and F1-scaled exits "
                 "dispositions; the full registry (1,585 rows). Nothing is edited, re-labelled or re-run",
    "implementation_after_approval": [
        "a new rule module and runner (planned names imom_rules.py and scripts/gold/imom_v1.py with --plan, --register and --run)",
        "tests on synthetic minutes only, including DST edges, roll sessions, missing minutes, r_ROD == 0, stop fills and the liquidity cap",
        "no 2019-2024 or 2025 strategy output before registration",
    ],
    "limitations": [
        "The expected gross edge is smaller than MGC costs at the paper's own estimate",
        "Costs are provisional (2026 fee applied to all years); spreads are assumed, not observed",
        "One-minute bars hide the order of trades within a minute; the exit sits at the settlement minute",
        "2019-2020 partly overlaps the paper's sample; 2021-2024 is post-publication but was opened for other research",
        "MGC liquidity in 2019-2022 was thin at times; GC fills in Part A are unrealistic for MGC size",
        "MGC only, not XAUUSD",
    ],
    "broker_execution_enabled": False,
}


def spec_sha256() -> str:
    return digest({"source": SOURCE, "spec": SPEC})
