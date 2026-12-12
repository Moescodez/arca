"""Protected-history regression tests (owner approved 2026-11-18: seal index 2026-01-03..2026-06-30; plan
docs/research/capability_audit/INTEGRITY_REMEDIATION_PLAN.md, P1-A/B/C). No network, no price data."""
import dataclasses
import json
import re
from datetime import date
from pathlib import Path

import pytest

from src.data_acquisition import protected

ROOT = Path(__file__).resolve().parents[1]
INDEX = ("NQ", "MNQ", "ES", "MES", "RTY", "M2K", "NDX", "SPX", "RUT", "NASDAQ100", "SP500", "COT-NQ", "COT-MNQ")
SEALED_DAYS = (date(2026, 1, 3), date(2026, 1, 5), date(2026, 3, 2), date(2026, 6, 30))


@pytest.mark.parametrize("inst", INDEX)
def test_index_validation_window_is_sealed_and_boundaries_hold(inst):
    for d in SEALED_DAYS:
        with pytest.raises(protected.ProtectedWindow, match="sealed index validation"):
            protected.assert_permitted(inst, d, d)
    with pytest.raises(protected.ProtectedWindow):
        protected.assert_permitted(inst, date(2025, 12, 1), date(2026, 1, 10))      # any overlap
    protected.assert_permitted(inst, date(2025, 3, 17), date(2026, 1, 2))           # development stays open
    protected.assert_permitted(inst, date(2025, 12, 31), date(2025, 12, 31))


def test_gold_windows_unchanged_by_this_change():
    protected.assert_permitted("MGC", date(2026, 3, 2), date(2026, 3, 2))          # owner sealed index only
    with pytest.raises(protected.ProtectedWindow):
        protected.assert_permitted("MGC", date(2026, 7, 1), date(2026, 7, 1))


def test_every_window_copy_derives_from_the_guard():
    from src.arca_mcp import tools
    from src.arca_intelligence import data
    import sys
    sys.path.insert(0, str(ROOT / "scripts/research"))
    import check_proposal
    want = protected.windows("index")
    assert tools.RESERVED_WINDOWS == want and data.RESERVED_WINDOWS == want
    assert ("2026-01-03", "2026-06-30") in {(a, b) for a, b, _ in want}
    assert "2026-01-03..2026-06-30" in check_proposal.SEALED["NQ"] and "2026-01-03..2026-06-30" in check_proposal.SEALED["ES"]
    src = (ROOT / "scripts/build_strategy_market_record.py").read_text()
    assert '"2026-01-05", "2026-06-30"' not in src and 'windows("index")' in src


def _no_fetch(*a, **k):
    raise AssertionError("a request was attempted")


def test_acquisition_core_refuses_before_any_request():
    from src.data_acquisition import core

    class Stub:
        NAME = "stub"
        TERMS = core.Terms("stub", "PERMITTED", "2026-11-18", ("test",), "test")

        def plan(self, *a, **k):
            raise AssertionError("planned despite a protected window")
    with pytest.raises(core.Refused, match="sealed index validation"):
        core.acquire(Stub(), "NQ", date(2026, 3, 2), date(2026, 3, 6), get=_no_fetch)


def test_native_preset_refuses_a_sealed_window(monkeypatch):
    from src.research import tradingview_presets as tp
    base = tp.PRESETS["TV-NQ-HISTORY-PROBE-v1"]
    monkeypatch.setitem(tp.PRESETS, "T", dataclasses.replace(base, id="T", date_from="2026-03-02", date_to="2026-03-20"))
    with pytest.raises(protected.ProtectedWindow):
        tp.get("T")


def test_admitted_stream_refuses_a_sealed_session():
    from src.backtest import admitted_stream
    info = {"product": "MNQ", "backtest_permitted": True, "status": "ADMITTED_WITH_EXCLUSIONS", "admitted_sessions": ["2026-03-02"]}
    with pytest.raises(protected.ProtectedWindow):
        admitted_stream.validate_binding(info, "MNQ")


def test_streaming_agent_refuses_a_sealed_session(tmp_path):
    from src.arca_mcp import streaming_agent
    from src.backtest.streaming_replay import MODELS
    req = {"model": sorted(MODELS)[0], "product": "MNQ", "source": {"format": "admitted_binding"}, "partition": "development",
           "external_processing_authorized": True, "authorization_reference": "test", "info": {"admitted_sessions": ["2026-03-02"]}}
    path = tmp_path / "request.json"
    path.write_text(json.dumps(req))
    with pytest.raises(protected.ProtectedWindow):
        streaming_agent.prepare_request(path)


def test_history_refuses_a_sealed_session():
    from src.arca_intelligence import history
    with pytest.raises(history.HistoryRefused):
        history._guard({"instrument": "NQ"}, "2026-03-02")


# Every module that constructs a market-data client must state how protected history is kept out of it.
FETCHER_BASIS = {
    "src/data_acquisition/adapters/massive_fx.py": "guard: data_acquisition.core.acquire",
    "src/backtest/futures_acquisition.py": "dormant and hash-pinned: acquire_dataset has no callers (asserted below)",
    "src/backtest/futures_data_audit.py": "metadata/coverage audit of the development dataset; hash-bound",
    "src/backtest/futures_coverage_expansion_audit.py": "coverage probe 2024-10-01..2025-03-17 only (fixed)",
    "src/backtest/tradingview_m2k_validation_v2_data.py": "consumed M2K validation acquisition (run once); refused by the guard if re-run",
    "src/backtest/gold/imom_spec.py": "gold spec; gold/specs.assert_permitted",
    "src/backtest/equity_orb15_data.py": "equity ORB15 data (not index futures); 120 registered, 0 run",
    "src/research/prospective_futures_collector.py": "forward observation after 2026-10-23 (forward rule P1-D after 2026-12-06)",
    "src/research/m2k_shadow_pipeline.py": "forward observation after 2026-10-25 (forward rule P1-D after 2026-12-06)",
    "src/data_fetchers/polygon_fetcher.py": "equity app live data",
    "src/data/market_data_service.py": "equity app live data",
    "src/data/multi_source_market_data.py": "equity app live data",
    "src/data/market_data_health.py": "equity app provider health",
    "scripts/check_api_keys.py": "key check, no bars",
    "scripts/mnq_c1_a1_databento_cost.py": "metadata endpoints only (cost), fixed reserved A1 window",
    "scripts/ops/massive_connectivity_check.py": "guard: protected.assert_permitted",
    "scripts/ops/build_raw_data_manifest.py": "local manifest, no fetch",
    "scripts/research/c1_hist_b.py": "fixed registered window NQ 2019-06..2022-10 (consumed)",
    "scripts/research/c1_hist_b_register.py": "registration and cost only",
    "scripts/research/c1_hist_databento.py": "fixed registered window NQ 2019-06..2022-10 (consumed)",
    "scripts/research/level_depletion_v3_acquire.py": "guard: protected.assert_permitted per chunk; fixed NQ 2010-06-06..2018-12-31 (on owner hold)",
    "scripts/research/level_depletion_databento_cost.py": "metadata only (get_cost, dataset range); no bars fetched",
    "scripts/research/orderflow_databento_cost.py": "metadata only (get_cost); assert_permitted runs before every query",
    "scripts/research/sleeve_b_databento_cost.py": "metadata only (get_cost, get_billable_size); assert_permitted runs "
                                                   "before every query; windows end 2026-06-30T21:00Z, the close of "
                                                   "trade date 2026-06-30",
    "scripts/research/pre_earn_drift_acquire.py": "closed snapshot: every stage refuses once its receipt exists (row 2322; "
                                                  "test_no_stage_runs_once_the_receipt_exists). Before that it needed the "
                                                  "frozen spec, the owner approval and the trial and acquisition "
                                                  "registrations, then one whole-file assert_permitted('US-STOCKS') over "
                                                  "2024-12-09..2026-06-30 under owner release D1 (row 2315). That label does "
                                                  "not guard the index ETFs inside the grouped-daily files: see "
                                                  "protected.EXPOSURES (rows 2330, 2332, 2333). Readers of the snapshot call "
                                                  "assert_permitted_each",
    "scripts/research/qqq_follow_shadow_download.py": "forward authorization: forward_collection.assert_collection_authorized "
                                                      "on every date before any request (QQQ-FORWARD-COLLECTION-AUTH-v1, row "
                                                      "2274, sessions from 2026-12-01; sealed windows and future dates are "
                                                      "refused); refuses before the study is registered; collection only, no "
                                                      "research access",
    "scripts/research/qqq_support_break_vix_download.py": "fixed window VIX 2023-09-01..2026-11-26 through owner release VIX-2026-H2-FOR-QQQ-SUPPORT-BREAK-v1; refuses before registration",
    "scripts/research/qqq_patterns_mtf_download.py": "fixed window QQQ 2026-01-05..2026-11-26 through owner release QQQ-2026-PATTERN-EXPLORATION-v1; refuses before registration",
    "scripts/research/level_depletion_v3_quote_verify.py": "metadata only (get_cost, symbology.resolve); no bars fetched",
    "scripts/run_cross_market_pilot.py": "equity pilot, development window to 2026-01-02 (fixed)",
    "src/cyborg/data.py": "forward authorization: forward_collection.assert_collection_authorized on every session before any "
                          "request and again before the store is read (CYBORG-LEADER-v1-SCREEN-COLLECTION-AUTH-1; sessions "
                          "before the owner's first session and future dates are refused). The label US-COMMON-STOCKS is in no "
                          "sealed family, so two further checks stand in: scripts/cyborg/cyborg_records.py refuses a first "
                          "session on sealed M2K or MGC holdout dates without the owner's words, and no request is made until "
                          "protected.EXPOSURES names the store for the index, gold and context families "
                          "(test_nothing_is_requested_or_read_until_the_protected_record_names_the_store). Live screening for "
                          "Sleeve A only, no research access. The whole-market response is filtered in memory to allowed common "
                          "stocks and each kept symbol is checked by its own family (universe.guard_symbols), on the way in and "
                          "on the way out, so no index tracker, ETF or fund is written "
                          "(test_only_allowed_liquid_common_stocks_reach_the_disk)",
    # Closed Sleeve A research fetchers (owner, 2026-12-11: "add the accurate protection-basis classification entries for
    # the 6 already-closed research scripts ... referencing their existing registry rows").
    "scripts/research/oddlot_stage0b_cost.py": "free Databento metadata only (get_cost, get_billable_size, "
                                               "get_dataset_condition, list_datasets; any other endpoint is refused); every "
                                               "event date goes through protected.assert_permitted_each before a request; "
                                               "nothing delivered or bought. ODDLOT-TENDER-v1 stage 0b, closed "
                                               "STARVED_FORWARD_ONLY (row 2394)",
    "scripts/research/oddlot_stage0b_run.py": "owner-approved purchase of 83 ohlcv-1d bars, one per event, session s only, "
                                              "hard cap $1 (quoted first, refused over the cap); "
                                              "protected.assert_permitted_each per event; snapshot manifest and blind terms "
                                              "sha-checked; 2026 events aggregate-only under D1 (row 2393). ODDLOT-TENDER-v1 "
                                              "stage 0b, closed STARVED_FORWARD_ONLY (row 2394)",
    "scripts/research/sip_orb5_databento_quote.py": "free Databento metadata only (get_dataset_condition, get_cost; any "
                                                    "other endpoint is refused); protected.assert_permitted on each "
                                                    "instrument and window before a request; nothing delivered or bought. "
                                                    "SIP-ORB5-LONG-v1 pre-census quote, owner 2026-12-10; the study is "
                                                    "closed (rows 2397-2402)",
    "scripts/research/sip_orb5_feed2_quote.py": "free Databento metadata only (get_cost, get_dataset_condition); "
                                                "protected.assert_permitted and assert_permitted_each on every symbol and "
                                                "session before a request; nothing delivered, bought or registered. Priced "
                                                "the replacement feed after SIP-ORB5-SLIPCENSUS-v1 (row 2399); the v2 census "
                                                "ran under rows 2400-2402",
    "scripts/research/sip_orb5_slipcensus_run.py": "SIP-ORB5-SLIPCENSUS-v1: refuses without the registration (row 2397) and "
                                                   "the frozen spec and plan hashes; protected.assert_permitted over the fixed "
                                                   "window and assert_permitted_each per symbol; every download quoted first "
                                                   "against a hard $5 cumulative cap in its spend ledger; no 2026 data read. "
                                                   "Outcome INCONCLUSIVE_DATA (row 2399)",
    "scripts/research/sip_orb5_slipcensus_v2_run.py": "SIP-ORB5-SLIPCENSUS-v2: refuses without the v2 registration (row "
                                                      "2400) and the pinned plan hashes; protected.assert_permitted over v1's "
                                                      "fixed window and assert_permitted_each per symbol; every download "
                                                      "quoted first against a hard $12 cumulative cap in its own ledger; no "
                                                      "2026 data read. Ran once: KILL (row 2401); SIP-ORB5-LONG-v1 closed "
                                                      "(row 2402)",
    "src/desk/live_fetch.py": "live desk telemetry, not acquisition: Massive end-of-day daily and 5-minute bars for SPY, QQQ "
                              "and the desk's common stocks, written only to data/desk/live_cache through guard_path (refuses "
                              "any other path, data/historical and protected.py); never research evidence. Its rolling window "
                              "always overlaps the protected windows, so instead of assert_permitted the exposure is recorded: "
                              "protected.EXPOSURES ARCA-DESK-v1.1-* (owner 2026-12-11, registry row 2403)",
    # FLOWTREND-CL (Sleeve B, CL futures, Databento GLBX.MDP3). Owner 2026-12-09: "add the five FLOWTREND fetch/freeze
    # files to test_every_market_data_fetcher_is_classified's protection-basis list".
    "scripts/research/flowtrend_cl_fetch.py": "CL only, fixed chunks 2010-06-06..2021-06-30T21:00Z; check_window runs "
                                              "protected.assert_permitted('CL', first, last) before any request; the paid "
                                              "pull refuses without the registration, the pinned files, stage 0 and a "
                                              "non-empty PURCHASE_APPROVAL (None as committed); 'cost' is free metadata "
                                              "(get_cost, get_record_count)",
    "scripts/research/flowtrend_cl_v2_fetch.py": "CL only, v1's frozen chunks; calls v1's check_window "
                                                 "(protected.assert_permitted('CL', ...)) before any request; refuses "
                                                 "without the v2 registration, the acquisition row, matching chunk files "
                                                 "and a non-empty PURCHASE_APPROVAL (None as committed); keeps a chunk only "
                                                 "when its vendor warning names the 19 frozen degraded days",
    "scripts/research/flowtrend_cl_freeze.py": "no market-data request: writes the spec and the registration only "
                                               "(the pattern matches its licence notes); guards are declared in the spec "
                                               "and enforced by the fetch script and flowtrend_cl.guard_frame",
    "scripts/research/flowtrend_cl_v2_freeze.py": "no market-data request: reads the saved, hash-checked "
                                                  "metadata.get_dataset_condition answer and writes the spec and the "
                                                  "registration only",
    "src/research/flowtrend_cl_v2.py": "no request: reads saved files only, through v1's load_raw and guard_frame "
                                       "(rows before 2021-06-30T21:00Z, protected.assert_permitted('CL', first, last)); "
                                       "verify_raw checks each file against its receipt, and it refuses unless the frozen "
                                       "spec is registered",
}
GOLD_SCRIPTS_BASIS = "gold: gold/specs.assert_permitted or fixed registered windows (index guard not applicable)"


def test_every_market_data_fetcher_is_classified():
    pat = re.compile(r"MassiveClient\(|databento|Historical\(|polygon\.io|api\.massive|hist\.databento")
    found = set()
    for base in ("src", "scripts"):
        for f in (ROOT / base).rglob("*.py"):
            rel = str(f.relative_to(ROOT))
            if "capability_audit" in rel or "worktrees" in rel:
                continue
            if pat.search(f.read_text(errors="ignore")):
                found.add(rel)
    unclassified = sorted(r for r in found if r not in FETCHER_BASIS and not r.startswith("scripts/gold/"))
    assert not unclassified, f"new market-data fetchers need a protection basis: {unclassified}"


def test_pinned_bulk_acquisition_stays_dormant():
    callers = [str(f.relative_to(ROOT)) for base in ("src", "scripts") for f in (ROOT / base).rglob("*.py")
               if "acquire_dataset(" in f.read_text(errors="ignore") and f.name != "futures_acquisition.py"
               and "worktrees" not in str(f)]
    assert not callers, f"acquire_dataset is unguarded and pinned; route acquisitions through data_acquisition.core: {callers}"


# Step 1 (owner approved 2026-11-18): index ETFs carry the index windows.
import pytest as _pytest  # noqa: E402
from datetime import date as _date  # noqa: E402
from src.data_acquisition import protected as _p  # noqa: E402


@_pytest.mark.parametrize("etf", ["QQQ", "SPY", "IWM", "spy"])
def test_index_etfs_take_index_windows(etf):
    assert _p.family(etf) == "index"
    for a, b in [(_date(2022, 11, 1), _date(2022, 11, 1)), (_date(2024, 10, 31), _date(2024, 10, 31)),
                 (_date(2026, 1, 3), _date(2026, 1, 3)), (_date(2026, 6, 30), _date(2026, 6, 30)), (_date(2026, 7, 1), _date(2026, 7, 1))]:
        with _pytest.raises(_p.ProtectedWindow):
            _p.assert_permitted(etf, a, b)


def test_consumed_etf_research_spans_stay_permitted():
    # the registered ETF intraday studies used 2024-11-04..2026-01-02; the sector study used 1999-07-01..2014-12-31
    _p.assert_permitted("SPY", _date(2024, 11, 4), _date(2026, 1, 2))
    _p.assert_permitted("QQQ", _date(2024, 11, 4), _date(2026, 1, 2))
    _p.assert_permitted("IWM", _date(2024, 11, 4), _date(2026, 1, 2))
    _p.assert_permitted("SPY", _date(1999, 7, 1), _date(2014, 12, 31))


def test_trackers_follow_the_owner_ruling_of_2026_12_03():
    # INDEX-2026H1-DAILY-EXPOSURE-1 (row 2330): Nasdaq-100, S&P 500 and Russell 2000 trackers join the index family
    for s in ("TQQQ", "SQQQ", "VOO", "IVV"):
        assert _p.family(s) == "index"
    # owner 2026-12-03, "seal the Dow with the index family"; Dow Inc. (DOW) and DuPont (DD) are stocks and stay context
    assert _p.family("DIA") == "index" and _p.family("YM") == "index"
    assert _p.family("DOW") == "context" and _p.family("DD") == "context"
