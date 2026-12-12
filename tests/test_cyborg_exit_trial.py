"""The forward trial's frozen rule on made-up trades: who is in the sample, when it may run, the test and the coverage."""
from datetime import date, timedelta

import numpy as np
import pytest

from src.cyborg import exit_trial as X, rules

CFG = rules.load()
MANUAL, PASSIVE = X.LABELS[:2]
MONDAY = date(2026, 12, 7)


def entry_day(i, weeks=25):
    return MONDAY + timedelta(days=7 * (i % weeks) + i // weeks)


def occ(i, weeks=25):
    return f"NVDA{entry_day(i, weeks) + timedelta(days=39):%y%m%d}C{100000 + i:08d}"       # 39 days to expiry at the entry


def fake(n, d, *, mode="LIVE", settled=True, status="CLOSED", kind="EXITED", weeks=25, first_seq=3, close_shift=0.0, recorded=None):
    """n trades, one a session, spread over `weeks` entry weeks; trade i has paired difference d[i] at zero slippage."""
    out = {}
    for i in range(n):
        day = entry_day(i, weeks)
        stamp = f"{(recorded or day).isoformat()}T15:00:00+00:00"
        px, out_day = 100.0 + 4 * float(d[i]), (day + timedelta(days=3)).isoformat()
        out[f"L-{i:04d}"] = {
            "trade_id": f"L-{i:04d}", "mode": mode, "status": status, "closed_session": out_day,
            "r_multiple": 0.1, "violations": [], "config_sha256": "c" * 64, "early_corrections": [], "late_corrections": [],
            "plan": {"underlying": "NVDA", "contract": {"occ_symbol": occ(i, weeks)}},
            "entry": {"seq": first_seq + 3 * i, "recorded_at": stamp, "fill_time": stamp, "entry_session": day.isoformat(), "quantity": 2, "flags": []},
            "exits": [{"exit_session": out_day, "quantity": 2}] if status == "CLOSED" else [],
            "baseline_exit": {"status": kind, "kind": "TRAIL_STOP", "exit_price": 100.0, "exit_session": (day + timedelta(days=4)).isoformat(),
                              "atr20": 4.0, "entry_price": 100.0, "entry_session": day.isoformat(), "exit_by": (day + timedelta(days=30)).isoformat(),
                              "manual": [{"quantity": 1, "session": out_day, "reason": "reversal_sign",
                                          "underlying_typed": px, "stored_close": px + close_shift},
                                         {"quantity": 1, "session": out_day, "reason": "reversal_sign",
                                          "underlying_typed": px, "stored_close": px + close_shift}]} if settled else None}
    return out


def unsettle(trades, ids, **over):
    """The same trades with some of them never settled (or otherwise changed)."""
    return {k: ({**v, "baseline_exit": None, **over} if k in ids else v) for k, v in trades.items()}


def test_the_rule_labels_each_case_and_is_deterministic():
    noise = np.random.default_rng(1).standard_normal(50)
    better = X.report(fake(50, noise * 0.5 + 0.6), 0.0)
    assert better["label"] == MANUAL == better["statistical_label"] and better["primary"]["n"] == 50 and better["primary"]["clusters"] == 25
    assert better["primary"]["p_two_sided_cluster_sign_flip"] < 0.01 and "underlying" in better["unit"]
    worse = X.report(fake(50, noise * 0.5 - 0.6), 0.0)
    assert worse["label"] == PASSIVE and worse["primary"]["mean_d_atr"] < 0
    flat = X.report(fake(50, noise - noise.mean()), 0.0)
    assert flat["label"] == "UNRESOLVED" and flat["primary"]["p_two_sided_cluster_sign_flip"] > 0.5
    assert X.report(fake(50, noise * 0.5 + 0.6), 0.0)["primary"] == better["primary"]
    lo, hi = better["primary"]["cluster_bootstrap_ci_90"]
    assert lo < better["primary"]["mean_d_atr"] < hi and lo > 0
    assert better["report_only"]["by_exit_reason"] == {"reversal_sign": {"n": 50, "mean_d_atr": better["primary"]["mean_d_atr"]}}
    assert better["report_only"]["by_rule_set_hash"]["c" * 64]["n"] == 50 and better["report_only"]["manual_mean_hold_days"] == 3.0
    assert better["report_only"]["baseline_mean_hold_days"] == 4.0 and better["report_only"]["entry_journaled_minutes_after_fill"]["max"] == 0.0


def test_too_few_trades_or_too_few_entry_weeks_is_insufficient():
    noise = np.random.default_rng(3).standard_normal(50) * 0.5 + 0.6
    assert X.report(fake(29, noise), 0.0)["label"] == "INSUFFICIENT_SAMPLE"
    crowded = X.report(fake(50, noise, weeks=14), 0.0)                  # 50 trades, but entered in only 14 weeks
    assert crowded["label"] == "INSUFFICIENT_SAMPLE" and (crowded["primary"]["n"], crowded["primary"]["clusters"]) == (50, 14)
    assert X.report(fake(50, noise, weeks=15), 0.0)["label"] == MANUAL


def test_trades_that_move_together_within_a_week_count_as_one_observation():
    weekly = np.random.default_rng(5).standard_normal(15) * 0.5 + 0.12
    d = [weekly[i % 15] for i in range(45)]                             # three trades a week with the same outcome
    weeks = [i % 15 for i in range(45)]
    by_week = X.evaluate(d, weeks)
    as_if_independent = X.evaluate(d, list(range(45)))
    assert by_week["p_two_sided_cluster_sign_flip"] > as_if_independent["p_two_sided_cluster_sign_flip"]
    assert by_week["p_two_sided_cluster_sign_flip"] == pytest.approx(X.evaluate(list(weekly), list(range(15)), min_n=15)["p_two_sided_cluster_sign_flip"], abs=0.02)
    lo1, hi1 = by_week["cluster_bootstrap_ci_90"]
    lo2, hi2 = as_if_independent["cluster_bootstrap_ci_90"]
    assert hi1 - lo1 > hi2 - lo2


def test_membership_and_order_come_from_the_journal_lines_never_from_a_typed_time():
    d = np.zeros(60)
    many = fake(60, d)
    pop = X.population(many)
    assert len(pop) == 50 and [t["entry"]["seq"] for t in pop] == sorted(t["entry"]["seq"] for t in pop)
    many["L-0059"]["entry"]["fill_time"] = "2020-01-01T15:00:00+00:00"           # a typed time cannot pull a late trade in
    many["L-0000"]["entry"]["fill_time"] = "2030-01-01T15:00:00+00:00"           # or push an early one out
    assert [t["trade_id"] for t in X.population(many)] == [f"L-{i:04d}" for i in range(50)]
    assert [t["trade_id"] for t in X.population(many, after_seq=3)][0] == "L-0001"   # lines up to the registration never count
    assert X.population(fake(10, d, mode="PAPER")) == []
    late = fake(5, d, recorded=X.ENTRY_CUTOFF + timedelta(days=1))
    assert X.population(late) == [] and len(X.population(fake(5, d, recorded=X.ENTRY_CUTOFF))) == 5


def test_the_run_opens_at_fifty_settled_or_after_the_deadline_and_closes_for_good():
    d = np.random.default_rng(2).standard_normal(60) * 0.5
    assert X.ready(fake(60, d), date(2027, 3, 1))[0] is True
    assert X.ready(fake(49, d), date(2027, 3, 1))[0] is False                    # 30 to 49 before the deadline: the owner cannot pick n
    assert X.ready(fake(50, d, settled=False), date(2027, 3, 1))[0] is False
    ok, why = X.ready(fake(35, d), X.DEADLINE + timedelta(days=3))
    assert ok and "35 population trades" in why
    stuck = {**fake(35, d), **{k: {**v, "status": "OPEN", "baseline_exit": None} for k, v in fake(36, d).items() if k == "L-0035"}}
    ok, why = X.ready(stuck, X.DEADLINE + timedelta(days=3))                     # one trade never exited: it no longer blocks
    assert ok and "1 still open or unsettled" in why
    r = X.report(stuck, 0.0)
    assert r["dropped"] == {"EXIT_NOT_RECORDED": 1} and r["coverage"] == {**r["coverage"], "usable": 35, "unseen": 1, "share": round(35 / 36, 4)}
    assert "COVERAGE_GAPS" in r["flags"] and r["label"] == r["statistical_label"]
    ok, why = X.ready(fake(60, d), X.ABANDON_AFTER + timedelta(days=1))
    assert ok is False and why.startswith("ABANDONED")


def test_exclusions_are_counted_and_the_typed_price_cross_check_can_flag_the_label():
    d = np.random.default_rng(4).standard_normal(50) * 0.2 + 0.3
    rows, dropped = X.pairs(fake(40, d, kind="SPLIT_DURING_TRADE"), 5.0)
    assert rows == [] and dropped == {"SPLIT_DURING_TRADE": 40}
    agree = X.report(fake(50, d), 0.0)
    assert agree["label"] == MANUAL and agree["owner_exits_at_stored_close"]["label"] == MANUAL and "TYPED_PRICE_SENSITIVE" not in agree["flags"]
    generous = X.report(fake(50, d, close_shift=-1.2), 0.0)             # every typed exit sits 0.3 ATR above that session's close
    assert generous["label"] == MANUAL and generous["owner_exits_at_stored_close"]["label"] != MANUAL
    assert "TYPED_PRICE_SENSITIVE" in generous["flags"]


def test_every_population_trade_the_comparison_cannot_use_counts_against_coverage():
    d = np.random.default_rng(11).standard_normal(50) * 0.5 + 0.6
    for kind in ("NO_DATA", "SPLIT_DURING_TRADE"):                      # a missing bar or a split is unseen like any other gap
        some = {k: ({**v, "baseline_exit": {**v["baseline_exit"], "status": kind}} if k in ("L-0004", "L-0017") else v) for k, v in fake(50, d).items()}
        r = X.report(some, 0.0)
        assert r["dropped"] == {kind: 2} and r["coverage"] == {**r["coverage"], "usable": 48, "unseen": 2, "share": 0.96}
        assert (r["coverage"]["unseen_in_owner_control"], r["coverage"]["unseen_not_in_owner_control"]) == (0, 2)
        assert r["label"] == MANUAL and r["flags"] == ["COVERAGE_GAPS"] and r["coverage"]["label_survives_unseen_trades"] is True
    six = {k: ({**v, "baseline_exit": {**v["baseline_exit"], "status": "NO_DATA"}} if int(k[2:]) < 6 else v) for k, v in fake(50, d).items()}
    r = X.report(six, 0.0)
    assert r["label"] == "INTEGRITY_LIMITED" and r["statistical_label"] == MANUAL and r["coverage"]["share"] == 0.88


def test_a_directional_label_must_hold_up_against_the_unseen_trades():
    # 50 trades with no difference at all; the five worst are never settled, so the 45 left look like an edge
    d = np.random.default_rng(0).standard_normal(50) * 0.5
    hidden = [f"L-{i:04d}" for i in np.argsort(d)[:5]]
    r = X.report(unsettle(fake(50, d), hidden), 0.0)
    assert r["statistical_label"] == MANUAL and r["primary"]["p_two_sided_cluster_sign_flip"] < 0.05 and r["coverage"]["share"] == 0.9
    assert r["label"] == "UNRESOLVED" and r["coverage"]["label_survives_unseen_trades"] is False
    assert r["flags"] == ["COVERAGE_GAPS", "DIRECTION_NOT_ROBUST_TO_UNSEEN"] and r["coverage"]["unseen_in_owner_control"] == 5
    mirror = X.report(unsettle(fake(50, -d), hidden), 0.0)               # the baseline flattered the same way: the fill takes it back
    assert mirror["statistical_label"] == PASSIVE and mirror["label"] == "UNRESOLVED"
    assert mirror["flags"] == ["COVERAGE_GAPS", "DIRECTION_NOT_ROBUST_TO_UNSEEN"]


def test_the_owners_exits_are_never_called_better_with_a_gap_the_owner_could_have_made():
    strong = np.random.default_rng(1).standard_normal(50) * 0.5 + 0.6    # a large real difference in the owner's favour
    whole = X.report(fake(50, strong), 0.0)
    assert whole["label"] == MANUAL and whole["coverage"]["label_survives_unseen_trades"] is None and whole["flags"] == []
    for gap in (["L-0003"], ["L-0003", "L-0009", "L-0020", "L-0031"]):   # one trade never settled is enough
        r = X.report(unsettle(fake(50, strong), gap), 0.0)
        assert r["statistical_label"] == MANUAL and r["label"] == "UNRESOLVED" and r["coverage"]["label_survives_unseen_trades"] is False
        assert r["flags"] == ["COVERAGE_GAPS", "DIRECTION_NOT_ROBUST_TO_UNSEEN"] and r["coverage"]["unseen_in_owner_control"] == len(gap)
        assert r["primary"]["p_two_sided_cluster_sign_flip"] < 0.01      # the statistics are shown; the label is withheld
    # the same four trades lost to a split, which is not the owner's doing: filled in as the worst trade seen, the label stands
    split = {k: ({**v, "baseline_exit": {**v["baseline_exit"], "status": "SPLIT_DURING_TRADE"}} if k in ("L-0003", "L-0009", "L-0020", "L-0031") else v)
             for k, v in fake(50, strong).items()}
    r = X.report(split, 0.0)
    assert r["label"] == MANUAL and r["coverage"]["label_survives_unseen_trades"] is True and r["coverage"]["unseen_in_owner_control"] == 0
    # one of each: the owner-controlled gap decides
    mixed = unsettle(split, ["L-0040"])
    assert X.report(mixed, 0.0)["label"] == "UNRESOLVED" and X.report(mixed, 0.0)["coverage"]["unseen_in_owner_control"] == 1
    # the baseline's label is not the owner's to gain: it stands if it survives every unseen trade filled in as the best trade seen
    kept = X.report(unsettle(fake(50, -strong), ["L-0003", "L-0009", "L-0020", "L-0031"]), 0.0)
    assert kept["label"] == PASSIVE and kept["coverage"]["label_survives_unseen_trades"] is True and kept["flags"] == ["COVERAGE_GAPS"]


def test_a_settled_trade_is_read_from_its_frozen_line_whatever_a_later_correction_did():
    d = np.random.default_rng(12).standard_normal(50) * 0.5 + 0.6
    trades = fake(50, d)
    before = X.report(trades, 0.0)
    trades["L-0005"] = {**trades["L-0005"], "status": "OPEN", "exits": [], "late_corrections": [{"seq": 999, "fields": ["quantity"]}]}
    del trades["L-0005"]["r_multiple"]                                   # a reopened trade has no closed result of its own
    after = X.report(trades, 0.0)
    assert after["primary"] == before["primary"] and after["dropped"] == {} and after["coverage"]["unseen"] == 0
    assert after["report_only"]["corrections_after_settlement_ignored"] == 1 and after["report_only"]["population_trades_with_a_correction"] == 1
    assert X.ready(trades, date(2027, 3, 1))[0] is True


def test_the_first_typed_cross_check_flags_a_label_that_rests_on_corrections():
    d = np.random.default_rng(13).standard_normal(50) * 0.5 + 0.6
    trades = fake(50, d)
    for k in list(trades)[:20]:
        trades[k]["early_corrections"] = [{"seq": 1, "fields": ["underlying_at_exit"]}]
    same = {k: v["baseline_exit"] for k, v in trades.items()}
    r = X.report(trades, 0.0, first_typed=same)
    assert r["on_first_typed_values"]["label"] == MANUAL and "CORRECTION_SENSITIVE" not in r["flags"]
    assert r["report_only"]["corrections_before_settlement"] == 20 and X.report(trades, 0.0)["on_first_typed_values"] == "NOT_CHECKED"
    lower = {k: ({**b, "manual": [{**m, "underlying_typed": m["underlying_typed"] - 8.0} for m in b["manual"]]} if k in list(trades)[:20] else b)
             for k, b in same.items()}                                   # as first typed, those twenty exits sat 2 ATR lower
    lower["L-0049"] = None                                               # and one trade cannot be computed without its correction
    r = X.report(trades, 0.0, first_typed=lower)
    assert r["label"] == MANUAL and r["on_first_typed_values"]["label"] != MANUAL and "CORRECTION_SENSITIVE" in r["flags"]
    assert r["on_first_typed_values"]["dropped"] == {"NOT_COMPUTABLE_AS_FIRST_TYPED": 1} and r["dropped"] == {}


def test_the_values_the_trial_depends_on_are_frozen_and_the_calendar_may_only_gain_a_closure():
    frozen = X.frozen_config(CFG)
    assert set(frozen) == set(X.FROZEN_CONFIG) and frozen["universe.extra_banned"] == CFG["universe"]["extra_banned"]
    assert X.config_drift(CFG, frozen) == ([], {})
    other = {**CFG, "data": {**CFG["data"], "massive_interval_seconds": 20}, "universe": {**CFG["universe"], "store_min_close": 6.0}}
    assert X.config_drift(other, frozen) == ([], {})                     # plumbing values are not the trial's
    cal = CFG["calendar"]
    for changed, moved in (
            ({"baseline": {**CFG["baseline"], "atr_multiple": 2.0}}, ["baseline"]),
            ({"universe": {**CFG["universe"], "extra_banned": CFG["universe"]["extra_banned"] + ["IBIT"]}}, ["universe.extra_banned"]),
            ({"universe": {**CFG["universe"], "extra_banned": CFG["universe"]["extra_banned"][1:]}}, ["universe.extra_banned"]),
            ({"calendar": {**cal, "nyse_full_holidays": cal["nyse_full_holidays"][1:]}}, ["calendar"]),     # a holiday removed
            ({"calendar": {**cal, "covered_to": "2028-06-30"}}, ["calendar"]),
            ({"calendar": {k: v for k, v in cal.items() if k != "early_close_13_00_et"}}, ["calendar"])):
        assert X.config_drift({**CFG, **changed}, frozen) == (moved, {})
    closed = {**CFG, "calendar": {**cal, "nyse_full_holidays": cal["nyse_full_holidays"] + ["2027-04-09"], "source": cal["source"] + " + a closure"}}
    assert X.config_drift(closed, frozen) == ([], {"nyse_full_holidays": ["2027-04-09"]})


def test_cost_fragility_is_stressed_against_the_direction_of_the_result():
    rng = np.random.default_rng(6)
    # the baseline ahead by 0.05 ATR before costs; its own slippage (0.0125 ATR at 5 bps) takes a quarter, and half at double
    thin = X.report(fake(50, np.full(50, -0.05) + rng.standard_normal(50) * 0.01), 5.0)
    assert thin["label"] == PASSIVE and thin["cost_fragile"] is True and "COST_FRAGILE" in thin["flags"]
    assert thin["at_zero_slippage_report_only"]["mean_d_atr"] < thin["primary"]["mean_d_atr"] < thin["at_double_baseline_slippage"]["mean_d_atr"]
    # the owner ahead by 0.02 ATR before costs: the modelled baseline slippage adds 0.0125, charging the owner's leg takes it back
    lean = X.report(fake(50, np.full(50, 0.02) + rng.standard_normal(50) * 0.01), 5.0)
    assert lean["label"] == MANUAL and lean["cost_fragile"] is True
    assert lean["with_the_owner_leg_charged_slippage"]["mean_d_atr"] < lean["primary"]["mean_d_atr"]
    assert X.report(fake(50, 1.0 + rng.standard_normal(50) * 0.2), 5.0)["cost_fragile"] is False
    assert X.report(fake(50, -1.0 + rng.standard_normal(50) * 0.2), 5.0)["cost_fragile"] is False


# ------------------------------------------------------------------------------------------------ the broker match

def fill(action, symbol, day, qty=2):
    bare = symbol.replace(" ", "")
    return {"instrument_type": "option", "action": action, "option_symbol": symbol, "expiry": "", "put_call": bare[-9] if len(bare) > 15 else "C",
            "quantity": str(qty), "fill_date": day}


def call(root, bought, dte=39, strike=150):
    """An OCC call on `root` that had `dte` days to expiry on the day it was bought."""
    return f"{root}{date.fromisoformat(bought) + timedelta(days=dte):%y%m%d}C{strike * 1000:08d}"


def export(trades, skip=(), extra=()):
    rows = []
    for t in trades.values():
        if t["trade_id"] in skip or t["mode"] != "LIVE":
            continue
        o = t["plan"]["contract"]["occ_symbol"]
        rows += [fill("BTO", o, t["entry"]["entry_session"]), fill("STC", o, t["closed_session"])]
    return rows + list(extra)


def cover_of(trades, rows, **kw):
    trips, unparsed = X.round_trips(rows)
    return X.coverage(trades, trips, CFG, MONDAY, unparsed=unparsed, **kw)


def test_round_trips_run_flat_to_flat_and_ignore_puts_and_spaces():
    rows = [fill("BTO", "NVDA  270115C00150000", "2026-12-07", 1), fill("BTO", "NVDA  270115C00150000", "2026-12-08", 1),
            fill("STC", "NVDA  270115C00150000", "2026-12-09", 1), fill("STC", "NVDA  270115C00150000", "2026-12-10", 1),
            fill("BTO", "NVDA  270115C00150000", "2026-12-15", 3), fill("STC", "NVDA  270115C00150000", "2026-12-17", 1),
            fill("EXPIRE", "NVDA  270115C00150000", "2027-01-19", 2),                # the broker books the expiry days later
            fill("BTO", "AMD   270115C00120000", "2026-12-07", 3), fill("EXERCISE", "AMD   270115C00120000", "2026-12-21", 1),
            fill("EXERCISE", "AMD   270115C00120000", "2027-01-16", 2),              # exercised at expiry, booked the Saturday
            fill("BTO", "NVDA  270115P00140000", "2026-12-07", 1),
            {"instrument_type": "stock", "action": "BUY_STOCK", "option_symbol": "", "put_call": "", "quantity": "10", "fill_date": "2026-12-07"}]
    trips, unparsed = X.round_trips(rows)
    assert unparsed == [] and trips == [
        {"occ": "AMD270115C00120000", "underlying": "AMD", "expiry": "2027-01-15", "first_buy": "2026-12-07", "contracts": 3, "closed": "2027-01-15",
         "exits": {"2026-12-21": 1, "2027-01-15": 2}},                              # an early exercise on its day, one at expiry on the expiry date
        {"occ": "NVDA270115C00150000", "underlying": "NVDA", "expiry": "2027-01-15", "first_buy": "2026-12-07", "contracts": 2, "closed": "2026-12-10",
         "exits": {"2026-12-09": 1, "2026-12-10": 1}},
        {"occ": "NVDA270115C00150000", "underlying": "NVDA", "expiry": "2027-01-15", "first_buy": "2026-12-15", "contracts": 3, "closed": "2027-01-15",
         "exits": {"2026-12-17": 1, "2027-01-15": 2}}]                              # an expiry counts on the contract's expiry date


def test_a_contract_symbol_that_cannot_be_read_is_listed_and_never_stops_the_evaluation():
    trades = fake(50, np.random.default_rng(7).standard_normal(50) * 0.5 + 0.6)
    amd, msft, ibm = call("AMD", "2026-12-09", strike=200), call("MSFT", "2026-12-09", strike=500), "IBM271345C00150000"
    odd = [fill("BTO", "NVDA1 270115C00150000", "2026-12-09"), fill("STC", "NVDA1 270115C00150000", "2026-12-11"),   # an adjusted root
           fill("BTO", "GARBAGE", "2026-12-09"), fill("BTO", ibm, "2026-12-09"),                                      # no such expiry date
           fill("BTO", amd, "12/09/2026"), {**fill("BTO", msft, "2026-12-09"), "quantity": "two"}]                    # a date and a count that cannot be read
    trips, unparsed = X.round_trips(export(trades, extra=odd))
    assert unparsed == sorted(["GARBAGE", "NVDA1270115C00150000", ibm, amd, msft]) and len(trips) == 50
    cover = X.coverage(trades, trips, CFG, MONDAY, unparsed=unparsed)
    assert cover["unparsed_symbols_report_only"] == unparsed and cover["unjournaled"] == [] and cover["exclude"] == {}
    assert X.report(trades, 0.0, cover=cover)["label"] == MANUAL


def test_a_complete_journal_matches_the_broker_one_to_one():
    trades = fake(50, np.random.default_rng(7).standard_normal(50) * 0.5 + 0.6)
    cover = cover_of(trades, export(trades))
    assert (cover["broker_round_trips_in_band"], cover["matched"], cover["unjournaled"], cover["exclude"]) == (50, 50, [], {})
    r = X.report(trades, 0.0, cover=cover)
    assert r["label"] == MANUAL and r["coverage"]["share"] == 1.0 and r["flags"] == [] and r["coverage"]["broker_match"]["matched"] == 50


def test_trades_the_journal_does_not_show_count_against_coverage_and_can_void_the_label():
    trades = fake(50, np.random.default_rng(8).standard_normal(50) * 0.5 + 0.6)
    amd = call("AMD", "2026-12-09", strike=200)
    paper = {"P-0001": {**fake(1, [0.0], mode="PAPER")["L-0000"], "trade_id": "P-0001",
                        "plan": {"underlying": "AMD", "contract": {"occ_symbol": amd}}}}
    extra = [fill("BTO", amd, "2026-12-09"),                                        # taken live, journaled as PAPER
             fill("BTO", call("MSFT", "2026-12-10", strike=500), "2026-12-10"),     # never journaled
             fill("BTO", call("MSFT", "2026-12-10", dte=8, strike=500), "2026-12-10"),   # 8 days to expiry: outside the band, counted only
             fill("BTO", call("SPY", "2026-12-10", strike=600), "2026-12-10"),      # an index tracker is not a CYBORG trade
             fill("BTO", call("SOXL", "2026-12-10", strike=30), "2026-12-10"),      # nor a fund on the frozen ban list
             fill("BTO", call("AAPL", "2026-11-20", strike=250), "2026-11-20")]     # before the registration
    cover = cover_of({**trades, **paper}, export(trades, extra=extra))
    assert [(u["occ"][:4], u["in_journal_as_paper"]) for u in cover["unjournaled"]] == [("AMD2", True), ("MSFT", False)]
    assert cover["unjournaled_calls_outside_band_report_only"] == 1 and cover["broker_round_trips_in_band"] == 52 and cover["exclude"] == {}
    skipped = cover["round_trips_on_banned_or_guarded_symbols_report_only"]         # listed with the reason, never counted
    assert [(x["occ"][:4], x["why"].split(" (")[0]) for x in skipped["in_band"]] == [("SOXL", "ETF or tracker on the CYBORG ban list"),
                                                                                    ("SPY2", "index instrument or tracker")]
    assert skipped["outside_band_by_symbol"] == {}
    r = X.report({**trades, **paper}, 0.0, cover=cover)
    assert r["statistical_label"] == MANUAL and r["coverage"] == {**r["coverage"], "unseen": 2, "unseen_in_owner_control": 2, "share": round(50 / 52, 4)}
    assert r["label"] == "UNRESOLVED" and r["flags"] == ["COVERAGE_GAPS", "DIRECTION_NOT_ROBUST_TO_UNSEEN"]     # two trades the journal never saw
    hidden = [fill("BTO", call("MSFT", "2026-12-10", strike=500 + i), "2026-12-10") for i in range(6)]
    voided = X.report(trades, 0.0, cover=cover_of(trades, export(trades, extra=hidden)))
    assert voided["label"] == "INTEGRITY_LIMITED" and voided["statistical_label"] == MANUAL and voided["coverage"]["share"] == round(50 / 56, 4)


def test_a_journal_trade_the_broker_does_not_show_or_shows_on_another_day_is_left_out():
    trades = fake(50, np.random.default_rng(9).standard_normal(50) * 0.5 + 0.6)
    rows = export(trades, skip={"L-0003"})
    moved = trades["L-0007"]["plan"]["contract"]["occ_symbol"]
    for r in rows:
        if r["option_symbol"] == moved and r["action"] == "BTO":
            r["fill_date"] = "2027-01-26"                                            # the journal says 2027-01-25
    cover = cover_of(trades, rows)
    assert cover["journal_trades_not_at_broker"] == ["L-0003"] and [w["trade_id"] for w in cover["entry_day_differs"]] == ["L-0007"]
    assert cover["exclude"] == {"L-0003": "NOT_AT_BROKER", "L-0007": "ENTRY_DAY_DIFFERS_FROM_BROKER"} and cover["unjournaled"] == []
    r = X.report(trades, 0.0, cover=cover)
    assert r["dropped"] == {"NOT_AT_BROKER": 1, "ENTRY_DAY_DIFFERS_FROM_BROKER": 1} and r["primary"]["n"] == 48 and r["coverage"]["share"] == 0.96


def test_the_broker_match_reads_the_frozen_entry_day_so_a_later_correction_cannot_move_it():
    trades = fake(50, np.random.default_rng(9).standard_normal(50) * 0.5 + 0.6)
    rows = export(trades)                                                            # the broker's true days
    t = trades["L-0010"]
    t["baseline_exit"] = {**t["baseline_exit"], "status": "NO_DATA", "entry_session": "2026-10-30"}     # settled while the entry was mis-dated
    t["late_corrections"] = [{"seq": 999, "fields": ["fill_time"]}]                  # then corrected back, after the line
    cover = cover_of(trades, rows)
    assert cover["exclude"] == {"L-0010": "ENTRY_DAY_DIFFERS_FROM_BROKER"} and cover["entry_day_differs"][0]["journal"] == "2026-10-30"
    r = X.report(trades, 0.0, cover=cover)
    assert r["dropped"] == {"ENTRY_DAY_DIFFERS_FROM_BROKER": 1} and r["coverage"]["unseen"] == 1 and r["primary"]["n"] == 49
    assert r["statistical_label"] == MANUAL and r["label"] == "UNRESOLVED"           # one unseen trade, never a free drop
    assert r["report_only"]["corrections_after_settlement_ignored"] == 1


def test_a_matched_trade_must_show_the_brokers_exits_session_by_session():
    trades = fake(50, np.random.default_rng(10).standard_normal(50) * 0.5 + 0.6)
    rows = export(trades)
    late, split, short = (trades[k]["plan"]["contract"]["occ_symbol"] for k in ("L-0002", "L-0006", "L-0012"))
    for r in rows:
        if r["action"] == "STC" and r["option_symbol"] == late:
            r["fill_date"] = (date.fromisoformat(r["fill_date"]) + timedelta(days=1)).isoformat()   # sold a day later than journaled
        if r["action"] == "STC" and r["option_symbol"] == short:
            r["quantity"] = "1"                                                      # one of the two contracts is still held
    day = trades["L-0006"]["closed_session"]
    rows = [r for r in rows if not (r["action"] == "STC" and r["option_symbol"] == split)]
    rows += [fill("STC", split, day, 1), fill("STC", split, day, 1)]                 # two fills on the journaled day: the same exit
    cover = cover_of(trades, rows)
    assert cover["exclude"] == {"L-0002": "EXITS_DIFFER_FROM_BROKER", "L-0012": "EXITS_DIFFER_FROM_BROKER"}
    assert [w["trade_id"] for w in cover["exits_differ"]] == ["L-0002", "L-0012"] and cover["matched"] == 50
    r = X.report(trades, 0.0, cover=cover)
    assert r["dropped"] == {"EXITS_DIFFER_FROM_BROKER": 2} and r["coverage"]["unseen"] == 2
    assert r["flags"] == ["COVERAGE_GAPS", "DIRECTION_NOT_ROBUST_TO_UNSEEN"]


def test_a_trade_outside_the_population_cannot_hide_an_earlier_unjournaled_round_trip():
    trades = fake(51, np.random.default_rng(14).standard_normal(51) * 0.5 + 0.6)     # L-0050 is the 51st: not in the population
    assert "L-0050" not in {t["trade_id"] for t in X.population(trades)}
    same = trades["L-0050"]["plan"]["contract"]["occ_symbol"]
    earlier = (date.fromisoformat(trades["L-0050"]["entry"]["entry_session"]) - timedelta(days=1)).isoformat()
    rows = export(trades, extra=[fill("BTO", same, earlier), fill("STC", same, earlier)])   # the same contract, traded the day before, unjournaled
    cover = cover_of(trades, rows)
    assert [u["occ"] for u in cover["unjournaled"]] == [same] and cover["exclude"] == {} and cover["matched"] == 51
    assert X.report(trades, 0.0, cover=cover)["coverage"]["unseen"] == 1


# ------------------------------------------------------------------------------------------------ the journaling rules

def retimed(t, *, recorded=None, entry=None, out=None, qty=None, symbol=None):
    """One made-up trade with its journal clock, its days, its size or its contract changed, in the journal and in its frozen line."""
    t = {**t, "entry": dict(t["entry"]), "plan": {**t["plan"], "contract": dict(t["plan"]["contract"])}, "baseline_exit": dict(t["baseline_exit"])}
    if recorded:
        t["entry"]["recorded_at"] = f"{recorded}T15:00:00+00:00"
    if entry:
        t["entry"]["entry_session"] = t["baseline_exit"]["entry_session"] = entry
    if symbol:
        t["plan"]["contract"]["occ_symbol"] = symbol
    out, qty = out or t["closed_session"], qty or t["entry"]["quantity"]
    t["entry"]["quantity"], t["closed_session"] = qty, out
    t["exits"] = [{"exit_session": out, "quantity": qty}]
    t["baseline_exit"]["manual"] = [{**t["baseline_exit"]["manual"][0], "quantity": qty, "session": out}]
    return t


def test_the_journals_own_clock_decides_whether_an_entry_was_journaled_in_time():
    at = lambda stamp: {"entry": {"recorded_at": stamp}}
    assert not X.journaled_late(at("2026-12-07T15:00:00+00:00"), "2026-12-07", CFG)       # the same day
    assert not X.journaled_late(at("2026-12-09T04:30:00+00:00"), "2026-12-07", CFG)       # 23:30 Eastern on the next session
    assert X.journaled_late(at("2026-12-09T15:00:00+00:00"), "2026-12-07", CFG)           # two sessions later
    assert not X.journaled_late(at("2026-12-28T20:00:00+00:00"), "2026-12-24", CFG)       # Thursday before Christmas, journaled on Monday
    assert X.journaled_late(at("2026-12-29T15:00:00+00:00"), "2026-12-24", CFG)
    assert X.journaled_late(at("2026-12-07T15:00:00+00:00"), "not a day", CFG) and X.journaled_late(at("2026-12-07T15:00:00+00:00"), "2031-01-06", CFG)


def test_an_entry_journaled_late_or_outside_the_band_is_unseen_and_a_broker_mismatch_is_named_first():
    trades = fake(50, np.random.default_rng(15).standard_normal(50) * 0.5 + 0.6)
    day = lambda k: trades[k]["entry"]["entry_session"]
    trades["L-0003"] = retimed(trades["L-0003"], recorded="2026-12-30")              # entered Monday 12-28, journaled on the Wednesday
    trades["L-0004"] = retimed(trades["L-0004"], recorded="2027-01-05")              # entered Monday 01-04, journaled on the Tuesday: in time
    trades["L-0005"] = retimed(trades["L-0005"], symbol=call("NVDA", day("L-0005"), dte=46, strike=305),
                               recorded=(date.fromisoformat(day("L-0005")) + timedelta(days=3)).isoformat())   # 46 days out, journaled three sessions late
    trades["L-0006"] = retimed(trades["L-0006"], symbol=call("NVDA", day("L-0006"), dte=20, strike=306))
    trades["L-0007"] = retimed(trades["L-0007"], recorded="2027-02-02")              # late, and the broker does not show it at all
    cover = cover_of(trades, export(trades, skip={"L-0007"}))
    assert cover["journaled_late"] == ["L-0003", "L-0007"] and cover["dte_outside_band_at_entry"] == ["L-0005", "L-0006"]
    assert cover["exclude"] == {"L-0003": "JOURNALED_LATE", "L-0005": "DTE_OUTSIDE_BAND_AT_ENTRY", "L-0006": "DTE_OUTSIDE_BAND_AT_ENTRY",
                                "L-0007": "NOT_AT_BROKER"}
    assert cover["matched"] == 49 and cover["broker_round_trips_in_band"] == 47 and cover["unjournaled"] == []
    r = X.report(trades, 0.0, cover=cover)
    assert r["dropped"] == {"JOURNALED_LATE": 1, "DTE_OUTSIDE_BAND_AT_ENTRY": 2, "NOT_AT_BROKER": 1} and r["primary"]["n"] == 46
    assert (r["coverage"]["unseen"], r["coverage"]["unseen_in_owner_control"], r["coverage"]["share"]) == (4, 4, 0.92)
    assert r["statistical_label"] == MANUAL and r["label"] == "UNRESOLVED"


def test_a_trade_journaled_too_late_to_be_in_the_population_is_unseen():
    d = np.random.default_rng(16).standard_normal(51) * 0.5 + 0.6
    # the population is short of fifty: a trade bought before the cutoff and journaled after it would have been a member
    after_cutoff = fake(11, d, recorded=X.ENTRY_CUTOFF + timedelta(days=3))["L-0010"]
    trades = {**fake(10, d), "L-0010": after_cutoff}
    assert [t["trade_id"] for t in X.population(trades)] == [f"L-{i:04d}" for i in range(10)]
    cover = cover_of(trades, export(trades))
    assert [(x["trade_id"], x["journaled"]) for x in cover["journaled_too_late_for_the_population"]] == [("L-0010", "2027-11-15")]
    assert cover["matched"] == 11 and cover["unjournaled"] == [] and cover["exclude"] == {}
    assert X.report(trades, 0.0, cover=cover)["coverage"] == {**X.report(trades, 0.0, cover=cover)["coverage"], "usable": 10, "unseen": 1,
                                                              "unseen_in_owner_control": 1}
    # the population is full: the 51st trade journaled in time changes nothing, journaled late it is one more hidden trade
    full = fake(51, d)
    assert cover_of(full, export(full))["journaled_too_late_for_the_population"] == []
    full["L-0050"] = retimed(full["L-0050"], recorded="2026-12-14")                  # bought on 12-09, journaled five days later
    cover = cover_of(full, export(full))
    assert [x["trade_id"] for x in cover["journaled_too_late_for_the_population"]] == ["L-0050"] and cover["exclude"] == {}
    r = X.report(full, 0.0, cover=cover)
    assert (r["coverage"]["usable"], r["coverage"]["unseen"]) == (50, 1) and r["label"] == "UNRESOLVED" and r["statistical_label"] == MANUAL


def test_a_sale_and_a_new_purchase_of_one_contract_on_one_day_match_as_the_trades_they_were():
    trades = fake(50, np.random.default_rng(17).standard_normal(50) * 0.5 + 0.6)
    same = trades["L-0001"]["plan"]["contract"]["occ_symbol"]                        # L-0001: bought 12-14, sold 12-17
    again = retimed(trades["L-0002"], symbol=same, entry="2026-12-17", recorded="2026-12-17", out="2026-12-21", qty=1)
    two = {**trades, "L-0001": retimed(trades["L-0001"], qty=1), "L-0002": again}     # sold one, bought one again that day, sold it on 12-21
    broker = [r for r in export(trades) if r["option_symbol"] not in (same, trades["L-0002"]["plan"]["contract"]["occ_symbol"])]
    broker += [fill("BTO", same, "2026-12-14", 1), fill("STC", same, "2026-12-17", 1), fill("BTO", same, "2026-12-17", 1),
               fill("STC", same, "2026-12-21", 1)]
    trips, _ = X.round_trips(broker)
    merged = [t for t in trips if t["occ"] == same]
    assert len(merged) == 1 and merged[0]["contracts"] == 2 and merged[0]["exits"] == {"2026-12-17": 1, "2026-12-21": 1}   # one round trip at the broker
    cover = cover_of(two, broker)
    assert cover["exclude"] == {} and cover["matched"] == 49 and cover["unjournaled"] == [] and cover["journal_trades_not_at_broker"] == []
    assert X.report(two, 0.0, cover=cover)["label"] == MANUAL
    # the other honest reading of the same fills: one trade, scaled in on 12-17 after a partial sale
    one = {k: v for k, v in trades.items() if k != "L-0002"}
    one["L-0001"] = retimed(trades["L-0001"], qty=2)
    one["L-0001"]["exits"] = [{"exit_session": "2026-12-17", "quantity": 1}, {"exit_session": "2026-12-21", "quantity": 1}]
    one["L-0001"]["baseline_exit"]["manual"] = [{**one["L-0001"]["baseline_exit"]["manual"][0], "quantity": 1, "session": s}
                                               for s in ("2026-12-17", "2026-12-21")]
    cover = cover_of(one, broker)
    assert cover["exclude"] == {} and cover["matched"] == 49
    # and the trades still have to add up to the broker's exits
    wrong = {**two, "L-0002": retimed(again, out="2026-12-22")}
    cover = cover_of(wrong, broker)
    assert cover["exclude"] == {"L-0001": "EXITS_DIFFER_FROM_BROKER", "L-0002": "EXITS_DIFFER_FROM_BROKER"}


def test_entry_flags_are_counted_for_every_population_trade_not_only_the_usable_ones():
    trades = fake(50, np.random.default_rng(18).standard_normal(50) * 0.5)
    trades["L-0000"]["entry"]["flags"] = ["FILL_BEFORE_PLAN"]
    trades["L-0001"]["entry"]["flags"] = ["FILL_BEFORE_PLAN", "DTE_OUTSIDE_RULE_AT_FILL"]
    r = X.report(unsettle(trades, ["L-0001"]), 0.0)                                  # L-0001 is not usable; its flags still count
    assert r["report_only"]["entry_flags_all_population_trades"] == {"FILL_BEFORE_PLAN": 2, "DTE_OUTSIDE_RULE_AT_FILL": 1}
