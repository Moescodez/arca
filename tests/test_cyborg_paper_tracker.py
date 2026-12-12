"""The auto-paper tracker CYBORG-PAPER-TRACKER-v1: its frozen rule on made-up bars, and its ledger on a made-up store.
No network, no market data."""
import importlib.util
import json
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pytest

from src.cyborg import app, data, paper, paper_ledger as L, paper_tracker as T, rules, screen
from tests.test_cyborg_app import CFG, SAT, Client, auth, filings
from tests.test_cyborg_paper import paper_grant

P = T.load()
WEEK = rules.sessions(date(2026, 12, 7), date(2026, 12, 11), CFG)               # Monday to Friday
MON, TUE, WED, THU, FRI = WEEK
ROW = {"ticker": "AAA", "rank": 1, "prior_day_high": 100.0, "prior_day_low": 97.0, "atr20": 4.0, "group": "clear", "post_earnings": False}


@pytest.fixture(autouse=True)
def exposure_recorded(monkeypatch):
    monkeypatch.setattr(data, "exposures_missing", lambda *a: [])    # the owner-approved protected.py entries, assumed here


def panel(bars, days=WEEK):
    """bars: {ticker: [(o, h, l, c) or None per session]}."""
    return screen.panel_from_rows({d: [{"T": t, "o": b[i][0], "h": b[i][1], "l": b[i][2], "c": b[i][3], "v": 1e6}
                                       for t, b in bars.items() if i < len(b) and b[i]] for i, d in enumerate(days)})


def run_one(bars, row=ROW, session=MON, splits=(), t=None, days=WEEK):
    p = panel({row["ticker"]: bars}, days)
    return T.trade(row, session, p, splits, len(p.days) - 1 if t is None else t, P, CFG)


UP = [(99, 101, 98, 100.5), (100.6, 102, 99.9, 101.5), (101.5, 103, 101, 102.5), (102.5, 104, 102, 103.5), (103.5, 104.5, 103, 104)]


def test_a_break_of_the_prior_high_fills_there_and_the_week_ends_at_fridays_close():
    r = run_one(UP)
    assert (r["status"], r["kind"], r["entry_session"], r["exit_session"]) == ("CLOSED", "TIME_EXIT", "2026-12-07", "2026-12-11")
    assert r["entry_price"] == 100.0 and r["risk_unit"] == 3.0 and r["exit_price"] == 104.0 and r["flags"] == []
    assert r["r"] == round((104 * 0.9995 - 100 * 1.0005) / 3, 4) and r["r_stress"] == round((104 * 0.999 - 100 * 1.001) / 3, 4)
    assert r["r_stress"] < r["r"] and r["pct"] == round(100 * (104 * 0.9995 / (100 * 1.0005) - 1), 4)
    # a high that only touches the prior high is no entry, and the entry is taken on the list's own session only
    assert run_one([(99, 100.0, 98, 99.5)] + UP[1:])["status"] == "NO_BREAKOUT"
    assert run_one([(99, 99.9, 98, 99.5), (100, 105, 99.5, 104)] + UP[2:])["status"] == "NO_BREAKOUT"


def test_an_open_above_the_prior_high_fills_at_the_open():
    r = run_one([(101, 102, 100.5, 101.5)] + UP[1:])
    assert r["entry_price"] == 101.0 and r["risk_unit"] == 4.0 and r["flags"] == ["GAP_ENTRY_AT_OPEN"]


def test_both_levels_on_the_entry_day_are_a_full_loss_and_flagged():
    r = run_one([(99, 101, 96.9, 100.5)] + UP[1:])
    assert (r["status"], r["kind"], r["exit_session"], r["exit_price"]) == ("CLOSED", "INVALIDATION", "2026-12-07", 97.0)
    assert r["flags"] == ["BOTH_LEVELS_ENTRY_DAY"] and r["r"] == round((97 * 0.9995 - 100 * 1.0005) / 3, 4) < -1
    # a narrow prior range: the risk unit is floored at a quarter of the ATR, and the loss still counts as a full R
    narrow = {**ROW, "prior_day_low": 99.9}
    r = run_one([(99.95, 101, 99.8, 100.5)] + UP[1:], narrow)
    assert r["risk_unit"] == 1.0 and r["r"] == -1.0 and r["r_stress"] == -1.0 and set(r["flags"]) == {"R_FLOORED", "BOTH_LEVELS_ENTRY_DAY"}
    assert r["pct"] == round(100 * (99.9 * 0.9995 / (100 * 1.0005) - 1), 4)                # the percent result is the priced one
    # the same when the stock opens above the prior high and then trades down through the prior low
    r = run_one([(100.5, 101, 96.5, 97.5)] + UP[1:])
    assert r["entry_price"] == 100.5 and r["exit_price"] == 97.0 and "BOTH_LEVELS_ENTRY_DAY" in r["flags"] and r["r"] <= -1.0


def test_a_later_low_at_the_prior_low_exits_there_or_at_a_lower_open():
    r = run_one([UP[0], (98, 99, 96, 98.5)] + UP[2:])
    assert (r["kind"], r["exit_session"], r["exit_price"]) == ("INVALIDATION", "2026-12-08", 97.0) and r["r"] < -1
    r = run_one([UP[0], (96.5, 99, 96, 98.5)] + UP[2:])
    assert (r["kind"], r["exit_price"]) == ("INVALIDATION", 96.5)
    r = run_one([UP[0], (98, 99, 97.0, 98.5)] + UP[2:])                               # a touch counts
    assert r["kind"] == "INVALIDATION"


def test_a_close_below_the_trail_exits_at_the_next_open():
    # entry 100, ATR 4: the trail is 6 below the highest of the entry and the earlier closes
    bars = [UP[0], (101, 109, 100.5, 108), (107, 107.5, 100.5, 101), (100.2, 103, 100, 102.5), (102.5, 104, 102, 103.5)]
    r = run_one(bars)
    assert (r["kind"], r["exit_session"], r["exit_price"]) == ("TRAIL_STOP", "2026-12-10", 100.2)
    # the day's own close does not raise the stop it is compared with: 101.9 against 100.5 - 6, not against 108 - 6
    assert run_one([UP[0], (101, 109, 100.5, 108)], t=1)["status"] == "OPEN"
    bars[2] = (107, 107.5, 101.5, 102.1)                                             # 102.1 is above 108 - 6
    assert run_one(bars)["kind"] == "TIME_EXIT"
    # a trail exit pending into the week's last session fills at that open, not at the close
    late = [UP[0], UP[1], UP[2], (102.5, 110, 102, 109.5), (102, 104, 101.5, 103.4)]
    late[3] = (102.5, 110, 102, 109.5)
    late[4] = (103, 104, 102.5, 103.9)
    assert run_one(late)["kind"] == "TIME_EXIT"
    late[3] = (102.5, 103, 96.9, 97.5)
    assert run_one(late)["kind"] == "INVALIDATION"


def test_the_week_ends_on_its_last_session_and_a_friday_list_is_in_and_out_the_same_day():
    assert T.week_end(MON, CFG) == FRI == T.week_end(FRI, CFG)
    assert T.week_end(date(2026, 12, 22), CFG) == date(2026, 12, 24)                  # Christmas Day is a Friday
    r = run_one([None, None, None, None, (99, 101, 98, 100.5)], session=FRI)
    assert (r["status"], r["kind"], r["exit_session"], r["exit_price"]) == ("CLOSED", "TIME_EXIT", "2026-12-11", 100.5)


def test_what_cannot_be_scored_is_counted_and_never_filled_in():
    assert run_one([None] + UP[1:])["status"] == "NO_ENTRY_BAR"
    r = run_one([UP[0], None] + UP[2:])
    assert r["status"] == "NO_DATA_AFTER_ENTRY" and r["missing_session"] == "2026-12-08"
    split = [{"ticker": "AAA", "execution_date": "2026-12-07", "split_from": 1, "split_to": 2}]
    assert run_one(UP, splits=split)["status"] == "SPLIT_AT_ENTRY"
    split[0]["execution_date"] = "2026-12-09"
    assert run_one(UP, splits=split)["status"] == "SPLIT_AFTER_ENTRY"
    assert run_one(UP, {**ROW, "prior_day_low": 101.0})["status"] == "INVALID_LEVELS"
    assert run_one(UP, {**ROW, "atr20": 0.0})["status"] == "INVALID_LEVELS"
    assert run_one(UP, session=date(2026, 12, 14))["status"] == "PENDING"            # a session the store does not hold yet
    assert T.trade(ROW, MON, None, (), -1, P, CFG)["status"] == "PENDING"


def test_no_bar_after_row_t_is_read_and_a_closed_trade_never_changes():
    rng = np.random.default_rng(7)
    days = rules.sessions(date(2026, 12, 7), date(2026, 12, 18), CFG)
    for _ in range(200):
        c = 100 + np.cumsum(rng.normal(0, 2.0, len(days)))
        o = c + rng.normal(0, 1.0, len(days))
        bars = [(float(a), float(max(a, b) + abs(rng.normal(0, 1))), float(min(a, b) - abs(rng.normal(0, 1))), float(b)) for a, b in zip(o, c)]
        full, closed = panel({"AAA": bars}, days), None
        for t in range(len(days)):
            cut = panel({"AAA": bars[:t + 1]}, days[:t + 1])
            a, b = T.trade(ROW, MON, cut, (), t, P, CFG), T.trade(ROW, MON, full, (), t, P, CFG)
            assert a == b                                                     # the full store, read up to t, gives the cut store's answer
            if closed is not None:
                assert a == closed
            elif a["status"] in ("CLOSED", "NO_BREAKOUT"):
                closed = a
        assert closed is not None and (closed["status"] == "NO_BREAKOUT" or closed["exit_session"] <= "2026-12-11")


def test_the_neighbouring_settings_are_report_only_and_the_frozen_one_is_among_them():
    bars = [UP[0], (101, 109, 100.5, 108), (107, 107.5, 100.5, 104.5), (104.2, 105, 104, 104.5), (104.5, 106, 104, 105.5)]
    rows = T.sensitivity([lst(MON, [ROW])], panel({"AAA": bars}), (), P, CFG)
    by = {(r["setting"], r["value"]): r for r in rows}
    assert [r["value"] for r in rows] == [1.5, 0.75, 3.0, 0.25, 0.125, 0.5] and [r["frozen"] for r in rows] == [True, False, False] * 2
    frozen = T.run([lst(MON, [ROW])], panel({"AAA": bars}), (), P, CFG)["top10"][0]
    assert by["trail.atr_multiple", 1.5]["mean_r"] == frozen["r"] == by["risk_unit.floor_atr_fraction", 0.25]["mean_r"]
    assert frozen["kind"] == "TIME_EXIT" and by["trail.atr_multiple", 0.75]["mean_r"] < frozen["r"]      # a tighter trail leaves on Wednesday's close
    assert P["trail"]["atr_multiple"] == 1.5 and P["risk_unit"]["floor_atr_fraction"] == 0.25               # nothing was changed in place


def lst(session, cands, pool=(), timely=True, in_rule=True):
    return {"for_session": session.isoformat(), "candidates": cands, "pool": list(pool), "timely": timely, "in_rule": in_rule}


def test_one_open_trade_per_ticker_in_each_book_and_the_benchmarks_run_beside_it():
    bars = {"AAA": UP, "BBB": [UP[0], (98, 99, 96, 98.5), (99, 106, 98.5, 105), (105, 106, 104, 105.5), (105.5, 107, 105, 106.5)],
            "CCC": UP}
    b = {**ROW, "ticker": "BBB", "rank": 2, "group": "warning", "post_earnings": True}
    pool = [{"ticker": "CCC", "rank": 11, "prior_day_high": 100.0, "prior_day_low": 97.0, "atr20": 4.0}]
    lists = [lst(MON, [ROW, b], pool), lst(TUE, [ROW, b], pool), lst(WED, [ROW, {**b, "prior_day_high": 99.0, "prior_day_low": 96.0}], pool)]
    out = T.run(lists, panel(bars), (), P, CFG)
    top = {(r["for_session"][-2:], r["ticker"]): r for r in out["top10"]}
    assert top["07", "AAA"]["status"] == "CLOSED" and top["08", "AAA"]["status"] == top["09", "AAA"]["status"] == "SKIPPED_OPEN_TRADE"
    assert top["07", "BBB"]["exit_session"] == "2026-12-08" and top["08", "BBB"]["status"] == "SKIPPED_OPEN_TRADE"   # it ended that session
    assert top["09", "BBB"]["status"] == "CLOSED" and top["09", "BBB"]["entry_price"] == 99.0                         # free again the day after
    assert [r["status"] for r in out["pool"]] == ["CLOSED", "SKIPPED_OPEN_TRADE", "SKIPPED_OPEN_TRADE"]              # the pool is its own book
    flat = [r for r in out["plain"] if r["ticker"] == "AAA"]
    assert [r["status"] for r in flat] == ["CLOSED"] * 3 and flat[0]["pct"] == round(100 * (104 * 0.9995 / (99 * 1.0005) - 1), 4)
    rep = T.report(out, P, date(2026, 12, 12), "2026-12-11")
    g = rep["groups"]
    assert g["Top 10, all names"]["entries"] == 3 and g["Top 10, all names"]["skipped_open_trade"] == 3
    assert g["Clear names (headline)"]["entries"] == 1 and g["Warning names"]["entries"] == 2 and g["POST_EARNINGS"]["candidates"] == 3
    assert g["Rank 1-5"]["candidates"] == 6 and g["Rank 6-10"]["candidates"] == 0
    assert g["Benchmark: other uptrend names, same rule"]["entries"] == 1 and g["Top 10, all names"]["breakout_rate_pct"] == 100.0
    assert rep["evaluation"]["label"] == "RUNNING_INTERIM_DESCRIPTIVE_NO_VERDICT" and rep["evaluation"]["primary_entries"] == 1
    assert rep["max_concurrent_top10"] == 2 and rep["max_concurrent_clear"] == 1
    # a late list, or one ranked by another rule, is scored apart and never in the groups or the sample
    out = T.run([lst(MON, [ROW], timely=False), lst(TUE, [ROW]), lst(WED, [{**b, "prior_day_high": 99.0, "prior_day_low": 96.0}], in_rule=False)],
                panel({**bars, "AAA": [UP[0], (100.6, 102, 99.9, 101.5)] + UP[2:]}), (), P, CFG)
    rep = T.report(out, P, date(2026, 12, 12), "2026-12-11")
    assert rep["lists"] == {"counted": 1, "not_counted": ["2026-12-07", "2026-12-09"]} and rep["outside_the_sample"]["entries"] == 2
    # Monday's late trade in AAA is still open on Tuesday, and it does not block the counted list's AAA
    assert out["top10"][1]["status"] == "CLOSED" and rep["groups"]["Top 10, all names"]["entries"] == 1 == rep["evaluation"]["primary_entries"]


def test_a_list_is_timely_only_before_its_session_can_be_known_and_in_rule_only_as_registered():
    at = lambda d, h, m=0: datetime(d.year, d.month, d.day, h, m, tzinfo=rules.ET)        # noqa: E731
    assert T.timely(MON, at(date(2026, 12, 5), 9), date(2026, 12, 4), P)                  # the weekend before
    assert T.timely(MON, at(MON, 15), date(2026, 12, 4), P)                               # in the session: no daily bar exists yet
    assert not T.timely(MON, at(MON, 18), date(2026, 12, 4), P)                           # the bars are final from 18:00
    assert not T.timely(MON, at(MON, 8), MON, P) and not T.timely(MON, at(MON, 8), None, P)   # the store already holds the session
    good = {"rules_sha256": P["screen"]["rules_sha256"], "ranking_mode": "INTERIM_20D_WARMUP", "for_session": "2026-12-07"}
    assert T.in_rule(good, P) and T.in_rule({**good, "for_session": "2027-02-03"}, P)
    assert not T.in_rule({**good, "for_session": "2027-02-04"}, P) and not T.in_rule({**good, "ranking_mode": "FULL_63D"}, P)
    assert not T.in_rule({**good, "rules_sha256": "0" * 64}, P) and not T.in_rule({**good, "for_session": "2026-12-04"}, P)
    assert T.group("no warning inside 21-45 DTE: earnings expected about 2027-02-17") == "clear"
    assert T.group("WARNING on every 21-45 DTE expiry: earnings date not known") == T.group(None) == "warning"
    assert P["screen"]["rules_sha256"] == rules.sha()                                      # the rule set the tracker judges is the one in force


def rec(session, rank, r, status="CLOSED", group="clear", **kw):
    return {"for_session": session, "entry_session": session, "exit_session": session, "week_end": session, "timely": True, "in_rule": True,
            "book": "top10", "ticker": f"T{rank}", "rank": rank, "group": group, "post_earnings": False, "status": status,
            "r": r, "r_stress": r - 0.05, "pct": r, "flags": [], "kind": "TIME_EXIT", **kw}


def weeks(n, per_week, value, start=date(2026, 12, 7)):
    return [rec((start + timedelta(days=7 * w)).isoformat(), k + 1, value(w, k)) for w in range(n) for k in range(per_week)]


def test_the_sample_is_the_first_entries_on_clear_names_by_session_then_rank():
    small = {**P, "sample": {**P["sample"], "primary_entries": 3}}
    top = [rec("2026-12-08", 2, 0.1), rec("2026-12-07", 9, 0.2), rec("2026-12-07", 3, 0.3, group="warning"), rec("2026-12-08", 1, 0.4),
           rec("2026-12-07", 4, 0.0, status="NO_BREAKOUT"), rec("2026-12-09", 1, 0.5), {**rec("2026-12-07", 1, 0.6), "timely": False}]
    assert [(r["for_session"], r["rank"]) for r in T.primary(top, small)] == [("2026-12-07", 9), ("2026-12-08", 1), ("2026-12-08", 2)]
    assert len(T.primary(top, P)) == 4


def test_the_decision_rule_gives_no_verdict_early_and_needs_the_sample_the_weeks_and_the_coverage():
    def judge(top, pool=(), today=date(2027, 2, 9)):
        return T.evaluate({"top10": top, "pool": [{**r, "book": "pool"} for r in pool], "plain": []}, P, today)
    wobble = lambda w, k: 0.5 + 0.3 * ((w + k) % 3 - 1)                                   # noqa: E731
    good = weeks(8, 9, wobble)                                                            # 72 closed entries in 8 weeks, mean +0.5R
    assert judge(good[:20], today=date(2026, 12, 12))["label"] == "RUNNING_INTERIM_DESCRIPTIVE_NO_VERDICT"
    assert judge(good[:50])["label"] == "INSUFFICIENT_SAMPLE"                             # under 60 closed
    assert judge(weeks(5, 14, wobble))["label"] == "INSUFFICIENT_SAMPLE"                  # 70 closed, but only 5 entry weeks
    assert judge(good + [rec("2026-12-07", 99, 0, status="OPEN")])["label"] == "RUNNING_INTERIM_DESCRIPTIVE_NO_VERDICT"
    lost = [rec("2026-12-07", 50 + i, 0, status="NO_ENTRY_BAR") for i in range(9)]
    assert judge(good + lost)["label"] == "INTEGRITY_LIMITED" and judge(good + lost[:7])["label"] != "INTEGRITY_LIMITED"
    flat_pool = weeks(8, 30, lambda w, k: 0.1 * ((w + k) % 3 - 1))                        # the benchmark earns nothing
    e = judge(good, flat_pool)
    assert e["label"] == "PAPER_SUPPORTED_DEVELOPMENT_ONLY" and e["mean_r"] == 0.5 and e["p_one_sided_rule"] <= 0.1
    assert e["weeks_paired_with_pool"] == 8 and e["mean_weekly_difference_vs_pool_r"] == 0.5 and e["g2_sd_below_5"] is True
    assert e["cost_fragile"] is False and e["usable"] == 72 and e["coverage"] == 1.0
    same_pool = weeks(8, 30, wobble)                                                      # the benchmark earns the same: the rank adds nothing
    assert judge(good, same_pool)["label"] == "RULE_POSITIVE_RANK_NOT_SHOWN" and judge(good)["label"] == "RULE_POSITIVE_RANK_NOT_SHOWN"
    assert judge(weeks(8, 9, lambda w, k: -0.2 + 0.3 * ((w + k) % 3 - 1)), flat_pool)["label"] == "NOT_SUPPORTED"
    noisy = weeks(8, 9, lambda w, k: 0.05 + (1.5 if w % 2 else -1.5))                     # whole weeks swing: a small mean is not reliable
    assert judge(noisy, flat_pool)["label"] == "NOT_SUPPORTED"
    thin = weeks(8, 9, lambda w, k: 0.06 + 0.3 * ((w + k) % 3 - 1))                       # an edge the size of the extra slippage
    assert judge(thin)["cost_fragile"] is True
    capped = judge(weeks(14, 9, wobble), today=date(2027, 1, 20))                         # the 100th entry closes the sample
    assert capped["primary_entries"] == 100 and capped["label"] != "RUNNING_INTERIM_DESCRIPTIVE_NO_VERDICT"


def test_the_r_distribution_of_a_made_up_market_is_stable():
    """Gates v3, G2: with the floor on the risk unit, R has a standard deviation below 5 on a random market."""
    rng = np.random.default_rng(11)
    days = rules.sessions(date(2026, 12, 7), date(2027, 1, 29), CFG)
    names = [f"N{i:03d}" for i in range(120)]
    bars, levels = {}, {}
    for n in names:
        c = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, len(days) + 1)))
        o = c[:-1] * np.exp(rng.normal(0, 0.01, len(days)))
        hi = np.maximum(o, c[1:]) * (1 + np.abs(rng.normal(0, 0.012, len(days))))
        lo = np.minimum(o, c[1:]) * (1 - np.abs(rng.normal(0, 0.012, len(days))))
        bars[n] = [tuple(float(x) for x in b) for b in zip(o, hi, lo, c[1:])]
        levels[n] = (hi, lo, c)
    lists = []
    for i, d in enumerate(days[1:], 1):
        rows = [{"ticker": n, "rank": k + 1, "group": "clear", "post_earnings": False, "prior_day_high": float(levels[n][0][i - 1]),
                 "prior_day_low": float(levels[n][1][i - 1]) if k % 7 else float(levels[n][0][i - 1]) * 0.9999,       # some absurdly narrow ranges
                 "atr20": float(0.04 * levels[n][2][i])} for k, n in enumerate(names)]
        lists.append(lst(d, rows))
    out = T.run(lists, panel(bars, days), (), P, CFG)
    r = np.array([x["r"] for x in out["top10"] if x["status"] == "CLOSED"])
    assert len(r) > 500 and float(r.std(ddof=1)) < 5 and float(np.abs(r).max()) < 40
    assert any("R_FLOORED" in x.get("flags", []) for x in out["top10"])


def script(name):
    spec = importlib.util.spec_from_file_location(f"cyborg_{name}", rules.ROOT / "scripts/cyborg" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_spec_pins_the_rule_files_and_the_records_carry_the_owners_words(tmp_path, monkeypatch):
    freeze, records = script("paper_tracker_freeze"), script("paper_records")
    spec = freeze.build()
    assert spec["pinned"] == {rel: L.file_sha(L.ROOT / rel) for rel in L.PINNED} and spec["rule"] == P and spec["trial_count"] == 1
    assert spec["sleeve"] == "A" and "Waived by the owner" in spec["red_team"] and spec["owner_approval"]["table"] == records.TABLE
    assert spec["first_list"]["sha256"] == freeze.FIRST_LIST_SHA256 and spec["first_list"]["for_session"] == P["lists"]["first_session"]
    power = spec["gates"]["G3_power"]
    assert power["detectable_mean_r_if_trades_were_independent"] == 0.276 and power["detectable_mean_r_with_shared_weeks"] == 0.414
    assert set(spec["decision_rule"]["labels"]) | {"RUNNING_INTERIM_DESCRIPTIVE_NO_VERDICT"} == set(T.LABELS)
    grant, decided = records.grant_event(CFG), records.decisions_event()
    assert data.paper_use_granted("paper_tracker", CFG, [grant]) and data.paper_use_granted("paper_exit_comparison", CFG, [grant])
    assert grant["payload"]["uses"]["paper_tracker"]["owner_statement"] in records.OWNER_APPROVAL["1_data_use"]
    assert grant["payload"]["uses"]["paper_exit_comparison"]["owner_statement"] in records.OWNER_APPROVAL["4_paper_exit_comparison"]
    assert "Waive the red-team spec review" in decided["payload"]["owner_statement"]["2_registration"]
    assert decided["payload"]["tracker_rules_table_approved"]["Time exit"] == "Friday 12-11 close" and decided["broker_execution_enabled"] is False
    # nothing is registered without the written spec, and the spec is not written over uncommitted rule files
    monkeypatch.setattr(freeze, "SPEC", tmp_path / "SPEC.json")
    monkeypatch.setattr(freeze, "SHA", tmp_path / "SPEC.json.sha256")
    with pytest.raises(SystemExit, match="write the spec first"):
        freeze.register(datetime(2026, 12, 7, 18, 0, tzinfo=timezone.utc))
    monkeypatch.setattr(freeze, "uncommitted", lambda: ["src/cyborg/paper_tracker.py"])
    with pytest.raises(SystemExit, match="commit these first"):
        freeze.main(["--write"])
    assert not (tmp_path / "SPEC.json").exists()


# ------------------------------------------------------------------------------------------------ the ledger, on a made-up store

@pytest.fixture
def env(tmp_path):
    return dict(root=tmp_path / "store", journal_path=tmp_path / "journal_paper.jsonl", out_dir=tmp_path / "reports", rows=auth(first="2026-11-02"),
                http=filings, ua="Test Person t@example.com", finnhub=lambda s, d: None, sleep=lambda s: None, log=lambda s: None)


def registered(tmp_path, pinned=None):
    """A spec file and the registry rows of a registered tracker: the registration and the owner's grant."""
    spec = tmp_path / "SPEC.json"
    spec.write_text(json.dumps({"pinned": pinned or {rel: L.file_sha(L.ROOT / rel) for rel in L.PINNED}}))
    return spec, [{"event_type": "experiment_registration", "strategy_id": T.TRIAL, "spec_sha256": L.file_sha(spec)}, paper_grant("paper_tracker")]


def test_the_tracker_is_off_until_it_is_registered_pinned_and_granted(env, tmp_path):
    rows = env["rows"]
    spec, reg = registered(tmp_path)
    assert L.ready(CFG, rows, spec=spec) == (False, f"{T.TRIAL} is not registered")
    assert "not on the registry" in L.ready(CFG, rows + reg[:1], spec=spec)[1]            # registered, but no grant from the owner
    assert L.ready(CFG, rows + reg, spec=spec) == (True, "registered")
    assert "not the registered one" in L.ready(CFG, rows + reg, spec=tmp_path / "missing.json")[1]
    other, reg2 = registered(tmp_path, {"configs/cyborg_paper_tracker_v1.json": "0" * 64})
    assert "a changed tracker rule is a new version" in L.ready(CFG, rows + reg2, spec=other)[1]
    report = app.morning(CFG, SAT, client=Client(), **env)
    ledger = tmp_path / "tracker.jsonl"
    assert L.snapshot(CFG, report, SAT, root=env["root"], path=ledger, rows=rows, spec=spec)["status"] == "OFF" and not ledger.exists()
    assert L.settle(CFG, SAT, root=env["root"], path=ledger, rows=rows, spec=spec)["status"] == "OFF"
    assert "off (" in L.morning_line({"status": "OFF", "reason": "x"}, None)


def test_the_morning_list_is_recorded_once_before_its_session_and_scored_from_its_own_session_on(env, tmp_path):
    spec, reg = registered(tmp_path)
    rows, ledger = env["rows"] + reg, tmp_path / "tracker.jsonl"
    kw = dict(root=env["root"], path=ledger, rows=rows, spec=spec)
    cl = Client()
    report = app.morning(CFG, SAT, client=cl, **env)                                 # the list for Monday 2026-12-07, made on Saturday
    snap = L.snapshot(CFG, report, SAT, **kw)
    assert snap["status"] == "RECORDED" and snap["for_session"] == "2026-12-07" and snap["timely"] and snap["in_rule"]
    assert (snap["candidates"], snap["clear"], snap["pool"]) == (2, 1, 0)
    line = L.read(ledger)[0]
    assert line["payload"]["store_last_session"] == "2026-12-04" and line["tracker_config_sha256"] == T.sha()
    assert [(c["ticker"], c["group"], c["post_earnings"]) for c in line["payload"]["candidates"]] == [("LEAD", "clear", True), ("GOOD", "warning", False)]
    assert L.snapshot(CFG, report, SAT, **kw)["status"] == "ALREADY_RECORDED" and len(L.read(ledger)) == 1
    assert L.keep(SAT, ledger) == {"LEAD", "GOOD"} and L.keep(SAT + timedelta(days=30), ledger) == set()
    before = L.settle(CFG, SAT, **kw)                                                # no bar of the session yet: nothing to score
    assert before["status"] == "ON" and before["scored_through"] is None
    assert {r["status"] for r in before["records"]["top10"]} == {"PENDING"}
    assert "is recorded (2 names, 1 clear, 0 other uptrend names). Sample: 0 of 100" in L.morning_line(snap, before)
    # a list that does not reproduce from the store is refused
    with pytest.raises(L.TrackerError, match="not what the store gives"):
        L.build_list(CFG, {**report, "watchlist": report["watchlist"][::-1]}, SAT, root=env["root"], rows=rows)
    # the week trades; the next Saturday's run stores it and the tracker scores Monday's list
    later = SAT + timedelta(days=7)
    nxt = app.morning(CFG, later, client=cl, **env, also_held=L.keep(later, ledger))
    assert L.snapshot(CFG, nxt, later, **kw)["for_session"] == "2026-12-14"
    done = L.settle(CFG, later, **kw)
    lead, good = done["records"]["top10"][:2]
    c0 = report["watchlist"][0]["close"]
    assert (lead["status"], lead["kind"], lead["entry_session"], lead["exit_session"]) == ("CLOSED", "TIME_EXIT", "2026-12-07", "2026-12-11")
    assert lead["entry_price"] == report["watchlist"][0]["prior_day_high"] and abs(lead["exit_price"] - c0 * 1.004 ** 5) < 0.01
    assert lead["r"] > 0 and good["group"] == "warning" and good["status"] == "CLOSED"
    rep = done["report"]
    assert rep["groups"]["Clear names (headline)"]["entries"] == 1 and rep["evaluation"]["primary_entries"] == 1
    assert rep["evaluation"]["label"] == "RUNNING_INTERIM_DESCRIPTIVE_NO_VERDICT" and done["scored_through"] == "2026-12-11"
    assert [x["for_session"] for x in done["lists"]] == ["2026-12-07", "2026-12-14"] and all(x["timely"] and x["in_rule"] for x in done["lists"])
    # the paper scorecard prints the tracker's table first, then the option table
    monkey = pytest.MonkeyPatch()
    monkey.setattr(L, "PATH", ledger)
    monkey.setattr(L, "SPEC", spec)
    try:
        card = paper.scorecard(CFG, later, journal_path=env["journal_path"], root=env["root"], out_dir=env["out_dir"], rows=rows)
    finally:
        monkey.undo()
    text = paper.render(card)
    assert text.index("## A. Auto-paper tracker") < text.index("## B. Your option paper trades")
    assert "RUNNING_INTERIM_DESCRIPTIVE_NO_VERDICT: 1 of 100 clear-name entries, 1 closed." in text and "| Clear names (headline) | 2 | 1 | 100% | 1 | 1 |" in text
    assert "carries no verdict" in text and "INSUFFICIENT_SAMPLE whatever the figures show" in text and "Awaiting bars: 2." in text
    # an edited ledger is refused
    ledger.write_text(ledger.read_text().replace('"LEAD"', '"LEAK"', 1))
    assert L.verify(ledger)["status"] == "BROKEN"
    with pytest.raises(L.TrackerError, match="hash mismatch"):
        L.settle(CFG, later, **kw)


def test_a_list_recorded_after_its_session_is_kept_out_of_the_sample(env, tmp_path):
    spec, reg = registered(tmp_path)
    rows, ledger = env["rows"] + reg, tmp_path / "tracker.jsonl"
    report = app.morning(CFG, SAT, client=Client(), **env)
    late = datetime(2026, 12, 7, 23, 30, tzinfo=timezone.utc)                        # Monday 18:30 ET: the session's bars are final
    snap = L.snapshot(CFG, report, late, root=env["root"], path=ledger, rows=rows, spec=spec)
    assert snap["status"] == "RECORDED" and snap["timely"] is False
    assert "NOT TIMELY" in L.morning_line(snap, None)
    got = L.lists(L.read(ledger), P)[0]
    assert got["timely"] is False and got["in_rule"] is True and got["generated_before_open"] is True
