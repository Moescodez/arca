"""F1: gold forecasting experiment, frozen specification (owner-approved 2026-11-04, conditions in the approval).

Forecast only: no trade, threshold or economic claim. Magnitude is the primary endpoint and direction is
secondary. Fit once on development 2025, coefficients frozen and registered before any 2026 bar is downloaded,
then one evaluation on validation 2026-H1. The sealed holdout (from 2026-07-01) is never requested.
"""

from __future__ import annotations

from src.backtest.gold.registry_events import digest

NAME = "GOLD-F1-FORECAST-SPEC-v1"
TRIAL_MAGNITUDE = "TF-GOLD-F1-MAGNITUDE-v1"
TRIAL_DIRECTION = "TF-GOLD-F1-DIRECTION-v1"

# Official release dates (public US government schedules, all 08:30 ET), from the BLS archives read 2026-11-04.
# Release days are announced in advance, so membership is known at the 08:20 ET decision time.
EMPLOYMENT_SITUATION = ["2025-01-10", "2025-02-07", "2025-03-07", "2025-04-04", "2025-05-02", "2025-06-06", "2025-07-03",
                        "2025-08-01", "2025-09-05", "2025-11-20", "2025-12-16", "2026-01-09", "2026-02-11", "2026-03-06",
                        "2026-04-03", "2026-05-08", "2026-06-05"]
CPI = ["2025-01-15", "2025-02-12", "2025-03-12", "2025-04-10", "2025-05-13", "2025-06-11", "2025-07-15", "2025-08-12",
       "2025-09-11", "2025-10-24", "2025-12-18", "2026-01-13", "2026-02-13", "2026-03-11", "2026-04-10", "2026-05-12", "2026-06-10"]
ANNOUNCEMENT_DAYS = sorted(set(EMPLOYMENT_SITUATION) | set(CPI))

SPEC = {
    "name": NAME, "instrument": "MGC front contract (roll rule v2), research instrument; not XAUUSD",
    "decision_time": "08:20:00 America/New_York on each eligible session date",
    "information_cutoff": "Only minutes whose start is before 08:20:00 ET, from the session and earlier sessions. Enforced in code: every row records its latest input minute, which must be before the decision time",
    "decision_price": "P0 = close of the last minute starting before 08:20 ET",
    "horizon": "08:20 to 13:30 ET (minutes starting at or after 08:20 and before 13:30)",
    "targets": {"magnitude": "y_mag = ln((max high - min low over the horizon minutes) / P0)",
                "direction": "y_dir = 1 if the close of the last minute starting before 13:30 ET > P0, else 0 (ties count as 0 and are reported)"},
    "features_direction": {
        "f1_overnight_return": "ln(P0 / open of the first minute at or after 18:00 ET of the prior calendar day)",
        "f2_london_return": "ln(P0 / open of the first minute at or after 08:00 Europe/London)",
        "f3_prior_window_return": "On the most recent earlier session with horizon coverage: ln(close before 13:30 / close before 08:20)",
        "f4_atr_ratio": "ATR20 / P0 (ATR20 as replay_session_anchor_v1: mean true range of the prior 20 snapshot sessions)",
        "f5_overnight_range_atr": "(max high - min low from 18:00 ET prior day to before 08:20) / ATR20",
        "f6_prior_window_range_atr": "That earlier session's horizon range / ATR20"},
    "features_magnitude": {
        "h1": "y_mag of the most recent earlier session with horizon coverage",
        "h5": "ln(mean of horizon range / P0 over the 5 most recent earlier covered sessions)",
        "h20": "ln(mean over the 20 most recent earlier covered sessions)",
        "hon": "ln(overnight range / P0)",
        "ann": "1 if the session date is an official Employment Situation or CPI release day (08:30 ET), else 0"},
    "eligibility": ["Not a roll session; not a calendar early close or halt over the window",
                    "Overnight window (18:00 ET prior day to 08:20) and horizon each have >= 98% of minutes and no gap > 5 minutes",
                    "ATR20 available and at least 20 earlier covered sessions"],
    "models": {"direction": "sklearn LogisticRegression(C=1.0, l2, lbfgs, max_iter=1000) on f1-f6 standardised with development mean and sd",
               "magnitude": "OLS y_mag ~ 1 + h1 + h5 + h20 + hon + ann",
               "fit": "Once, on all eligible development 2025 sessions. Coefficients hashed and registered before the validation acquisition"},
    "baselines": {"direction": {"B1": "p = 0.5", "B2": "development up-rate", "B3": "LogisticRegression(C=1.0) on standardised f1 alone"},
                  "magnitude": {"M1": "development mean of y_mag", "M2": "h1 (previous covered session's log range)",
                                "M3": "ln(f4_atr_ratio) + c, c = development mean of (y_mag - ln f4)"}},
    "primary_endpoint": {
        "loss": "Squared error of y_mag (log range)",
        "test": "Diebold-Mariano, one-sided (model loss lower), Newey-West variance with 5 lags, normal reference, against M1, M2 and M3; Holm across the 3",
        "success": "MAGNITUDE_SKILL_DEMONSTRATED if all 3 Holm-adjusted p < 0.05 and out-of-sample R2 against M1 > 0; else MAGNITUDE_SKILL_NOT_DEMONSTRATED"},
    "secondary_endpoint": {
        "loss": "Brier score",
        "test": "Diebold-Mariano on Brier loss, one-sided, Newey-West 5 lags, against B1, B2 and B3; Holm across the 3",
        "success": "DIRECTION_SKILL_DEMONSTRATED if all 3 Holm-adjusted p < 0.05 and Brier skill against B2 > 0; else DIRECTION_SKILL_NOT_DEMONSTRATED"},
    "reported_not_gating": ["Magnitude: MAE of log range, MAE of range in USD per contract, Mincer-Zarnowitz intercept and slope, Spearman, split by ann",
                            "Direction: accuracy at p > 0.5, log loss, 5 quantile-bin reliability, calibration slope, split by ann",
                            "Development in-sample figures, for reference only"],
    "minimum_sample": "If fewer than 80 eligible validation sessions, both endpoints are INCONCLUSIVE_SAMPLE",
    "multiplicity": "2 registered trials. Primary and secondary are not pooled; Holm within each against its 3 baselines; registry trial count reported",
    "economic_value": "None claimed. A forecasting advantage is not a trading advantage; any trading use needs its own registered test",
    "data": {"development": "Admission v3 snapshot (sha e829efbd...)", "validation": "New registered acquisition of MGC outrights for session dates 2026-01-02 to 2026-06-30 only, admitted with the v3 full-session rules",
             "holdout": "Not requested or read", "licence": "Massive futures, personal non-business research on this Mac (Market Data Terms rev. 2026-11-03 section 1, 4.3); no AI training (5(g))"},
    "announcement_source": "BLS news release archives (empsit, cpi), read 2026-11-04; October 2025 reports not published (appropriations lapse)",
    "announcement_days": ANNOUNCEMENT_DAYS,
}


def spec_sha256() -> str:
    return digest(SPEC)
