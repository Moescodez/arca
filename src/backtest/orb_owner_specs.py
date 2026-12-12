"""Proposed variants of ORB_OWNER_METHOD_V1 for one bounded campaign. DRAFT, NOT REGISTERED, NOT RUN (2026-11-16).

Registration needs the owner's approval of docs/research/ARCA_STRATEGY_INTELLIGENCE_READINESS_2026-11-16.md section 9.
Each config is distinct and versioned. Thresholds are fixed before any data is seen and are not tuned afterwards.
"""
from __future__ import annotations

COMMON = {'family': 'ORB_OWNER', 'tf': 5, 'exit': 'STRUCTURAL', 'retest_bars': 6, 'stop_buffer_ticks': 1, 'min_target_ticks': 4,
          'min_rr': 1.0, 'pivot_sessions': 3, 'confirmation': 'price', 'filters': []}

VARIANTS = {
    'A': {**COMMON, 'id': 'MNQ_ORB_OWNER_A_PRICE_STRUCT_V1', 'question': 'Price-only breakout, retest and structural exit'},
    'B': {**COMMON, 'id': 'MNQ_ORB_OWNER_B_RVOL_V1', 'rvol_min': 1.5,
          'question': 'Does a breakout bar with at least 1.5 times its time-slot median volume (20 sessions) improve A?'},
    'C': {**COMMON, 'id': 'MNQ_ORB_OWNER_C_CLEAN_RETEST_V1', 'clean_retest_only': True,
          'question': 'Does a clean first-touch retest improve A?'},
    'D': {**COMMON, 'id': 'MNQ_ORB_OWNER_D_ORDER_FLOW_V1', 'confirmation': 'order_flow', 'status': 'BLOCKED_NO_AGGRESSOR_DATA',
          'question': 'Does genuine aggressor-side delta at the retest improve A? NOT YET TESTABLE.'},
}
# E: each context indicator alone, evaluated as a preregistered split of A's Mode A ledger (the features are recorded
# on every signal at the decision time), not as extra runs over the data. Holm-corrected together with B and C.
CONTEXT_SPLITS = ['vwap_side', 'vwap_slope', 'rsi_direction', 'ema_alignment', 'hourly_trend', 'daily_trend']
# F: no combination is proposed. One is admissible only if two or more single factors survive Holm in development.
