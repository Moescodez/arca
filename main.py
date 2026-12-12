import sys
import os
import json
import time
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Optional

# Keep bounded research commands ahead of legacy dashboard/numerical imports.
if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "arca-agent":
    from src.arca_mcp.local_agent import main as arca_agent_main
    raise SystemExit(arca_agent_main(sys.argv[2:]))
if __name__ == "__main__" and len(sys.argv) > 1 and sys.argv[1] == "research-operator":
    from src.research.arca_operator_cli import main as research_operator_main
    raise SystemExit(research_operator_main(sys.argv[2:]))

import uvicorn
from src.webhook_server import app
from configs.settings import SOXL_HOLDINGS, SOXL_TOP_10, MACRO_TICKERS
from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.processors.indicators import IndicatorEngine
from src.processors.patterns import PatternEngine
from src.processors.macro_analyzer import MacroAnalyzer
import traceback

#!/usr/bin/env python3
"""
ARCA — company research command center CLI.

Primary: scan-universe | scan-opportunities | full-cycle-run | supervisor-daily
Legacy: scan, quick (SOXL-focused holdings scan — ticker universe only)
"""

from configs.branding import ENGINE_FOOTER, ENGINE_NAME, ENGINE_TAGLINE, LEGACY_PRODUCT_NOTE

os.environ['OBJC_DISABLE_INITIALIZE_FORK_SAFETY'] = 'YES'
os.environ['OMP_NUM_THREADS'] = '4'

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def banner():
    print(f"""
    ╔══════════════════════════════════════════════════════════════════╗
    ║   {ENGINE_NAME:<62} ║
    ║   {ENGINE_TAGLINE:<62} ║
    ║   {ENGINE_FOOTER:<62} ║
    ╚══════════════════════════════════════════════════════════════════╝
    """)
    if LEGACY_PRODUCT_NOTE:
        print(LEGACY_PRODUCT_NOTE)


def run_scan_opportunities():
    """Primary scan — broad multi-sector opportunity universe."""
    from src.app.opportunity_scan import scan_default_opportunities
    from src.utils.fd_guard import ensure_nofile_limit

    ensure_nofile_limit(minimum=4096)
    result = scan_default_opportunities(
        skip_news=_parse_no_news_flag(),
        fast_mode=_parse_fast_flag(),
    )
    if "--sync-notion" in sys.argv:
        _sync_research_board_after_scan(result)


# Compatibility names retained for older launchers and integrations. They use
# the current research-only scanner and do not broaden execution authority.
run_scan = run_scan_opportunities
run_quick = run_scan_opportunities
run_orb = run_scan_opportunities
run_structure = run_scan_opportunities


def _sync_research_board_after_scan(scan_result: dict) -> None:
    """Push latest Research Board CSV to Notion after scan (explicit --sync-notion)."""
    import os
    from pathlib import Path

    from src.integrations.notion_research_board_sync import (
        NotionSyncConfigError,
        find_latest_research_board_csv,
        format_sync_console,
        sync_research_board_csv,
    )
    from src.integrations.notion_sync_status import write_notion_sync_log

    api_key = os.getenv("NOTION_API_KEY", "").strip()
    db_id = os.getenv("NOTION_RESEARCH_DATABASE_ID", "").strip()
    if (
        not api_key
        or api_key.lower().startswith("your_")
        or not db_id
        or db_id.lower().startswith("your_")
    ):
        print("ℹ️  Notion sync skipped — NOTION_API_KEY or NOTION_RESEARCH_DATABASE_ID not configured.")
        return

    csv_path = scan_result.get("research_board_csv_path")
    if csv_path:
        csv_path = Path(csv_path)
    else:
        csv_path = find_latest_research_board_csv()
    if not csv_path or not Path(csv_path).exists():
        print("ℹ️  Notion sync skipped — no Research Board CSV from scan.")
        return

    try:
        sync_result = sync_research_board_csv(
            csv_path,
            dry_run=False,
            dedupe_ticker=True,
        )
        write_notion_sync_log(sync_result.to_dict())
        print(format_sync_console(sync_result))
        if sync_result.failed:
            print(
                f"⚠️  Notion sync finished with failures — "
                f"created {sync_result.created}, skipped {sync_result.skipped}, failed {sync_result.failed}."
            )
        else:
            print(
                f"✅ Notion sync complete — "
                f"created {sync_result.created}, skipped {sync_result.skipped}, failed {sync_result.failed}."
            )
    except NotionSyncConfigError as exc:
        print(f"ℹ️  Notion sync skipped — {exc}")
    except Exception as exc:
        print(f"⚠️  Notion sync failed: {exc}")


def run_recover_watchlist():
    """Rebuild opportunity watchlist JSON from a decisions journal file."""
    from pathlib import Path

    from src.journal.decision_logger import recover_watchlist_from_journal

    journal = _parse_flag("--journal", "")
    if not journal and len(sys.argv) > 2 and not sys.argv[2].startswith("-"):
        journal = sys.argv[2]
    if not journal:
        print("Usage: python3 main.py recover-watchlist --journal logs/journal/decisions_YYYYMMDD_HHMMSS.jsonl")
        return
    try:
        path = recover_watchlist_from_journal(Path(journal))
        print(f"✅ Recovered watchlist: {path}")
        print("Next: python3 main.py export-research-board --latest")
    except Exception as exc:
        print(f"❌ {exc}")


def run_qqq_research_cmd():
    from src.research.ticker_orchestrator import run_qqq_research

    result = run_qqq_research()
    print(f"✅ QQQ research complete — {result['path']}")
    if result.get("missing_data"):
        print(f"⚠️  Missing data flags: {', '.join(result['missing_data'])}")


def run_ticker_research_cmd():
    import argparse

    parser = argparse.ArgumentParser(prog="research-ticker", add_help=False)
    parser.add_argument("--ticker", "-t", default="QQQ")
    args, _ = parser.parse_known_args(sys.argv[2:])
    sym = str(args.ticker or "QQQ").strip().upper().lstrip("$")

    from src.research.ticker_orchestrator import run_ticker_research

    result = run_ticker_research(sym)
    print(f"✅ {sym} research complete — {result['path']}")
    if result.get("missing_data"):
        print(f"⚠️  Missing data flags: {', '.join(result['missing_data'])}")


def run_server():
    from src.app.deployment_config import get_uvicorn_bind

    host, port = get_uvicorn_bind()
    uvicorn.run(app, host=host, port=port)


def run_test():
    print("\n=== THESISIQ SYSTEM TEST ===\n")
    tests_passed = 0
    tests_total = 6

    try:
        print(f"✅ Config: {len(SOXL_HOLDINGS)} holdings, {len(MACRO_TICKERS)} macro indicators")
        tests_passed += 1
    except Exception as e:
        print(f"❌ Config: {e}")

    try:
        f = YahooDataFetcher()
        prices = f.get_batch_prices(["NVDA", "SOXL"])
        for t, p in prices.items():
            print(f"   ✅ {t}: ${p:.2f}")
        tests_passed += 1
    except Exception as e:
        print(f"   ❌ Yahoo: {e}")

    try:
        e = IndicatorEngine()
        df = YahooDataFetcher().get_data("NVDA", "1mo", "1d")
        if not df.empty:
            s = e.calculate(df, "NVDA", "1D")
            print(f"   ✅ Indicators: EMA20=${s.ema_20}, RSI={s.rsi}")
        tests_passed += 1
    except Exception as e:
        print(f"   ❌ Indicators: {e}")

    try:
        p = PatternEngine()
        df = YahooDataFetcher().get_data("NVDA", "3mo", "1d")
        if not df.empty:
            patterns = p.detect(df, "NVDA", "1D")
            print(f"   ✅ Patterns: {len(patterns)} detected")
        tests_passed += 1
    except Exception as e:
        print(f"   ❌ Patterns: {e}")

    try:
        from src.ai.research_evals import run_contract_evals

        contracts = run_contract_evals(persist=False)
        if contracts["status"] == "pass":
            tests_passed += 1
            print(f"✅ Research contracts: {contracts['passed_count']}/{contracts['case_count']}")
        else:
            print("❌ Research contracts failed")
    except Exception as exc:
        print(f"❌ Research contracts: {type(exc).__name__}")

    try:
        import pandas as pd
        from src.backtest.execution import simulate_bracket

        bars = pd.DataFrame({"Open": [100, 80], "High": [101, 85], "Low": [99, 75],
                             "Close": [100, 82], "Volume": [100, 100]}, index=pd.date_range("2024-01-01", periods=2))
        result = simulate_bracket(bars, 0, "bullish", 100, 90, 130, cost_bps=0)
        if result["exit_price"] == 80 and result["rr_realized"] == -2:
            tests_passed += 1
            print("✅ Backtest contract: gap stop fills at observed open")
    except Exception as exc:
        print(f"❌ Backtest contract: {type(exc).__name__}")

    print(f"\n=== TEST RESULT: {tests_passed}/{tests_total} PASSED ===")
    if tests_passed == tests_total:
        print("🎉 ALL TESTS PASSED")
    return tests_passed == tests_total


def run_ticker(ticker):
    symbol = ticker.upper()
    print(f"ℹ️  Legacy `ticker` command removed — use: python main.py ticker-full-report --ticker {symbol}")
    if "--debug" in sys.argv:
        run_price_debug([symbol])
        return
    fetcher = YahooDataFetcher()
    snap = fetcher.get_price_debug(symbol)
    print(
        f"Price check: {symbol} ${snap.chosen_current_price} "
        f"({snap.price_source}) | bar {snap.last_candle_date}"
    )


def run_price_debug(tickers=None):
    tickers = tickers or ["SOXL", "AMD", "MU", "SPY", "QQQ"]
    fetcher = YahooDataFetcher()
    for symbol in tickers:
        fetcher.print_price_debug(symbol.upper())
        print()


def run_replay_import(csv_path=None):
    from src.journal.replay_journal import import_replay_csv, save_replay_json, summarize_replay_entries, format_replay_summary

    path = csv_path or str(
        Path(__file__).resolve().parent / "templates" / "tradingview_replay_journal_template.csv"
    )
    if not Path(path).exists():
        print(f"❌ CSV not found: {path}")
        return
    entries, invalid = import_replay_csv(path)
    out_dir = Path("logs/replay_journal")
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = save_replay_json(
        entries,
        out_dir / f"replay_import_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
    )
    report = summarize_replay_entries(entries, invalid_rows=invalid, total_rows=len(entries) + len(invalid))
    print(format_replay_summary(report))
    print(f"✅ Imported {len(entries)} entries → {json_path}")
    if invalid:
        print(f"⚠️  Skipped {len(invalid)} invalid row(s)")


def run_replay_summary(csv_path=None):
    from src.journal.replay_journal import import_replay_csv, summarize_replay_entries, format_replay_summary

    path = csv_path or str(
        Path(__file__).resolve().parent / "templates" / "tradingview_replay_journal_template.csv"
    )
    entries, invalid = import_replay_csv(path)
    report = summarize_replay_entries(entries, invalid_rows=invalid, total_rows=len(entries) + len(invalid))
    print(format_replay_summary(report))


def _parse_list_flag(flag_name, default=None):
    if flag_name not in sys.argv:
        return default or []
    idx = sys.argv.index(flag_name)
    values = []
    for arg in sys.argv[idx + 1 :]:
        if arg.startswith("--"):
            break
        values.extend(arg.split(","))
    return [v.strip() for v in values if v.strip()]


def run_backtest_patterns():
    from src.backtest.pattern_backtester import (
        PatternBacktestConfig,
        PatternBacktestEngine,
        format_pattern_accuracy_report,
        summarize_pattern_accuracy,
        write_pattern_reports,
    )

    tickers = [t.upper() for t in _parse_list_flag("--tickers", ["PLTR", "AMD", "NVDA", "SOXL"])]
    period = _parse_flag("--period", "6mo")
    timeframes = _parse_list_flag("--timeframes", ["1d"]) or ["1d"]
    patterns = _parse_list_flag("--patterns") or None

    config = PatternBacktestConfig(
        tickers=tickers,
        timeframes=timeframes,
        period=period,
        pattern_names=patterns,
    )
    print(f"\n📈 PATTERN BACKTEST — {len(tickers)} tickers | {period} | {', '.join(timeframes)}")
    engine = PatternBacktestEngine()
    results, missing = engine.run(config)
    report = summarize_pattern_accuracy(results, config, missing_data=missing)
    print(format_pattern_accuracy_report(report))
    paths = write_pattern_reports(results, report)
    for label, path in paths.items():
        print(f"✅ {label}: {path}")
    if missing:
        print(f"⚠️  Missing data: {', '.join(missing)}")
    failures = list(missing) + list(engine.calculation_errors)
    if failures:
        raise SystemExit(1)


def run_pattern_accuracy():
    from src.backtest.pattern_backtester import (
        PatternBacktestConfig,
        PatternBacktestEngine,
        format_pattern_accuracy_report,
        summarize_pattern_accuracy,
        write_pattern_reports,
    )

    ticker = _parse_flag("--ticker")
    if not ticker and len(sys.argv) > 2 and not sys.argv[2].startswith("--"):
        ticker = sys.argv[2]
    ticker = (ticker or "PLTR").upper()
    period = _parse_flag("--period", "6mo")
    timeframes = _parse_list_flag("--timeframes", ["1d"]) or ["1d"]

    config = PatternBacktestConfig(tickers=[ticker], timeframes=timeframes, period=period)
    print(f"\n📊 PATTERN ACCURACY — {ticker} | {period}")
    engine = PatternBacktestEngine()
    results, missing = engine.run(config)
    report = summarize_pattern_accuracy(results, config, missing_data=missing)
    print(format_pattern_accuracy_report(report))
    paths = write_pattern_reports(results, report)
    for label, path in paths.items():
        print(f"✅ {label}: {path}")
    failures = list(missing) + list(engine.calculation_errors)
    if failures:
        raise SystemExit(1)


def run_setup_report():
    from src.backtest.pattern_backtester import (
        PatternBacktestConfig,
        PatternBacktestEngine,
        format_pattern_accuracy_report,
        summarize_pattern_accuracy,
        write_pattern_reports,
    )

    pattern = _parse_flag("--pattern", "triangle")
    period = _parse_flag("--period", "6mo")
    tickers = [t.upper() for t in _parse_list_flag("--tickers", ["PLTR", "AMD", "NVDA", "SOXL"])]

    config = PatternBacktestConfig(
        tickers=tickers,
        period=period,
        pattern_names=[pattern],
    )
    print(f"\n📋 SETUP REPORT — pattern={pattern} | {period}")
    engine = PatternBacktestEngine()
    results, missing = engine.run(config)
    report = summarize_pattern_accuracy(results, config, missing_data=missing)
    print(format_pattern_accuracy_report(report))
    paths = write_pattern_reports(results, report)
    for label, path in paths.items():
        print(f"✅ {label}: {path}")
    failures = list(missing) + list(engine.calculation_errors)
    if failures:
        raise SystemExit(1)


def run_macro():
    analyzer = MacroAnalyzer()
    ctx = analyzer.get_full_context()
    bias = analyzer.get_trading_bias(ctx)
    print(f"\nVIX: {ctx.get('vix')} | Bias: {bias.upper()}")


def _parse_flag(flag_name, default=None):
    """Lightweight arg parser for --key value pairs."""
    try:
        idx = sys.argv.index(flag_name)
        if idx + 1 < len(sys.argv):
            return sys.argv[idx + 1]
    except ValueError:
        pass
    return default


def run_backtest():
    # Imported here: legacy backtest modules stay off the startup import path.
    from src.backtest.engine import PortfolioBacktester
    from src.processors.setup_scorer import SOXLSetupScorer

    period = _parse_flag("--period", "2y")
    min_grade = _parse_flag("--min-grade", "A+")
    print(f"\n📊 BACKTEST MODE - Testing {min_grade}+ grade strategy on {period} of data")
    print("This will take 5-10 minutes...\n")
    
    fetcher = YahooDataFetcher()
    indicators = IndicatorEngine()
    scorer = SOXLSetupScorer()
    
    backtester = PortfolioBacktester(SOXL_TOP_10, period=period, min_grade=min_grade)
    all_trades, metrics = backtester.run(fetcher, indicators, scorer)
    
    # Output JSON summary
    if metrics:
        summary = {
            "run_at": datetime.now().isoformat(),
            "period": period,
            "min_grade": min_grade,
            "tickers": SOXL_TOP_10,
            "metrics": metrics,
            "trades_count": len(all_trades),
        }
        summary_path = os.path.join(
            os.path.dirname(__file__), "reports",
            f"backtest_summary_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        )
        os.makedirs(os.path.dirname(summary_path), exist_ok=True)
        with open(summary_path, "w") as f:
            json.dump(summary, f, indent=2, default=str)
        print(f"\n📄 JSON summary saved: {summary_path}")
    if metrics.get("run_status") != "complete":
        raise SystemExit(1)


def run_strategy_inventory_cmd():
    """Print the machine-readable implemented-strategy inventory."""
    from src.backtest.strategy_inventory import build_strategy_inventory

    print(json.dumps(build_strategy_inventory(), indent=2))


def run_futures_data_audit_cmd():
    """Audit ES/NQ local data and authorized provider access without substitutes."""
    from dotenv import load_dotenv
    from src.backtest.futures_data_audit import audit_futures_data

    load_dotenv(Path(__file__).resolve().parent / ".env")
    result = audit_futures_data(probe_provider="--probe" in sys.argv)
    print(json.dumps(result, indent=2))
    if result["decision"] != "DATA_ADMITTED":
        raise SystemExit(2)


def run_orb_fvg_spec_cmd():
    """Print the frozen deterministic ES/NQ ORB+FVG baseline."""
    from src.backtest.orb_fvg_spec import build_orb_fvg_spec

    print(json.dumps(build_orb_fvg_spec(), indent=2))


def run_futures_acquire_cmd():
    """Acquire exact-contract ES/NQ minute history from Massive without fallback."""
    from datetime import date as _date
    from dotenv import load_dotenv
    from src.backtest.futures_acquisition import acquire_dataset, DEFAULT_END, DEFAULT_START

    load_dotenv(Path(__file__).resolve().parent / ".env")
    key = os.getenv("MASSIVE_API_KEY") or os.getenv("POLYGON_API_KEY") or ""
    start = _date.fromisoformat(_parse_flag("--start", DEFAULT_START.isoformat()))
    end = _date.fromisoformat(_parse_flag("--end", DEFAULT_END.isoformat()))
    result = acquire_dataset(key, start=start, end=end)
    print(json.dumps(result, indent=2))


def run_futures_admission_cmd():
    """Validate the immutable ES/NQ dataset and write explicit exclusions."""
    from src.backtest.futures_admission import run_dataset_admission

    default = Path(__file__).resolve().parent / "data/futures/massive/manifests/dataset_2025-03-17_2026-10-23.json"
    result = run_dataset_admission(Path(_parse_flag("--manifest", str(default))))
    print(json.dumps(result, indent=2))
    if not result["backtest_permitted"]:
        raise SystemExit(2)


def run_futures_orb_baseline_cmd():
    """Run the frozen ORB+FVG baseline only after dataset admission."""
    from src.backtest.futures_orb_backtest import run_baseline

    admission = Path(__file__).resolve().parent / "reports/futures/futures_dataset_admission.json"
    if not admission.exists() or not json.loads(admission.read_text(encoding="utf-8")).get("backtest_permitted"):
        raise RuntimeError("Futures dataset is not admitted")
    result = run_baseline()
    print(json.dumps(result, indent=2))


def run_futures_zero_trade_diagnostics_cmd():
    """Explain the frozen baseline funnel without changing its rules."""
    from src.backtest.futures_zero_trade_diagnostics import run_zero_trade_diagnostics

    result = run_zero_trade_diagnostics()
    print(json.dumps(result, indent=2))


def run_train():
    """Train the legacy research model and register it as a candidate only."""
    from src.ml import model_registry
    from src.ml.predictor import MLPredictor

    model_type = _parse_flag("--model", "random_forest")
    if model_type != "random_forest":
        print(f"❌ Only random_forest is supported. Got: {model_type}")
        return
    
    print("\n🤖 TRAIN MODE - Training Random Forest research candidates per ticker")
    print("Candidate-only: this command cannot change the production model pointer.")
    print("This will take a few minutes...\n")
    
    fetcher = YahooDataFetcher()
    predictor = MLPredictor()
    ticker_data = {}
    
    for ticker in SOXL_HOLDINGS:
        try:
            print(f"   📥 Fetching {ticker}...")
            df = fetcher.get_data(ticker, "2y", "1d")
            if not df.empty and len(df) >= 100:
                ticker_data[ticker] = df
        except Exception as e:
            print(f"   ⚠️  Failed to fetch {ticker}: {e}")
        time.sleep(0.5)
    
    if not ticker_data:
        print("❌ No data available for training")
        return
    
    # Train
    for ticker, df in ticker_data.items():
        try:
            predictor.train(ticker, df)
        except Exception as e:
            print(f"   ⚠️  Training failed for {ticker}: {e}")
    
    # Save with timestamp
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    model_path = os.path.join(os.path.dirname(__file__), "models", f"rf_{timestamp}.pkl")
    predictor.save(model_path)
    
    # Evaluate 30-day out-of-sample Sharpe
    print("\n   📊 Evaluating 30-day out-of-sample performance...")
    eval_metrics = predictor.evaluate_30day_sharpe(ticker_data)
    print(f"   Sharpe: {eval_metrics['sharpe']} | Accuracy: {eval_metrics['accuracy']} | Simulated trades: {eval_metrics['trades_simulated']}")
    
    # Candidate registration is intentionally separate from production state.
    candidate = model_registry.register_candidate(
        model_path,
        eval_metrics,
        source="main.py train",
    )
    print(
        "   📊 Candidate registered (automatic promotion disabled): "
        f"{candidate['filename']}"
    )
    return candidate


def run_universe_scan(universe: str | None = None):
    """Unified universe scan: etfs | tradovate | ninjatrader | futures"""
    from src.scanners import get_scanner, UNIVERSE_CHOICES

    if universe is None:
        universe = sys.argv[2].lower() if len(sys.argv) > 2 else "etfs"

    if universe not in UNIVERSE_CHOICES:
        print(f"Unknown universe: {universe}")
        print(f"Choose: {', '.join(UNIVERSE_CHOICES)}")
        return

    print(f"\n📊 UNIVERSE SCAN — {universe.upper()}")
    get_scanner(universe).run()


def _parse_tickers_flag() -> list:
    tickers = []
    if "--tickers" in sys.argv:
        idx = sys.argv.index("--tickers")
        for arg in sys.argv[idx + 1 :]:
            if arg.startswith("-"):
                break
            tickers.append(arg.upper())
    return tickers


def _parse_verbose_flag() -> bool:
    return "--verbose" in sys.argv or "-v" in sys.argv


def run_scan_universe():
    """Phase 16 — scan one opportunity universe with category tabs."""
    from configs.opportunity_universes import OPPORTUNITY_UNIVERSE_KEYS
    from src.app.opportunity_scan import scan_opportunity_universe

    if len(sys.argv) < 3:
        print(
            "Usage: python main.py scan-universe <universe> "
            "[--tickers T1 T2 ...] [--verbose] [--no-news]"
        )
        print(f"Universes: {', '.join(OPPORTUNITY_UNIVERSE_KEYS)}")
        return

    universe_key = sys.argv[2].lower()
    custom_tickers = _parse_tickers_flag() or None
    scan_opportunity_universe(
        universe_key,
        custom_tickers=custom_tickers,
        verbose_console=_parse_verbose_flag(),
        skip_news=_parse_no_news_flag(),
        fast_mode=_parse_fast_flag(),
    )


def run_scan_all_universes():
    """Phase 16 — scan all predefined opportunity universes."""
    from src.app.opportunity_scan import scan_all_opportunity_universes

    scan_all_opportunity_universes(verbose_console=_parse_verbose_flag())


def _parse_limit_flag(default: Optional[int] = None) -> Optional[int]:
    for i, arg in enumerate(sys.argv):
        if arg == "--limit" and i + 1 < len(sys.argv):
            try:
                return max(1, int(sys.argv[i + 1]))
            except ValueError:
                return default
    return default


def _parse_path_flag() -> Optional[str]:
    for i, arg in enumerate(sys.argv):
        if arg == "--path" and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def run_sync_research_board():
    """Phase NS1 — sync Research Board CSV to Notion (explicit; not auto on scan)."""
    from src.integrations.notion_research_board_sync import (
        NotionSyncConfigError,
        find_latest_research_board_csv,
        format_sync_console,
        sync_research_board_csv,
    )

    dry_run = "--dry-run" in sys.argv
    dedupe_ticker = "--dedupe-ticker" in sys.argv
    only_active = "--only-active" in sys.argv
    limit = _parse_limit_flag()
    path_arg = _parse_path_flag()

    if "--latest" in sys.argv:
        csv_path = find_latest_research_board_csv()
        if not csv_path:
            print("❌ No reports/research_board_export_*.csv found. Run export-research-board --latest first.")
            return
    elif path_arg:
        csv_path = path_arg
    else:
        print("Usage: python main.py sync-research-board --latest [--dry-run] [--limit N]")
        print("       python main.py sync-research-board --path reports/research_board_export_*.csv")
        return

    try:
        result = sync_research_board_csv(
            csv_path,
            dry_run=dry_run,
            limit=limit,
            dedupe_ticker=dedupe_ticker,
            only_active=only_active,
        )
        from src.integrations.notion_sync_status import write_notion_sync_log

        write_notion_sync_log(result.to_dict())
        print(format_sync_console(result))
        if result.failed and not dry_run:
            print("❌ Sync completed with errors.")
        elif dry_run:
            print("✅ Dry run complete — no Notion pages created.")
        else:
            print("✅ Notion sync complete.")
    except NotionSyncConfigError as exc:
        print(f"❌ {exc}")
    except FileNotFoundError as exc:
        print(f"❌ {exc}")
    except Exception as exc:
        from src.integrations.notion_sync_schema import NotionSchemaValidationError

        if isinstance(exc, NotionSchemaValidationError):
            print(f"❌ {exc}")
        else:
            print(f"❌ Notion sync failed: {exc}")


def run_validate_notion_sync_schema():
    """Validate Notion database schema against locked Research Board sync spec."""
    from pathlib import Path

    from src.integrations.notion_research_board_sync import NotionSyncConfigError
    from src.integrations.notion_sync_schema import (
        format_notion_views_console,
        format_schema_audit_console,
        format_schema_validation_console,
        validate_notion_sync_schema,
    )

    path_arg = _parse_path_flag()
    csv_path = Path(path_arg) if path_arg else None
    try:
        result = validate_notion_sync_schema(csv_path=csv_path)
        print(format_schema_validation_console(result, action="validate"))
        if "--audit" in sys.argv:
            print(format_schema_audit_console(result))
        if "--show-views" in sys.argv:
            print(format_notion_views_console())
        if result.valid:
            print("✅ Schema validation passed — live sync allowed.")
        else:
            print("❌ Schema validation failed — live sync blocked.")
            sys.exit(1)
    except NotionSyncConfigError as exc:
        print(f"❌ {exc}")
        sys.exit(1)


def run_repair_notion_sync_schema():
    """Add missing properties to existing Notion sync database (no duplicate DB)."""
    from src.integrations.notion_research_board_sync import NotionSyncConfigError
    from src.integrations.notion_sync_schema import (
        format_notion_views_console,
        format_schema_validation_console,
        repair_notion_sync_schema,
    )

    try:
        result = repair_notion_sync_schema()
        print(format_schema_validation_console(result, action="repair"))
        if "--show-views" in sys.argv:
            print(format_notion_views_console())
        if result.valid:
            print("✅ Schema repair complete — validation passed.")
        else:
            print("❌ Schema still invalid after repair — check wrong-type properties manually.")
            sys.exit(1)
    except NotionSyncConfigError as exc:
        print(f"❌ {exc}")
        sys.exit(1)


def run_import_watchlist_csv():
    from src.app.mac_integration_cli import run_import_watchlist_csv_cmd

    run_import_watchlist_csv_cmd()


def run_mac_workflow_status():
    from src.app.mac_integration_cli import run_mac_workflow_status_cmd

    run_mac_workflow_status_cmd()


def run_export_research_board():
    """Phase L4 — export flat Research Board CSV from latest scan watchlist."""
    from src.opportunity.research_board_export import export_research_board_from_latest_watchlist

    if "--latest" not in sys.argv:
        print("Usage: python main.py export-research-board --latest")
        print("  Exports reports/research_board_export_YYYYMMDD_HHMMSS.csv")
        print("  from the newest outputs/opportunity_watchlist_*.json")
        return
    try:
        csv_path, source, json_path = export_research_board_from_latest_watchlist()
        print(f"✅ Research Board CSV: {csv_path}")
        print(f"✅ Research Board JSON: {json_path}")
        print(f"   Source watchlist: {source}")
        from pathlib import Path

        from src.integrations.notion_pipeline_audit import (
            format_pipeline_audit_console,
            run_notion_pipeline_audit,
        )

        audit = run_notion_pipeline_audit(Path(csv_path))
        print(format_pipeline_audit_console(audit))
        if not audit.passed:
            print("❌ Notion pipeline audit FAILED — fix gaps before sync.")
            sys.exit(1)
    except FileNotFoundError as exc:
        print(f"❌ {exc}")
    except Exception as exc:
        print(f"❌ Export failed: {exc}")


def run_workflow():
    """Phase S1 — print short daily research command list."""
    print(
        """
DAILY RESEARCH WORKFLOW (commands)
=================================
  python3 main.py help
  python3 main.py daily [--tickers AMD NVDA PLTR] [--no-notion]
  python3 main.py system-check [--quick]
  python3 main.py doctor
  python3 main.py scan-universe custom --tickers TICKER [--no-news] [--fast]
  python3 main.py scan-universe pltr_drivers [--no-news] [--fast]
  python3 main.py export-research-board --latest
  python3 main.py sync-research-board --latest --dry-run --dedupe-ticker
  python3 main.py research-session --latest
  python3 main.py run-research-pipeline --tickers AMD NVDA PLTR --fast
  python3 main.py analyst-audit --latest
  python3 main.py source-handles --latest
  python3 main.py sync-ticker-research-pages --latest --dry-run
  python3 main.py pltr-context
  python3 main.py what-changed
  python3 main.py deep-dive PLTR
  python3 main.py compare-universes custom pltr_drivers
  python3 main.py dashboard-data --latest
  python3 main.py learning-review
  python3 main.py final-roadmap
  python3 main.py import-quartr-notes path/to/quartr_notes.csv

Full guide: docs/daily_research_workflow.md
"""
    )


def run_project_status_cmd():
    """Phase S2 / V1E — project snapshot."""
    from src.app.project_status import run_project_status

    run_tests = "--full" in sys.argv
    run_project_status(run_tests=run_tests)


def run_v1_report():
    """Phase V1G — write V1 research-ready validation report."""
    from src.app.v1_validation_report import write_v1_research_ready_report

    run_tests = "--full" in sys.argv
    paths = write_v1_research_ready_report(run_tests=run_tests)
    print(f"✅ V1 report: {paths['markdown_path']}")
    print(f"✅ V1 JSON:   {paths['json_path']}")


def _parse_no_news_flag() -> bool:
    return "--no-news" in sys.argv


def _parse_fast_flag() -> bool:
    return "--fast" in sys.argv


def run_doctor():
    """Phase A — local environment and dependency check."""
    from src.app.doctor import format_doctor_console, run_doctor as _run

    report = _run()
    print(format_doctor_console(report))
    if report.get("overall_status") == "FAIL":
        sys.exit(1)


def run_research_session():
    """Phase D — human-readable research session report from latest watchlist."""
    from src.app.research_session import write_research_session_report

    if "--latest" not in sys.argv:
        print("Usage: python main.py research-session --latest")
        return
    try:
        md_path, json_path, payload = write_research_session_report()
        if payload.get("error"):
            print(f"❌ {payload['error']}")
            return
        print(f"✅ Research session report: {md_path}")
        print(f"✅ Research session JSON: {json_path}")
    except Exception as exc:
        print(f"❌ Research session failed: {exc}")


def run_log_outcome():
    """Phase I — log manual research outcome for learning loop."""
    from src.learning.outcome_tracker import create_followup_skeleton, log_outcome

    if "--skeleton" in sys.argv:
        paths = create_followup_skeleton()
        print(f"✅ Created {len(paths)} outcome skeleton(s) in logs/outcomes/")
        return
    args = [a for a in sys.argv[2:] if not a.startswith("-")]
    if len(args) < 2:
        print('Usage: python main.py log-outcome TICKER "what happened"')
        print("       python main.py log-outcome --skeleton")
        return
    path = log_outcome(ticker=args[0], what_happened=" ".join(args[1:]))
    print(f"✅ Outcome logged: {path}")


def run_outcome_summary():
    """Phase I — summarize logged research outcomes."""
    from src.learning.outcome_tracker import build_outcome_summary, format_outcome_summary_console

    summary = build_outcome_summary()
    print(format_outcome_summary_console(summary))


def run_v2_report():
    """Phase J — V2 upgrade validation report."""
    from src.app.v2_validation_report import write_v2_upgrade_report

    run_tests = "--full" in sys.argv
    paths = write_v2_upgrade_report(run_tests=run_tests)
    print(f"✅ V2 report: {paths['markdown_path']}")
    print(f"✅ V2 JSON:   {paths['json_path']}")


def run_compare_universes():
    """Phase V3A — compare opportunity universes."""
    from src.app.universe_comparison import compare_universes, format_compare_console

    keys = [a.lower() for a in sys.argv[2:] if not a.startswith("-")]
    if len(keys) < 2:
        print("Usage: python main.py compare-universes UNIVERSE1 UNIVERSE2 [...]")
        print("Example: python main.py compare-universes custom pltr_drivers")
        return
    payload = compare_universes(keys)
    print(format_compare_console(payload))


def run_deep_dive():
    """Phase V3B — single-ticker deep dive report."""
    from src.app.deep_dive import write_deep_dive_report

    ticker = next((a for a in sys.argv[2:] if not a.startswith("-")), None)
    if not ticker:
        print("Usage: python main.py deep-dive TICKER")
        return
    md, js, payload = write_deep_dive_report(ticker)
    if payload.get("error"):
        print(f"❌ {payload['error']}")
        print(f"   {payload.get('suggested_command')}")
        return
    print(f"✅ Deep dive report: {md}")
    print(f"✅ Deep dive JSON: {js}")


def run_pltr_context():
    """Phase V3C — PLTR vs driver universe context."""
    from src.app.pltr_context import build_pltr_context_payload, format_pltr_context_console

    print(format_pltr_context_console(build_pltr_context_payload()))


def run_what_changed():
    """Phase V3D — compare latest watchlist to previous."""
    from src.app.change_detection import detect_changes, format_what_changed_console

    print(format_what_changed_console(detect_changes()))


def run_notion_debug():
    """Low-level Notion resource resolution debug (no secrets)."""
    from src.integrations.notion_debug import build_notion_debug_report, format_notion_debug_console

    print(format_notion_debug_console(build_notion_debug_report()))


def _parse_notion_page_id_arg() -> str:
    page_id = _parse_flag("--page-id", "")
    if not page_id and len(sys.argv) > 2 and not sys.argv[2].startswith("-"):
        page_id = sys.argv[2]
    return page_id


def run_notion_peek_page():
    """Read-only peek at a Notion page (alias for notion-inspect-page)."""
    run_notion_inspect_page()


def run_notion_inspect_page():
    """Read-only inspect a Notion page (title, parent, archived, block histogram)."""
    from src.integrations.notion_dashboard_organizer import (
        format_notion_page_inspect_console,
        inspect_notion_page,
    )

    page_id = _parse_notion_page_id_arg()
    if not page_id:
        print("Usage: python3 main.py notion-inspect-page <page_id>")
        print("   or: python3 main.py notion-inspect-page --page-id <page_id>")
        return
    print(format_notion_page_inspect_console(inspect_notion_page(page_id)))


def run_analyst_audit():
    """EXEC1A — audit analyst desk outputs on latest Research Board JSON."""
    from pathlib import Path

    from src.analyst.analyst_execution_audit import (
        format_audit_console,
        run_analyst_execution_audit,
        write_analyst_execution_audit,
    )

    path_arg = _parse_path_flag()
    try:
        if "--latest" in sys.argv or not path_arg:
            md_path, json_path, result = write_analyst_execution_audit()
            print(format_audit_console(result))
            print(f"✅ Analyst audit MD: {md_path}")
            print(f"✅ Analyst audit JSON: {json_path}")
            if result.analyst_pipeline_status == "FAIL":
                print("❌ Analyst pipeline audit FAILED.")
                sys.exit(1)
            elif result.analyst_pipeline_status == "WARNING":
                print("⚠️  Analyst pipeline audit WARNING — review before Notion sync.")
            else:
                print("✅ Analyst pipeline audit PASSED.")
        else:
            result = run_analyst_execution_audit(json_path=Path(path_arg))
            print(format_audit_console(result))
    except FileNotFoundError as exc:
        print(f"❌ {exc}")


def run_verify_fundamentals_logic():
    """VERIFY1A — fundamentals logic audit."""
    from src.verification.fundamentals_logic_verification import (
        format_fundamentals_verification_console,
        run_fundamentals_logic_verification,
    )

    ticker = _parse_ticker_arg()
    latest = "--latest" in sys.argv or (not ticker)
    if not ticker and not latest:
        print("Usage: python3 main.py verify-fundamentals-logic --ticker AMD")
        print("       python3 main.py verify-fundamentals-logic --latest")
        return
    payload = run_fundamentals_logic_verification(ticker=ticker, latest=latest)
    print(format_fundamentals_verification_console(payload))
    if payload.get("verdict") == "FAIL":
        sys.exit(1)


def run_verify_technical_logic():
    """VERIFY1B — technical logic audit."""
    from src.verification.technical_logic_verification import (
        format_technical_verification_console,
        run_technical_logic_verification,
    )

    ticker = _parse_ticker_arg()
    latest = "--latest" in sys.argv or (not ticker)
    if not ticker and not latest:
        print("Usage: python3 main.py verify-technical-logic --ticker AMD")
        print("       python3 main.py verify-technical-logic --latest")
        return
    payload = run_technical_logic_verification(ticker=ticker, latest=latest)
    print(format_technical_verification_console(payload))
    if payload.get("verdict") == "FAIL":
        sys.exit(1)


def run_verify_pattern_logic():
    """VERIFY1C — pattern logic audit."""
    from src.verification.pattern_logic_verification import (
        format_pattern_verification_console,
        run_pattern_logic_verification,
    )

    ticker = _parse_ticker_arg()
    latest = "--latest" in sys.argv or (not ticker)
    if not ticker and not latest:
        print("Usage: python3 main.py verify-pattern-logic --ticker AMD")
        print("       python3 main.py verify-pattern-logic --latest")
        return
    payload = run_pattern_logic_verification(ticker=ticker, latest=latest)
    print(format_pattern_verification_console(payload))
    if payload.get("verdict") == "FAIL":
        sys.exit(1)


def run_evidence_report():
    """VERIFY1E — per-ticker evidence report."""
    from src.verification.evidence_report import format_evidence_report_console, run_evidence_report

    ticker = _parse_ticker_arg()
    latest = "--latest" in sys.argv
    top = _parse_limit_flag()
    if not ticker and not latest:
        print("Usage: python3 main.py evidence-report --ticker AMD")
        print("       python3 main.py evidence-report --latest --top 5")
        return
    payload = run_evidence_report(ticker=ticker, latest=latest, top=top)
    print(format_evidence_report_console(payload))


def run_verify_analyst_engine():
    """VERIFY1H — full analyst engine verification."""
    from src.verification.analyst_engine_verification import (
        format_analyst_engine_console,
        run_analyst_engine_verification,
    )

    if "--latest" not in sys.argv:
        print("Usage: python3 main.py verify-analyst-engine --latest")
        return
    payload = run_analyst_engine_verification(latest=True)
    print(format_analyst_engine_console(payload))
    if payload.get("ANALYST_ENGINE_VERIFIED") != "YES":
        sys.exit(1)


def run_source_health_check_cmd():
    """DATAEDGE1 — source health check."""
    from src.data.source_health_check import (
        format_source_health_console,
        run_source_health_check,
        write_source_health_check,
    )

    payload = run_source_health_check()
    paths = write_source_health_check(payload)
    payload["report_paths"] = paths
    print(format_source_health_console(payload))
    print(f"✅ Report: {paths['markdown']}")


def run_data_coverage_audit_cmd():
    """DATAEDGE1 — data coverage audit."""
    from src.data.data_coverage_audit import (
        format_data_coverage_console,
        run_data_coverage_audit,
        write_data_coverage_audit,
    )

    ticker = _parse_ticker_arg()
    latest = "--latest" in sys.argv or (not ticker)
    top = _parse_limit_flag()
    payload = run_data_coverage_audit(ticker=ticker, latest=latest, top=top)
    paths = write_data_coverage_audit(payload)
    payload["report_paths"] = paths
    print(format_data_coverage_console(payload))
    print(f"✅ Report: {paths['markdown']}")


def run_fetch_gap_plan_cmd():
    """DATAEDGE1 — fetch gap plan."""
    from src.data.fetch_gap_planner import format_fetch_gap_console, run_fetch_gap_plan, write_fetch_gap_plan

    ticker = _parse_ticker_arg()
    latest = "--latest" in sys.argv or (not ticker)
    top = _parse_limit_flag()
    payload = run_fetch_gap_plan(ticker=ticker, latest=latest, top=top)
    paths = write_fetch_gap_plan(payload)
    payload["report_paths"] = paths
    print(format_fetch_gap_console(payload))
    print(f"✅ Report: {paths['markdown']}")


def run_multi_source_check_cmd():
    """DATAEDGE1 — multi-source check."""
    from datetime import datetime, timezone

    from src.data.multi_source_fetcher import multi_source_check_ticker, refresh_multi_source_data_safe
    from src.verification.common import resolve_records, write_verification_artifacts

    if "--safe" in sys.argv and "--tickers" in sys.argv:
        idx = sys.argv.index("--tickers")
        tickers = [a.upper() for a in sys.argv[idx + 1 :] if not a.startswith("-")]
        payload = refresh_multi_source_data_safe(tickers)
    else:
        ticker = _parse_ticker_arg()
        latest = "--latest" in sys.argv
        top = _parse_limit_flag()
        records, source = resolve_records(ticker=ticker, latest=latest, top=top)
        checks = [multi_source_check_ticker(str(r.get("ticker") or ""), refresh=False) for r in records]
        payload = {
            "title": "Multi-Source Check (DATAEDGE1)",
            "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            "source_path": source,
            "checks": checks,
        }
    md, js = write_verification_artifacts("multi_source_check", payload)
    print(f"Checked {len(payload.get('checks') or payload.get('tickers') or [])} ticker(s)")
    print(f"✅ Report: {md}")


def run_source_agreement_report_cmd():
    """DATAEDGE1 — source agreement report."""
    from datetime import datetime, timezone

    from src.data.source_agreement import agreement_from_record
    from src.verification.common import resolve_records, write_verification_artifacts

    records, source = resolve_records(latest=True)
    rows = [agreement_from_record(r) for r in records]
    payload = {
        "title": "Source Agreement Report (DATAEDGE1)",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "source_path": source,
        "tickers": rows,
        "summary": f"{sum(1 for r in rows if r.get('source_agreement_status') == 'Conflict')} conflicts",
    }
    md, js = write_verification_artifacts("source_agreement_report", payload)
    print(payload["summary"])
    print(f"✅ Report: {md}")


def run_refresh_multi_source_data_cmd():
    """DATAEDGE1 — safe refresh multi-source data."""
    from src.data.multi_source_fetcher import refresh_multi_source_data_safe

    tickers = _parse_tickers_flag() or ["AMD"]
    payload = refresh_multi_source_data_safe(tickers)
    print(f"Refreshed {payload.get('refreshed', 0)} ticker(s) — safe mode")


def _datafill_tickers(default=None):
    return _parse_tickers_flag() or default or ["AMD", "NVDA", "PLTR"]


def _datafill_safe_flag():
    return "--safe" in sys.argv or True


def run_datafill_baseline_cmd():
    """DATAFILL1 — capture baseline before enrichment."""
    from src.data.datafill.baseline import capture_datafill_baseline

    payload = capture_datafill_baseline()
    print(f"DATAFILL1 baseline | DATA EDGE: {payload.get('data_edge_verdict')}")
    print(f"✅ Report: {payload.get('report_paths', {}).get('markdown')}")


def run_refresh_prices_cmd():
    """DATAFILL1 — refresh price corroboration."""
    from src.data.datafill.refresh_prices import refresh_prices, write_price_corroboration_report

    tickers = _datafill_tickers()
    payload = refresh_prices(tickers, safe=_datafill_safe_flag())
    paths = write_price_corroboration_report(payload)
    print(payload.get("summary"))
    print(f"✅ Report: {paths['markdown']}")


def run_refresh_market_context_cmd():
    """DATAFILL1 — refresh SPY/QQQ/VIX/sector context."""
    from src.data.datafill.refresh_market_context import refresh_market_context, write_market_context_report

    payload = refresh_market_context(safe=_datafill_safe_flag())
    paths = write_market_context_report(payload)
    print(f"SPY={payload.get('spy_trend')} QQQ={payload.get('qqq_trend')} VIX={payload.get('vix_regime')}")
    print(f"✅ Report: {paths['markdown']}")


def run_market_context_report_cmd():
    """FIX-READINESS1 — report from cached market context (refresh if missing)."""
    from src.data.datafill.refresh_market_context import (
        load_market_context_cache,
        refresh_market_context,
        write_market_context_report,
    )
    from src.research.market_context_panel import build_market_context_panel

    cached = load_market_context_cache()
    if not cached:
        print("⚠️  No market context cache — running refresh-market-context --safe")
        cached = refresh_market_context(safe=_datafill_safe_flag())
    panel = build_market_context_panel(cached)
    paths = write_market_context_report({**cached, "dashboard_panel": panel})
    print(f"SPY={panel.get('spy_trend')} QQQ={panel.get('qqq_trend')} — {panel.get('overall_status')}")
    if panel.get("next_command"):
        print(f"   Next: {panel['next_command']}")
    print(f"✅ Report: {paths['markdown']}")


def run_market_pulse_cmd():
    from src.app.market_pulse_cli import run_market_pulse_cmd as _run, write_phase13_report

    _run()
    if "--save" in sys.argv:
        paths = write_phase13_report()
        print(f"📄 Report: {paths.get('markdown')}")


def run_market_pulse_backtest_cmd():
    from src.app.market_pulse_cli import run_market_pulse_backtest_cmd as _run

    _run()


def run_market_movers_cmd():
    """ARCA — live benchmark quotes + rules-only macro context (JSON)."""
    import json

    from src.research.market_movers import fetch_market_movers

    force = "--force" in sys.argv or "--refresh" in sys.argv
    payload = fetch_market_movers(force_refresh=force)
    print(json.dumps(payload, indent=2, default=str))
    movers = payload.get("movers") or []
    ok = sum(1 for m in movers if m.get("freshness") == "ok")
    print(f"\n📊 Market movers: {ok}/{len(movers)} live · {payload.get('freshness')}")
    if payload.get("summary"):
        print(f"   Context: {payload['summary']}")


def run_diagnose_price_data_cmd():
    """FIX-READINESS1 — diagnose BAD_DATA root causes per ticker."""
    from src.research.diagnose_price_data import run_diagnose_price_data

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    latest = "--latest" in sys.argv or not tickers
    result = run_diagnose_price_data(tickers, latest=latest)
    print(result.get("summary"))
    for row in result.get("results") or []:
        mark = "❌" if row.get("data_status") == "BAD_DATA" else "⚠️" if row.get("data_status") == "WARNING" else "✅"
        print(f"  {mark} {row.get('ticker')}: {row.get('data_status')} — {', '.join(row.get('bad_data_reasons') or row.get('warnings') or [])[:80]}")
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_diagnose_backtest_coverage_cmd():
    """FIX-READINESS1 — explain backtest_INSUFFICIENT per ticker."""
    from src.research.diagnose_backtest_coverage import run_diagnose_backtest_coverage

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    latest = "--latest" in sys.argv or not tickers
    result = run_diagnose_backtest_coverage(tickers, latest=latest)
    print(result.get("summary"))
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_risk_plan_report_cmd():
    """RISKPLAN1-DEEP — batch risk plan summary report."""
    from src.research.risk_plan_report import format_risk_plan_report_console, run_risk_plan_report

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    latest = "--latest" in sys.argv or not tickers
    rebuild = "--rebuild" in sys.argv
    result = run_risk_plan_report(tickers, latest=latest, rebuild=rebuild)
    print(format_risk_plan_report_console(result))


def run_diagnose_risk_plan_cmd():
    """RISKPLAN1-DEEP — diagnose target/invalidation/R/R per ticker."""
    from src.research.diagnose_risk_plan import run_diagnose_risk_plan

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    latest = "--latest" in sys.argv or not tickers
    result = run_diagnose_risk_plan(tickers, latest=latest)
    print(result.get("summary"))
    for row in result.get("results") or []:
        mark = "✅" if row.get("selected_target") and row.get("selected_invalidation") else "⚠️"
        print(
            f"  {mark} {row.get('ticker')}: {row.get('risk_plan_type')} · "
            f"R/R {row.get('estimated_rr')} · {row.get('unavailable_reason') or 'ok'}"
        )
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_diagnose_options_chain_cmd():
    """OPTIONSCHAIN1 — diagnose options chain / manual checklist per ticker."""
    from src.research.diagnose_options_chain import run_diagnose_options_chain

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    latest = "--latest" in sys.argv or not tickers
    result = run_diagnose_options_chain(tickers, latest=latest)
    print(result.get("summary"))
    for row in result.get("results") or []:
        mark = "✅" if row.get("chain_available") else "⚠️"
        print(
            f"  {mark} {row.get('ticker')}: {row.get('options_data_status')} · "
            f"exp={row.get('expiration_count')} · {row.get('unavailable_reason') or 'ok'}"
        )
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_diagnose_promotion_path_cmd():
    """Top 5 promotion path — gates, blocks, and next steps per ticker."""
    from src.research.diagnose_promotion_path import run_diagnose_promotion_path

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    latest = "--latest" in sys.argv or not tickers
    result = run_diagnose_promotion_path(tickers, latest=latest)
    print(result.get("summary"))
    for row in result.get("results") or []:
        mark = "✅" if row.get("top5_qualified") else "⏳"
        blocks = ", ".join(row.get("top5_blocks") or []) or "none"
        print(f"  {mark} {row.get('ticker')}: blocks [{blocks}]")
        for step in (row.get("next_steps") or [])[:2]:
            print(f"      → {step}")
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_gate_explain_cmd():
    """Phase 12B — explain strategy gates per ticker (research-only)."""
    from src.app.phase12b_cli import run_gate_explain_cmd as _run

    _run(sys.argv[2:])


def run_strategy_calibration_cmd():
    """Phase 12B — compare strict/balanced/discovery profiles."""
    from src.app.phase12b_cli import run_strategy_calibration_cmd as _run

    _run(sys.argv[2:])


def run_strategy_gate_audit_cmd():
    """Phase 12B — audit documented strategy gate thresholds."""
    from src.app.phase12b_cli import run_strategy_gate_audit_cmd as _run

    _run(sys.argv[2:])


def run_sync_board_enrichment_cmd():
    """Merge cache enrichment + risk plans into research board JSON."""
    from src.research.sync_research_board import sync_research_board

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    skip_rp = "--no-risk-plans" in sys.argv
    rebuild_desks = "--rebuild-desks" in sys.argv
    result = sync_research_board(
        tickers,
        rebuild_risk_plans=not skip_rp,
        rebuild_desks=rebuild_desks,
    )
    if result.get("status") != "ok":
        print(f"❌ sync-board-enrichment: {result.get('error')}")
        return
    print(
        f"✅ Synced {result.get('tickers_synced')} tickers · "
        f"{result.get('with_rr')} with R/R → {result.get('board_path')}"
    )


def run_connect_research_cmd():
    """Connect all data sources, rescan with news, rebuild desks, export board."""
    from src.research.connect_research import audit_connections, run_connect_research

    if "--check" in sys.argv or "--audit" in sys.argv:
        audit = audit_connections()
        print("\nRESEARCH CONNECTION CHECKLIST")
        print("=" * 50)
        for item in audit.get("api_keys") or []:
            mark = "✅" if item.get("connected") else "❌"
            print(f"{mark} {item.get('label')} ({item.get('env')})")
        q = audit.get("quartr_manual") or {}
        tv = audit.get("tv_mirror1") or {}
        print(f"{'✅' if q.get('connected') else '⭕'} Quartr manual notes optional ({q.get('note_count', 0)} rows)")
        print(
            f"{'✅' if tv.get('connected') else '❌'} TV-MIRROR1 TradingView-equivalent "
            f"({tv.get('cache_files', 0)} cache files)"
        )
        print(f"{'✅' if audit.get('price_multi_source', {}).get('connected') else '❌'} Multi-source price")
        if audit.get("gaps_if_missing"):
            print("\nGaps until connected:")
            for g in audit["gaps_if_missing"]:
                print(f"  · {g}")
        print(f"\nMinimum research ready: {'yes' if audit.get('research_ready_minimum') else 'no'}")
        return

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    skip_news = "--skip-news" in sys.argv or "--no-news" in sys.argv
    skip_scan = "--skip-scan" in sys.argv
    fast = "--fast" in sys.argv or True
    result = run_connect_research(
        tickers,
        skip_news=skip_news,
        skip_scan=skip_scan,
        fast=fast,
    )
    print("\nCONNECT RESEARCH")
    print("=" * 50)
    for step in result.get("steps") or []:
        print(f"  {step.get('step')}: {step.get('status')}")
    if result.get("board_path"):
        print(f"\n✅ Board: {result.get('board_path')}")
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")
    print("\nNext:")
    for line in result.get("next_manual") or []:
        print(f"  · {line}")


def run_riskplan1_deep_report_cmd():
    """RISKPLAN1-DEEP — phase build report."""
    from src.app.riskplan1_deep_report import run_riskplan1_deep_build_report

    result = run_riskplan1_deep_build_report()
    print(f"RISKPLAN1-DEEP — {result.get('tickers_with_valid_plan')} tickers with valid plan")
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_readiness_report_cmd():
    """FIX-READINESS1 — research readiness scores."""
    from src.research.readiness_score import run_readiness_report

    result = run_readiness_report()
    print(f"Readiness: {result.get('readiness_label')} ({result.get('overall_readiness')})")
    print(f"  Top 5: {result.get('top5_count')} · Watchlist: {result.get('watchlist_count')} · Blocked: {result.get('blocked_count')}")
    for b in result.get("remaining_blockers") or []:
        print(f"  ⚠️  {b}")
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_fix_readiness_report_cmd():
    """FIX-READINESS1 — phase build report."""
    from src.app.fix_readiness_report import run_fix_readiness_build_report

    result = run_fix_readiness_build_report()
    print(f"FIX-READINESS1 — {result.get('readiness_label')} · dashboard usable: {result.get('dashboard_usable')}")
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_refresh_fundamentals_cmd():
    """DATAFILL1 — refresh normalized fundamentals."""
    from src.data.datafill.refresh_fundamentals import refresh_fundamentals, write_fundamentals_report

    tickers = _datafill_tickers()
    payload = refresh_fundamentals(tickers, safe=_datafill_safe_flag())
    paths = write_fundamentals_report(payload)
    print(payload.get("summary"))
    print(f"✅ Report: {paths['markdown']}")


def run_refresh_sec_filings_cmd():
    """DATAFILL1 — refresh SEC EDGAR filing summaries."""
    from src.data.sec_edgar_provider import run_refresh_sec_filings, write_sec_filings_report

    tickers = _datafill_tickers()
    payload = run_refresh_sec_filings(tickers, safe=_datafill_safe_flag())
    paths = write_sec_filings_report(payload)
    print(payload.get("summary"))
    if not payload.get("user_agent_configured"):
        print("⚠️  Set SEC_EDGAR_USER_AGENT — manual review required")
    print(f"✅ Report: {paths['markdown']}")


def run_refresh_catalysts_cmd():
    """DATAFILL1 — refresh earnings/catalyst cache."""
    from src.data.datafill.refresh_catalysts import refresh_catalysts, write_catalyst_report

    tickers = _datafill_tickers()
    payload = refresh_catalysts(tickers, safe=_datafill_safe_flag())
    paths = write_catalyst_report(payload)
    print(payload.get("summary"))
    print(f"✅ Report: {paths['markdown']}")


def run_refresh_earnings_history_cmd():
    """Refresh persistent quarterly earnings history for backtest and catalyst dates."""
    from src.data.earnings_history import refresh_earnings_history

    tickers = _datafill_tickers()
    force = "--force" in sys.argv
    payload = refresh_earnings_history(tickers, force=force)
    print(payload.get("summary"))
    for row in payload.get("tickers") or []:
        print(
            f"  · {row.get('ticker')}: past={row.get('past_events')} "
            f"last={row.get('last_earnings_date')} next={row.get('next_earnings_date')} "
            f"backtest_ready={row.get('backtest_ready')}"
        )
    print(f"✅ Cache: data/cache/earnings_history/")


def run_refresh_options_data_cmd():
    """DATAFILL1 — refresh options chain or manual checklist."""
    from src.data.datafill.refresh_options import refresh_options_data, write_options_report

    tickers = _datafill_tickers()
    payload = refresh_options_data(tickers, safe=_datafill_safe_flag())
    paths = write_options_report(payload)
    print(payload.get("summary"))
    print(f"✅ Report: {paths['markdown']}")


def run_refresh_pattern_backtests_cmd():
    """DATAFILL1 — refresh pattern/backtest coverage."""
    from src.data.datafill.refresh_pattern_backtests import refresh_pattern_backtests, write_pattern_backtest_report

    tickers = _datafill_tickers()
    payload = refresh_pattern_backtests(tickers, safe=_datafill_safe_flag())
    paths = write_pattern_backtest_report(payload)
    print(payload.get("summary"))
    print(f"✅ Report: {paths['markdown']}")


def run_datafill_run_cmd():
    """DATAFILL1 — unified data fill pipeline."""
    from src.data.datafill.run import run_datafill

    tickers = _parse_tickers_flag()
    payload = run_datafill(
        tickers=tickers,
        safe="--safe" in sys.argv or "--fast" in sys.argv,
        fast="--fast" in sys.argv,
        dry_run="--dry-run" in sys.argv,
        skip_options="--skip-options" in sys.argv,
        skip_sec="--skip-sec" in sys.argv,
        skip_news="--skip-news" in sys.argv,
    )
    print("\nDATAFILL1 RUN")
    print("=" * 50)
    print(payload.get("summary"))
    print(f"✅ Report: {payload.get('report_paths', {}).get('markdown')}")


def run_datafill_build_report_cmd():
    """DATAFILL1 — final build report."""
    from datetime import datetime, timezone
    from pathlib import Path
    import json
    import subprocess

    from src.data.datafill.baseline import capture_datafill_baseline
    from configs.data_source_capabilities import capability_summary

    test_result = "not_run"
    try:
        proc = subprocess.run(
            ["python3", "-m", "pytest", "tests/", "-q", "-k", "datafill or provider or legitimacy"],
            capture_output=True,
            text=True,
            timeout=120,
            cwd=str(Path(__file__).resolve().parent),
        )
        test_result = "PASS" if proc.returncode == 0 else f"FAIL: {proc.stdout[-400:]}"
    except Exception as exc:
        test_result = f"ERROR: {exc}"

    baseline = capture_datafill_baseline()
    payload = {
        "title": "DATAFILL1 Build Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "branch": "cursor/datafill1-real-data-coverage",
        "tests_result": test_result,
        "data_edge_verdict": baseline.get("data_edge_verdict"),
        "source_health": baseline.get("source_health_status"),
        "top_blocked_reasons": baseline.get("top_blocked_reasons"),
        "missing_fields_by_desk": baseline.get("missing_fields_by_desk"),
        "source_capabilities": capability_summary(),
        "top5_qualified": baseline.get("top5_qualified_count"),
        "top5_blocked": baseline.get("top5_blocked_count"),
        "next_commands": [
            "python main.py datafill-run --tickers AMD NVDA PLTR --safe --fast",
            "python main.py refresh-fundamentals --tickers AMD --safe",
            "python main.py refresh-sec-filings --tickers AMD --safe",
            "python main.py verify-data-edge --latest",
        ],
    }
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = Path(__file__).resolve().parent / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    js = reports / f"datafill1_build_report_{ts}.json"
    md = reports / f"datafill1_build_report_{ts}.md"
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    lines = [
        f"# {payload['title']}",
        "",
        f"**Branch:** {payload['branch']}",
        f"**Tests:** {payload['tests_result']}",
        f"**DATA EDGE:** {payload['data_edge_verdict']}",
        "",
        "## Next Commands",
    ]
    for c in payload["next_commands"]:
        lines.append(f"- `{c}`")
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"✅ Build report: {md}")


def run_verify_data_edge_cmd():
    """DATAEDGE1 — master data edge verification."""
    from src.data.data_edge_verification import format_verify_data_edge_console, run_verify_data_edge

    if "--latest" not in sys.argv:
        print("Usage: python3 main.py verify-data-edge --latest")
        return
    payload = run_verify_data_edge(latest=True)
    print(format_verify_data_edge_console(payload))


def run_dataedge_build_report_cmd():
    """DATAEDGE1 — final build report."""
    from datetime import datetime, timezone
    from pathlib import Path
    import json

    from src.data.data_edge_verification import run_verify_data_edge
    from src.data.source_health_check import run_source_health_check

    payload = {
        "title": "DATAEDGE1 Build Report",
        "generated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "branch": "cursor/dataedge1-multisource-evidence-engine",
        "dashboard_url": "http://localhost:8000/research",
        "daily_workflow": "python main.py full-cycle-run --tickers AMD NVDA PLTR --fast",
    }
    health = run_source_health_check()
    edge = run_verify_data_edge(latest=True)
    payload["source_health"] = health.get("overall_status")
    payload["data_edge_verified"] = edge.get("DATA_EDGE_VERIFIED")
    payload["sub_status"] = edge.get("sub_status")
    payload["files_changed"] = [
        "configs/analyst_data_requirements.py",
        "configs/source_registry.py",
        "src/data/corroborated_data.py",
        "src/data/source_agreement.py",
        "src/data/multi_source_fetcher.py",
        "src/data/source_health_check.py",
        "src/data/data_coverage_audit.py",
        "src/data/fetch_gap_planner.py",
        "src/data/data_edge_verification.py",
    ]
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    reports = Path(__file__).resolve().parent / "reports"
    reports.mkdir(exist_ok=True)
    js = reports / f"dataedge1_build_report_{ts}.json"
    md = reports / f"dataedge1_build_report_{ts}.md"
    js.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    md.write_text(
        f"# DATAEDGE1 Build Report\n\n**Verified:** {payload.get('data_edge_verified')}\n\n"
        f"**Dashboard:** {payload['dashboard_url']}\n\n"
        f"**Workflow:** `{payload['daily_workflow']}`\n",
        encoding="utf-8",
    )
    print(f"✅ Build report: {md}")


def run_research_pipeline():
    """EXEC1B — full research pipeline in controlled order."""
    from src.app.run_research_pipeline import format_pipeline_console, run_research_pipeline

    result = run_research_pipeline()
    print(format_pipeline_console(result))
    if result.get("pipeline_status") == "FAIL":
        sys.exit(1)


def run_source_handles():
    """EXEC1E — short handles for latest report files."""
    from src.reports.source_handles import build_source_handles, format_source_handles_console

    payload = build_source_handles()
    print(format_source_handles_console(payload))


def run_sync_ticker_research_pages():
    """EXEC1C — per-ticker Notion research dossier pages."""
    from pathlib import Path

    from src.integrations.notion_ticker_research_pages import (
        format_ticker_pages_console,
        sync_ticker_research_pages,
    )

    dry_run = "--dry-run" in sys.argv or "--sync" not in sys.argv
    limit = _parse_limit_flag()
    path_arg = _parse_path_flag()
    json_path = Path(path_arg) if path_arg else None

    if "--latest" not in sys.argv and not path_arg:
        print("Usage: python3 main.py sync-ticker-research-pages --latest [--dry-run] [--limit N]")
        print("       python3 main.py sync-ticker-research-pages --path reports/research_board_full_*.json")
        return

    result = sync_ticker_research_pages(json_path=json_path, dry_run=dry_run, limit=limit)
    print(format_ticker_pages_console(result))
    if any(r.errors for r in result.results):
        print("⚠️  Some ticker pages failed — check errors above.")
    elif dry_run:
        print("✅ Dry run complete — no Notion pages created.")
    else:
        print("✅ Ticker research pages sync complete.")


def run_analyst_execution_controller_report():
    """EXEC1F — verification report for analyst execution controller."""
    from src.app.analyst_execution_controller_report import write_controller_report

    skip_runs = "--no-runs" in sys.argv
    md_path, json_path, _ = write_controller_report(run_commands=not skip_runs)
    print(f"✅ Controller report MD: {md_path}")
    print(f"✅ Controller report JSON: {json_path}")


def _parse_top_flag(default: int = 5) -> int:
    if "--top" in sys.argv:
        idx = sys.argv.index("--top")
        if idx + 1 < len(sys.argv):
            try:
                return max(1, int(sys.argv[idx + 1]))
            except ValueError:
                pass
    return default


def run_rank_top_candidates():
    """PD1B — backtest-first Top N research candidate ranking."""
    from src.opportunity.backtest_first_ranker import rank_top_candidates_from_latest
    from src.pro_dashboard.top5_dashboard import format_top5_console

    top_n = _parse_top_flag(5)
    payload = rank_top_candidates_from_latest(top_n=top_n)
    payload["md_path"] = None
    print(format_top5_console(payload))
    if payload.get("no_candidates_message"):
        print(payload["no_candidates_message"])


def run_top5_dashboard():
    """PD1D — export Top 5 research candidates dashboard."""
    from src.pro_dashboard.top5_dashboard import format_top5_console, write_top5_dashboard

    top_n = _parse_top_flag(5)
    payload = write_top5_dashboard(top_n=top_n)
    print(format_top5_console(payload))
    print(f"✅ Top 5 JSON: {payload.get('json_path')}")
    print(f"✅ Top 5 MD: {payload.get('md_path')}")
    print(f"✅ Top 5 CSV: {payload.get('csv_path')}")


def run_earnings_runup_conditions_cmd():
    """EARNINGS-RUNUP2 — conditional earnings edge study."""
    from src.research.earnings_runup_study import (
        format_earnings_runup_conditions_console,
        load_latest_earnings_runup_study,
        run_earnings_runup_conditions_study,
    )

    ticker = (_parse_flag("--ticker") or "PLTR").upper()
    benchmark = (_parse_flag("--benchmark") or "QQQ").upper()
    base = load_latest_earnings_runup_study(ticker)
    payload = run_earnings_runup_conditions_study(
        ticker,
        benchmark=benchmark,
        base_study=base,
    )
    print(format_earnings_runup_conditions_console(payload))


def run_earnings_timing_cmd():
    """Print next earnings date, thesis window, and trade timing notes for a ticker."""
    from src.data.earnings_history.timing import format_earnings_timing_console

    ticker = (_parse_flag("--ticker") or (sys.argv[2] if len(sys.argv) > 2 else None) or "PLTR").upper()
    window_raw = _parse_flag("--window", "30")
    try:
        window = int(window_raw)
    except (TypeError, ValueError):
        window = 30
    print(format_earnings_timing_console(ticker, thesis_window_days=window))


def _chart_watch_timeframes() -> list:
    from configs.chart_watcher import DEFAULT_WATCH_TIMEFRAMES

    return _parse_list_flag("--timeframes", list(DEFAULT_WATCH_TIMEFRAMES)) or list(DEFAULT_WATCH_TIMEFRAMES)


def _chart_watch_tickers() -> list:
    from configs.chart_watcher import DEFAULT_WATCH_TICKERS

    if "--tickers" in sys.argv:
        return _parse_ticker_list_argv()
    ticker = _parse_flag("--ticker") or (sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith("-") else None)
    if ticker:
        return [str(ticker).upper()]
    return list(DEFAULT_WATCH_TICKERS)


def run_chart_watch_cmd():
    """CHART-WATCHER1 — multi-timeframe local chart monitoring."""
    from src.research.chart_watcher import (
        format_chart_watch_console,
        run_chart_watch_batch,
        run_chart_watch_for_ticker,
        write_chart_watch_reports,
    )

    tickers = _chart_watch_tickers()
    timeframes = _chart_watch_timeframes()
    safe = "--safe" in sys.argv
    refresh = "--force" in sys.argv or "--refresh" in sys.argv
    if len(tickers) == 1:
        state = run_chart_watch_for_ticker(tickers[0], timeframes, safe=safe, refresh=refresh)
        state["title"] = f"Chart Watch — {tickers[0]}"
        state["summary"] = f"1 ticker · {len(timeframes)} timeframes"
        paths = write_chart_watch_reports(state, multi=False)
        state["report_paths"] = paths
        payload = {"tickers": [{**state, "status": "ok"}], "summary": state["summary"], "report_paths": paths}
        from src.research.chart_watcher import _write_dashboard_cache

        _write_dashboard_cache(payload)
        print(format_chart_watch_console(payload))
    else:
        payload = run_chart_watch_batch(tickers, timeframes, safe=safe, refresh=refresh)
        print(format_chart_watch_console(payload))


def run_chart_events_cmd():
    """CHART-WATCHER1 — recent chart events for a ticker."""
    from src.research.chart_events import load_chart_events

    ticker = (_parse_flag("--ticker") or "PLTR").upper()
    events = load_chart_events(ticker, limit=30)
    print(f"\n📈 Chart Events — {ticker} ({len(events)} recent)")
    if not events:
        print(f"   No events on file. Run: python main.py chart-watch --ticker {ticker} --timeframes 45m 1D --safe")
        return
    for ev in events[:15]:
        print(
            f"   · [{ev.get('timeframe')}] {ev.get('event_type')} {ev.get('direction')} "
            f"@ {ev.get('price')} — {ev.get('evidence')[:80]}"
        )


def run_chart_patterns_cmd():
    """CHART-WATCHER1 — pattern candidates for a ticker/timeframe."""
    from src.research.chart_indicators import fetch_ohlcv_for_timeframe, load_indicators_cache
    from src.research.chart_patterns import detect_chart_patterns

    ticker = (_parse_flag("--ticker") or "PLTR").upper()
    tf = (_parse_flag("--timeframe") or "45m").strip()
    ind = load_indicators_cache(ticker, tf)
    df, _ = fetch_ohlcv_for_timeframe(ticker, tf, safe=True)
    patterns = detect_chart_patterns(df, ticker, tf, ind)
    print(f"\n📈 Chart Patterns — {ticker} {tf} ({len(patterns)} candidates)")
    if not patterns:
        print(f"   No pattern candidates. Run: python main.py chart-watch --ticker {ticker} --timeframes {tf} --safe")
        return
    for p in patterns:
        print(
            f"   · {p.get('pattern_name')} ({p.get('direction')}) conf={p.get('confidence')} "
            f"target={p.get('target_candidate')} inv={p.get('invalidation_candidate')}"
        )


def run_chart_indicators_cmd():
    """CHART-WATCHER1 — indicator snapshot for a ticker/timeframe."""
    from src.research.chart_indicators import fetch_ohlcv_for_timeframe, compute_chart_indicators, load_indicators_cache

    ticker = (_parse_flag("--ticker") or "PLTR").upper()
    tf = (_parse_flag("--timeframe") or "45m").strip()
    cached = load_indicators_cache(ticker, tf)
    if cached and "--refresh" not in sys.argv:
        ind = cached
    else:
        df, meta = fetch_ohlcv_for_timeframe(ticker, tf, safe="--safe" in sys.argv)
        ind = compute_chart_indicators(df, ticker, tf, fetch_meta=meta)
    print(f"\n📈 Chart Indicators — {ticker} {tf}")
    if ind.get("status") != "ok":
        print(f"   ⚠️  {ind.get('warnings')}")
        return
    ma = ind.get("moving_averages") or {}
    print(f"   Price: {ind.get('price')} · Trend: {(ind.get('trend') or {}).get('label')}")
    print(f"   EMA20: {ma.get('ema_20')} · EMA50: {ma.get('ema_50')} · EMA200: {ma.get('ema_200')}")
    print(f"   VWAP: {(ind.get('vwap') or {}).get('value')} · RSI: {(ind.get('momentum') or {}).get('rsi_14')}")
    print(f"   ATR: {(ind.get('volatility') or {}).get('atr_14')} · RelVol: {(ind.get('volume') or {}).get('relative_volume')}")


def run_chart_watch_loop_cmd():
    """CHART-WATCHER1 — safe polling chart watch loop (Ctrl+C to stop)."""
    from src.research.chart_watcher import run_chart_watch_loop

    tickers = _chart_watch_tickers()
    timeframes = _chart_watch_timeframes()
    interval_raw = _parse_flag("--interval", "300")
    try:
        interval = int(interval_raw)
    except (TypeError, ValueError):
        interval = 300
    max_iter_raw = _parse_flag("--max-iterations")
    max_iter = int(max_iter_raw) if max_iter_raw else None
    run_chart_watch_loop(tickers, timeframes, interval_sec=interval, safe="--safe" in sys.argv, max_iterations=max_iter)


def run_supervisor_status_cmd():
    """SUPERVISOR1 — ARCA operations supervisor status."""
    from src.supervisor.supervisor_state import format_supervisor_status_console, run_supervisor_status

    state = run_supervisor_status(persist=True)
    print(format_supervisor_status_console(state))


def run_supervisor_review_cmd():
    """SUPERVISOR1 — read latest reports and write supervisor review."""
    from src.supervisor.supervisor_review import format_supervisor_review_console, run_supervisor_review

    payload = run_supervisor_review(latest="--latest" in sys.argv or True)
    print(format_supervisor_review_console(payload))


def run_supervisor_plan_cmd():
    """SUPERVISOR1 — prioritized action plan."""
    from src.supervisor.supervisor_plan import format_supervisor_plan_console, run_supervisor_plan

    plan = run_supervisor_plan()
    print(format_supervisor_plan_console(plan))


def run_supervisor_queue_cmd():
    """SUPERVISOR1 — show action queue."""
    from src.supervisor.project_memory import load_action_queue
    from src.supervisor.supervisor_plan import format_supervisor_queue_console, run_supervisor_plan

    queue = load_action_queue()
    if queue.get("items"):
        plan = {"do_now": queue.get("items") or [], "do_next": []}
    else:
        plan = run_supervisor_plan()
    print(format_supervisor_queue_console(plan))


def run_supervisor_daily_cmd():
    """SUPERVISOR1 — safe daily ops pass (no auto full-cycle)."""
    from src.supervisor.supervisor_daily import format_supervisor_daily_console, run_supervisor_daily

    payload = run_supervisor_daily(safe="--safe" in sys.argv or True)
    print(format_supervisor_daily_console(payload))


def run_auto_improve_cmd():
    """AUTO-IMPROVE — autonomous data-health gap-fill loop (research-only)."""
    from src.supervisor.auto_improver import (
        create_stop_flag,
        format_improvement_cycle_console,
        run_daemon,
        run_improvement_once,
    )

    if "--stop" in sys.argv:
        create_stop_flag()
        print("🛑 Auto-improve daemon stop flag set (.stop_auto_improve)")
        return

    if "--daemon" in sys.argv:
        print("🚀 Starting auto-improve daemon (every 4h + daily 07:00)...")
        limit_raw = _parse_flag("--limit")
        limit = int(limit_raw) if limit_raw else None
        max_raw = _parse_flag("--max-actions", "20")
        run_daemon(
            universe=_terminal_universe_arg("custom_watchlist"),
            safe="--safe" in sys.argv or True,
            max_actions=int(max_raw or 20),
            limit=limit,
        )
        return

    dry_run = "--dry-run" in sys.argv
    safe = "--safe" in sys.argv or True
    universe = _terminal_universe_arg("custom_watchlist")
    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    limit_raw = _parse_flag("--limit")
    limit = int(limit_raw) if limit_raw else None
    max_actions = int(_parse_flag("--max-actions", "20") or 20)

    once_flag = "--once" in sys.argv or not any(
        a in sys.argv for a in ("--daemon", "--stop")
    )
    if not once_flag:
        print("Usage: python main.py auto-improve [--once | --daemon | --stop] [--safe] [--dry-run]")
        print("       [--universe NAME] [--tickers SYM ...] [--limit N] [--max-actions N]")
        return

    payload = run_improvement_once(
        universe=universe,
        tickers=tickers,
        limit=limit,
        safe=safe,
        max_actions=max_actions,
        dry_run=dry_run,
    )
    print(format_improvement_cycle_console(payload))


def run_ai_upgrade_scout_cmd():
    """SUPERVISOR1 — AI industry upgrade scout (Watch/Research default)."""
    from src.supervisor.ai_upgrade_scout import format_ai_upgrade_scout_console, run_ai_upgrade_scout

    topic = _parse_flag("--topic")
    payload = run_ai_upgrade_scout(topic=topic)
    print(format_ai_upgrade_scout_console(payload))


def run_continuous_improvement_cmd():
    """Run or inspect the engine-owned bounded improvement cycle."""
    from src.supervisor.continuous_improvement import improvement_status, run_continuous_improvement

    if "--status" in sys.argv:
        result = improvement_status()
    else:
        result = run_continuous_improvement(
            tickers=_parse_ticker_list_argv() if "--tickers" in sys.argv else None,
            universe=_terminal_universe_arg("custom_watchlist"),
            limit=int(_parse_flag("--limit")) if _parse_flag("--limit") else None,
            max_actions=int(_parse_flag("--max-actions", "6")),
            scout="--offline" not in sys.argv, repair="--check-only" not in sys.argv,
            provider_review="--offline" not in sys.argv,
        )
    print(json.dumps(result, indent=2, default=str))


def run_research_evals_cmd():
    """Replay offline contracts; a passing result is not a model promotion."""
    from src.ai.research_evals import run_contract_evals

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    result = run_contract_evals(tickers=tickers)
    print(f"🧪 Research contracts: {result['passed_count']}/{result['case_count']} — {result['status']}")
    print(result["scope"])
    if result["status"] != "pass":
        raise SystemExit(1)


def run_capability_watch_cmd():
    from src.supervisor.capability_watch import check_capabilities

    print(json.dumps(check_capabilities(force="--force" in sys.argv), indent=2))


def run_supervisor_proposals_cmd():
    """SUPERVISOR1 — list upgrade proposals."""
    from src.supervisor.upgrade_proposals import format_proposals_console, list_upgrade_proposals

    status = _parse_flag("--status")
    proposals = list_upgrade_proposals(status=status)
    print(format_proposals_console(proposals))


def run_supervisor_proposal_create_cmd():
    """SUPERVISOR1 — create upgrade proposal (does not implement)."""
    from src.supervisor.upgrade_proposals import create_upgrade_proposal, format_proposals_console

    title = _parse_flag("--title") or "Untitled upgrade proposal"
    category = _parse_flag("--category") or "general"
    problem = _parse_flag("--problem") or "Owner-defined improvement"
    proposal = create_upgrade_proposal(
        title=title,
        category=category,
        problem_solved=problem,
        current_system_pain=problem,
        suggested_solution=_parse_flag("--solution") or "TBD — research first",
        expected_benefit=_parse_flag("--benefit") or "TBD",
        recommendation=_parse_flag("--recommendation") or "Research",
    )
    print(format_proposals_console([proposal]))


def run_supervisor_proposal_approve_cmd():
    """SUPERVISOR1 — approve upgrade proposal for gated implementation."""
    from src.supervisor.upgrade_proposals import approve_proposal, format_proposals_console

    pid = _parse_flag("--id") or _parse_flag("--proposal")
    if not pid:
        print("❌ Provide --id PROPOSAL_ID")
        return
    prop = approve_proposal(pid)
    if not prop:
        print(f"❌ Proposal not found: {pid}")
        return
    print(format_proposals_console([prop]))


def run_implementation_gate_cmd():
    """SUPERVISOR1 — safe implementation gate check."""
    from src.supervisor.implementation_gate import format_implementation_gate_console, run_implementation_gate

    pid = _parse_flag("--proposal") or _parse_flag("--id")
    if not pid:
        print("❌ Provide --proposal PROPOSAL_ID")
        return
    result = run_implementation_gate(pid)
    print(format_implementation_gate_console(result))


def run_ship_mode_status_cmd():
    """SUPERVISOR1 — timely completion / ship mode status."""
    from src.supervisor.ship_mode import format_ship_mode_console, run_ship_mode_status

    payload = run_ship_mode_status(run_tests="--with-tests" in sys.argv)
    print(format_ship_mode_console(payload))


def run_demo_workflow_cmd():
    """DEMO-WORKFLOW1 — clean end-to-end demo / portfolio summary."""
    from src.app.demo_workflow import format_demo_workflow_console, run_demo_workflow

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    safe = "--safe" in sys.argv or True
    payload = run_demo_workflow(tickers, safe=safe)
    print(format_demo_workflow_console(payload))


def _terminal_ticker_arg() -> str:
    if "--ticker" in sys.argv:
        idx = sys.argv.index("--ticker")
        if idx + 1 < len(sys.argv):
            return sys.argv[idx + 1].upper()
    if len(sys.argv) > 2 and not sys.argv[2].startswith("-"):
        return sys.argv[2].upper()
    return "AMD"


def _terminal_universe_arg(default: str = "core_watchlist") -> str:
    if "--universe" in sys.argv:
        idx = sys.argv.index("--universe")
        if idx + 1 < len(sys.argv):
            return sys.argv[idx + 1]
    return default


def run_ticker_refresh_cmd():
    """FULL TERMINAL — refresh per-ticker research artifacts."""
    from src.app.ticker_terminal import refresh_ticker_safe

    sym = _terminal_ticker_arg()
    result = refresh_ticker_safe(sym)
    print(f"✅ {sym}: refreshed — steps: {', '.join(result.get('steps_completed') or [])}")


def run_ticker_full_report_cmd():
    """FULL TERMINAL — full ticker research report."""
    from src.app.ticker_terminal import run_ticker_full_report

    sym = _terminal_ticker_arg()
    result = run_ticker_full_report(sym, safe="--safe" in sys.argv or True)
    print(f"✅ Full report: {result.get('report_paths', {}).get('markdown')}")


def run_ticker_page_data_cmd():
    """FULL TERMINAL — JSON payload for ticker page tabs."""
    import json
    from src.app.ticker_terminal import build_ticker_page_payload

    sym = _terminal_ticker_arg()
    tab = None
    if "--tab" in sys.argv:
        idx = sys.argv.index("--tab")
        if idx + 1 < len(sys.argv):
            tab = sys.argv[idx + 1]
    payload = build_ticker_page_payload(sym, active_tab=tab or "overview")
    print(json.dumps(payload, indent=2, default=str))


def run_weekly_expectancy_cmd():
    """Weekly research scenario band — technicals + fundamentals + risk plan."""
    import json
    from src.app.ticker_terminal import build_ticker_page_payload, load_ticker_record
    from src.opportunity.research_board_export import research_board_row
    from src.research.weekly_expectancy import compute_weekly_expectancy
    from src.ui.weekly_expectancy_chart import build_weekly_expectancy_chart

    sym = _terminal_ticker_arg()
    rec = load_ticker_record(sym)
    if not rec:
        print(json.dumps({"ticker": sym, "error": "Data not loaded", "research_only": True}, indent=2))
        return
    export = research_board_row(rec, "Weekly Expectancy")
    rp = rec.get("risk_plan") or {}
    expectancy = compute_weekly_expectancy(
        sym,
        rec,
        risk_plan=rp,
        fundamentals_label=export.get("fundamentals_label"),
    )
    expectancy["chart"] = build_weekly_expectancy_chart(sym, expectancy)
    print(json.dumps(expectancy, indent=2, default=str))


def run_ticker_technicals_cmd():
    """FULL TERMINAL — multi-timeframe technicals."""
    import json
    from src.app.ticker_terminal import build_ticker_technicals

    sym = _terminal_ticker_arg()
    tfs = None
    if "--timeframes" in sys.argv:
        idx = sys.argv.index("--timeframes")
        tfs = [a for a in sys.argv[idx + 1 :] if not a.startswith("-")]
    print(json.dumps(build_ticker_technicals(sym, tfs), indent=2, default=str))


def run_ticker_patterns_cmd():
    """FULL TERMINAL — pattern detection + validity."""
    import json
    from src.app.ticker_terminal import build_ticker_patterns

    sym = _terminal_ticker_arg()
    tf = "1D"
    if "--timeframe" in sys.argv:
        idx = sys.argv.index("--timeframe")
        if idx + 1 < len(sys.argv):
            tf = sys.argv[idx + 1]
    print(json.dumps(build_ticker_patterns(sym, tf), indent=2, default=str))


def run_pattern_validity_report_cmd():
    """FULL TERMINAL — pattern validity report."""
    import json
    from src.app.ticker_terminal import build_ticker_patterns

    sym = _terminal_ticker_arg()
    data = build_ticker_patterns(sym, "1D")
    print(json.dumps({"ticker": sym, "patterns": data.get("patterns")}, indent=2, default=str))


def run_ticker_backtest_cmd():
    """Manifest S/R strategy backtest for a single ticker."""
    from src.backtest.manifest_sr_backtest import format_manifest_sr_console, run_manifest_sr_backtest

    sym = _terminal_ticker_arg()
    strategy = "manifest-s-r"
    if "--strategy" in sys.argv:
        idx = sys.argv.index("--strategy")
        if idx + 1 < len(sys.argv):
            strategy = sys.argv[idx + 1].lower()
    if strategy != "manifest-s-r":
        print(f"❌ Unknown strategy: {strategy} (supported: manifest-s-r)")
        return
    payload = run_manifest_sr_backtest(sym)
    print(format_manifest_sr_console(payload))


def run_strategy_backtest_cmd():
    """FULL TERMINAL — strategy match for ticker(s)."""
    import json
    from src.app.ticker_terminal import load_ticker_record
    from src.research.strategy_match_engine import evaluate_strategy_match

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else [_terminal_ticker_arg()]
    rows = []
    for sym in tickers:
        rec = load_ticker_record(sym) or {"ticker": sym}
        rows.append(evaluate_strategy_match(rec))
    print(json.dumps({"results": rows}, indent=2, default=str))


def run_backtest_watchlist_cmd():
    """Batch pattern/strategy backtest for custom_watchlist + optional --universe."""
    from src.research.backtest_watchlist import (
        format_backtest_watchlist_console,
        resolve_backtest_tickers,
        run_backtest_watchlist,
        write_backtest_watchlist_report,
    )

    universe_keys = ["custom_watchlist"]
    if "--universe" in sys.argv:
        idx = sys.argv.index("--universe")
        if idx + 1 < len(sys.argv):
            universe_keys = [sys.argv[idx + 1]]
    if "--include-core" in sys.argv:
        universe_keys = list(dict.fromkeys(universe_keys + ["core_watchlist"]))

    period = "5y"
    if "--period" in sys.argv:
        idx = sys.argv.index("--period")
        if idx + 1 < len(sys.argv):
            period = sys.argv[idx + 1]

    limit = None
    if "--limit" in sys.argv:
        idx = sys.argv.index("--limit")
        if idx + 1 < len(sys.argv):
            limit = int(sys.argv[idx + 1])

    extra = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    safe = "--safe" in sys.argv or True

    tickers = resolve_backtest_tickers(universe_keys=universe_keys, extra_tickers=extra)
    print(f"📊 Backtest watchlist — {len(tickers)} ticker(s) · safe={safe} · period={period}")
    payload = run_backtest_watchlist(
        universe_keys=universe_keys,
        extra_tickers=extra,
        safe=safe,
        period=period,
        limit=limit,
    )
    paths = write_backtest_watchlist_report(payload)
    payload["report_paths"] = paths
    print(format_backtest_watchlist_console(payload))


def run_backtest_replay_cmd():
    from src.backtest.replay import replay_saved_backtest

    result = replay_saved_backtest(_terminal_ticker_arg())
    print(json.dumps(result, indent=2))
    if result["status"] != "reproduced":
        raise SystemExit(1)


def run_reliability_audit_cmd():
    """Verify sealed evidence and print every unmet reliability gate."""
    from src.research.reliability_audit import audit_saved_reliability

    result = audit_saved_reliability(
        _terminal_ticker_arg(),
        as_of=_parse_flag("--as-of"),
        include_full_evidence="--full" in sys.argv,
    )
    print(json.dumps(result, indent=2, default=str))
    if not result["audit_ok"]:
        raise SystemExit(1)


def run_relationship_audit_cmd():
    """Build a source-bound observational relationship audit from saved data."""
    import argparse

    from src.research.relationship_audit import (
        audit_saved_relationships,
        summarize_saved_relationship_audit,
    )

    parser = argparse.ArgumentParser(
        prog="python main.py relationship-audit",
        description=(
            "Measure saved close-to-close associations without treating them as "
            "causality, forecasts, or trade instructions."
        ),
    )
    parser.add_argument("--ticker", required=True, help="Target symbol")
    parser.add_argument(
        "--candidates",
        nargs="+",
        required=True,
        help="One or more related symbols (spaces or commas accepted)",
    )
    parser.add_argument("--benchmark", help="Optional residualization benchmark")
    parser.add_argument(
        "--regime-symbol",
        help="Optional causal regime reference; defaults to --benchmark",
    )
    parser.add_argument(
        "--as-of",
        required=True,
        help="Explicit timezone-aware information cutoff",
    )
    parser.add_argument("--full", action="store_true", help="Print the full evidence packet")
    args = parser.parse_args(sys.argv[2:])

    candidates = [
        symbol.strip().upper()
        for value in args.candidates
        for symbol in value.split(",")
        if symbol.strip()
    ]
    if not candidates:
        parser.error("--candidates must contain at least one symbol")
    result = audit_saved_relationships(
        args.ticker,
        candidates,
        as_of=args.as_of,
        project_root=Path(__file__).resolve().parent,
        benchmark_symbol=args.benchmark,
        regime_symbol=args.regime_symbol or args.benchmark,
    )
    output = result if args.full else summarize_saved_relationship_audit(result)
    print(json.dumps(output, indent=2, default=str))


def run_knowledge_pack_validate_cmd():
    """Strictly validate a local NotebookLM knowledge pack without activating it."""
    import argparse

    from src.research.knowledge_pack_import import (
        DEFAULT_CANDIDATE_HISTORY_DIR,
        DEFAULT_CANDIDATE_STATE_PATH,
        KnowledgePackRejected,
        load_verified_knowledge_pack,
        record_verified_knowledge_candidate,
    )

    parser = argparse.ArgumentParser(prog="python main.py knowledge-pack-validate")
    parser.add_argument("--pack", required=True, help="Local knowledge-pack JSON")
    parser.add_argument("--registry", required=True, help="Trusted source-registry JSON")
    parser.add_argument("--as-of", help="Optional timezone-aware validation cutoff")
    parser.add_argument(
        "--record-candidate",
        action="store_true",
        help="Record accepted metadata as a versioned inactive candidate; never activate it",
    )
    args = parser.parse_args(sys.argv[2:])
    root = Path(__file__).resolve().parent
    try:
        loaded = load_verified_knowledge_pack(
            args.pack,
            args.registry,
            allowed_root=root,
            as_of=args.as_of,
        )
    except KnowledgePackRejected as exc:
        print(json.dumps(exc.result, indent=2, default=str))
        raise SystemExit(2) from None
    receipt = dict(loaded["validation"])
    receipt["source_paths"] = {
        "pack": Path(loaded["source_path"]).relative_to(root).as_posix(),
        "registry": Path(loaded["registry_path"]).relative_to(root).as_posix(),
    }
    if args.record_candidate:
        candidate = record_verified_knowledge_candidate(loaded)
        receipt["candidate_record"] = {
            "status": candidate["status"],
            "candidate_version": candidate["candidate_version"],
            "candidate_receipt_sha256": candidate["candidate_receipt_sha256"],
            "activation_status": candidate["activation_status"],
            "activated": candidate["activated"],
            "claim_text_stored": candidate["claim_text_stored"],
            "activation_requires_explicit_human_approval": candidate[
                "activation_requires_explicit_human_approval"
            ],
            "latest_receipt": DEFAULT_CANDIDATE_STATE_PATH.relative_to(root).as_posix(),
            "history_directory": DEFAULT_CANDIDATE_HISTORY_DIR.relative_to(root).as_posix(),
        }
    print(json.dumps(receipt, indent=2, default=str))
    if receipt.get("status") != "ACCEPTED_RESEARCH_ONLY":
        raise SystemExit(2)


def run_trading_knowledge_status_cmd():
    """Report optional trading-book discovery and indexed-library status."""
    from src.research.trading_knowledge_library import knowledge_status

    print(json.dumps(knowledge_status(), indent=2, default=str))


def run_trading_knowledge_search_cmd():
    """Retrieve citation-bound educational concepts without changing rules."""
    from src.research.trading_knowledge_library import search_knowledge

    query = _parse_flag("--query") or ""
    if not query.strip():
        raise SystemExit("Provide --query TEXT")
    print(json.dumps(search_knowledge(query), indent=2, default=str))


def run_review_handoff_cmd():
    """Build a local, non-attesting external-review handoff; write only on request."""
    import argparse

    from src.research.independent_review_packet import (
        build_independent_review_packet,
        verify_review_packet,
        write_review_packet,
    )

    parser = argparse.ArgumentParser(prog="python main.py review-handoff")
    parser.add_argument("--ticker", required=True, help="Ticker with canonical saved evidence")
    parser.add_argument("--as-of", required=True, help="Explicit trusted date (YYYY-MM-DD)")
    parser.add_argument(
        "--output",
        help="Optional immutable JSON export under reports/; omitted means read-only",
    )
    parser.add_argument("--full", action="store_true", help="Print the complete packet")
    args = parser.parse_args(sys.argv[2:])
    root = Path(__file__).resolve().parent
    packet = build_independent_review_packet(
        args.ticker,
        as_of=args.as_of,
        project_root=root,
    )
    if not verify_review_packet(packet, project_root=root):
        print(json.dumps({"status": "REJECTED", "reason": "root_bound_verification_failed"}, indent=2))
        raise SystemExit(1)

    export_receipt = None
    if args.output:
        output_root = (root / "reports").resolve()
        requested = Path(args.output).expanduser()
        if requested.is_absolute():
            destination = requested.resolve()
        elif requested.parts and requested.parts[0] == "reports":
            destination = (root / requested).resolve()
        else:
            destination = (output_root / requested).resolve()
        if destination.suffix.lower() != ".json" or not destination.is_relative_to(output_root):
            parser.error("--output must be a .json path inside the project reports/ directory")
        export_receipt = write_review_packet(
            packet,
            destination,
            project_root=root,
            allowed_output_root=output_root,
        )

    if args.full:
        output = dict(packet)
        if export_receipt:
            output["local_export_receipt"] = export_receipt
    else:
        reliability = packet["evidence"]["verified_reliability"]
        reliability_result = reliability["bundle"]["result"]
        output = {
            "schema_version": "review_handoff_cli_summary_v1",
            "ticker": packet["ticker"],
            "trusted_as_of": packet["trusted_as_of"],
            "classification": packet["classification"],
            "status": packet["status"],
            "status_reason": packet["status_reason"],
            "strategy_version": packet["strategy_version"],
            "reliability": {
                "status": reliability["local_status"],
                "passed_gate_count": reliability_result["passed_gate_count"],
                "total_gate_count": reliability_result["total_gate_count"],
                "failed_gates": reliability_result["failed_gates"],
            },
            "review_state": packet["review_state"],
            "authority": packet["authority"],
            "packet_sha256": packet["packet_sha256"],
            "local_export_receipt": export_receipt,
        }
    print(json.dumps(output, indent=2, default=str))


def run_prospective_shadow_cmd():
    """Register or audit causal, research-only prospective shadow records."""
    from datetime import datetime, timezone

    from src.research.prospective_validation import (
        audit_prospective_ledgers,
        observe_registered_candidates,
        register_shadow_candidate,
    )

    if "--observe" in sys.argv:
        print(
            json.dumps(
                observe_registered_candidates(recorded_at=datetime.now(timezone.utc)),
                indent=2,
                default=str,
            )
        )
        return

    if "--register" not in sys.argv:
        print(json.dumps(audit_prospective_ledgers(), indent=2, default=str))
        return

    ticker = _terminal_ticker_arg()
    reason = (_parse_flag("--reason") or "").strip()
    if len(reason) < 20:
        print("❌ --reason must document the candidate-selection rationale (20+ characters)")
        raise SystemExit(2)
    path = Path(__file__).resolve().parent / "data" / "research" / "companies" / ticker / "strategy_backtests.json"
    result = register_shadow_candidate(
        ticker,
        path,
        selection_reason=reason,
        supersedes_manifest_sha256=_parse_flag("--supersedes"),
        supersession_reason=_parse_flag("--supersession-reason"),
    )
    print(json.dumps(result, indent=2, default=str))


def run_paper_research_cmd():
    """Operate the offline, human-manual paper research evidence ledger."""
    from src.app.paper_research_cli import run_paper_research_cli

    run_paper_research_cli(sys.argv[2:])


def run_desk_inspection_cmd():
    """Rules-only desk inspection for ticker or universe."""
    import json
    from src.app.ticker_terminal import load_ticker_record
    from src.research.analyst_inspection import inspect_ticker_desks, inspect_universe_desks

    if "--universe" in sys.argv:
        uni = _terminal_universe_arg("core_watchlist")
        limit = None
        if "--limit" in sys.argv:
            idx = sys.argv.index("--limit")
            if idx + 1 < len(sys.argv):
                limit = int(sys.argv[idx + 1])
        payload = inspect_universe_desks(uni, limit=limit)
        print(json.dumps(payload, indent=2, default=str))
        return

    sym = _terminal_ticker_arg()
    rec = load_ticker_record(sym)
    if not rec:
        print(json.dumps({"ticker": sym, "error": "no_board_record", "refresh_command": f"python main.py ticker-refresh --ticker {sym} --safe"}, indent=2))
        return
    payload = inspect_ticker_desks(rec)
    print(json.dumps(payload, indent=2, default=str))


def run_analyst_synthesis_cmd():
    """Historical pattern thesis — rules-first desk synthesis."""
    import json
    from src.app.ticker_terminal import load_ticker_record
    from src.research.analyst_synthesis import build_analyst_synthesis, build_universe_synthesis
    from src.ui.analyst_synthesis_charts import build_analyst_synthesis_charts

    if "--universe" in sys.argv:
        uni = _terminal_universe_arg("core_watchlist")
        limit = None
        if "--limit" in sys.argv:
            idx = sys.argv.index("--limit")
            if idx + 1 < len(sys.argv):
                limit = int(sys.argv[idx + 1])
        safe = "--safe" in sys.argv or True
        payload = build_universe_synthesis(uni, limit=limit, safe=safe)
        print(json.dumps(payload, indent=2, default=str))
        return

    sym = _terminal_ticker_arg()
    rec = load_ticker_record(sym)
    if not rec:
        print(json.dumps({
            "ticker": sym,
            "error": "no_board_record",
            "refresh_command": f"python main.py ticker-refresh --ticker {sym} --safe",
            "research_only": True,
        }, indent=2))
        return
    synthesis = build_analyst_synthesis(sym, rec)
    synthesis["charts"] = build_analyst_synthesis_charts(sym, synthesis)
    print(json.dumps(synthesis, indent=2, default=str))


def run_strategy_match_scan_cmd():
    """FULL TERMINAL — strategy match universe scan."""
    from src.research.universe_manager import universe_strategy_scan

    result = universe_strategy_scan(_terminal_universe_arg(), safe="--safe" in sys.argv or True)
    print(result.get("title"), "—", len(result.get("strategy_matches") or []), "matches")
    print(f"✅ {result.get('report_paths', {}).get('markdown')}")


def run_strategy_match_report_cmd():
    """FULL TERMINAL — top strategy matches."""
    import json
    from src.research.universe_manager import universe_strategy_scan

    top = 25
    if "--top" in sys.argv:
        idx = sys.argv.index("--top")
        if idx + 1 < len(sys.argv):
            top = int(sys.argv[idx + 1])
    result = universe_strategy_scan(_terminal_universe_arg(), safe=True)
    matches = (result.get("strategy_matches") or [])[:top]
    print(json.dumps({"top": top, "matches": matches}, indent=2, default=str))


def run_ticker_risk_plan_cmd():
    """FULL TERMINAL — ticker risk plan tab data."""
    import json
    from src.app.ticker_terminal import build_ticker_page_payload

    sym = _terminal_ticker_arg()
    payload = build_ticker_page_payload(sym)
    print(json.dumps(payload.get("risk_plan"), indent=2, default=str))


def run_ticker_news_cmd():
    """FULL TERMINAL — news & catalyst items."""
    import json
    from src.app.ticker_terminal import build_ticker_page_payload

    sym = _terminal_ticker_arg()
    payload = build_ticker_page_payload(sym)
    print(json.dumps(payload.get("news_catalysts"), indent=2, default=str))


def run_ticker_thesis_cmd():
    """FULL TERMINAL — AI/rules thesis tab."""
    import json
    from src.app.ticker_terminal import build_ticker_page_payload

    sym = _terminal_ticker_arg()
    payload = build_ticker_page_payload(sym)
    print(json.dumps(payload.get("ai_thesis"), indent=2, default=str))


def run_analyst_report_cmd():
    """FULL TERMINAL — analyst vs system view."""
    import json
    from src.app.ticker_terminal import build_ticker_page_payload

    sym = _terminal_ticker_arg()
    payload = build_ticker_page_payload(sym)
    print(json.dumps(payload.get("analysts"), indent=2, default=str))


def run_analyst_consensus_cmd():
    run_analyst_report_cmd()


def run_universe_list_cmd():
    """FULL TERMINAL — list configured universes."""
    import json
    from src.research.universe_manager import universe_list_payload

    print(json.dumps(universe_list_payload(), indent=2, default=str))


def run_universe_refresh_cmd():
    """FULL TERMINAL — refresh universe metadata."""
    from src.research.universe_manager import universe_refresh

    key = _terminal_universe_arg()
    result = universe_refresh(key, safe="--safe" in sys.argv or True)
    print(f"✅ {key}: {len(result.get('tickers') or [])} tickers")


def run_universe_scan_cmd():
    """FULL TERMINAL — batch universe scan."""
    from src.research.universe_manager import universe_scan

    result = universe_scan(_terminal_universe_arg(), safe="--safe" in sys.argv or True)
    print(result.get("title"), "— OK:", result.get("ok_count"))
    print(f"✅ {result.get('report_paths', {}).get('markdown')}")


def run_universe_top_research_cmd():
    """FULL TERMINAL — top research candidates by universe."""
    from src.research.universe_manager import universe_top_research

    top = 10
    if "--top" in sys.argv:
        idx = sys.argv.index("--top")
        if idx + 1 < len(sys.argv):
            top = int(sys.argv[idx + 1])
    result = universe_top_research(_terminal_universe_arg(), top=top, safe="--safe" in sys.argv or True)
    print(f"Research: {len(result.get('research_candidates') or [])} · Watchlist: {len(result.get('watchlist_candidates') or [])}")
    print(f"✅ {result.get('report_paths', {}).get('markdown')}")


def run_pattern_list_cmd():
    """FULL TERMINAL — list manual patterns."""
    import json
    from src.research.manual_patterns import list_manual_patterns

    print(json.dumps(list_manual_patterns(_terminal_ticker_arg()), indent=2, default=str))


def run_pattern_validate_cmd():
    """FULL TERMINAL — validate manual patterns."""
    import json
    from src.research.manual_patterns import validate_manual_patterns

    print(json.dumps(validate_manual_patterns(_terminal_ticker_arg()), indent=2, default=str))


def run_pattern_add_cmd():
    """TERMINAL-2 — add manual pattern annotation."""
    import json
    from src.research.manual_patterns import add_manual_pattern_from_args

    sym = _terminal_ticker_arg()
    ptype = _parse_flag("--type", "manual_pattern")
    tf = _parse_flag("--timeframe", "1D")
    start = _parse_flag("--start-date")
    end = _parse_flag("--end-date")
    notes = _parse_flag("--notes", "")
    conf = _parse_flag("--confirmation")
    inv = _parse_flag("--invalidation")
    tgt = _parse_flag("--target")

    def _f(v):
        if v is None:
            return None
        try:
            return float(v)
        except (TypeError, ValueError):
            return None

    entry = add_manual_pattern_from_args(
        sym,
        pattern_type=ptype,
        timeframe=tf,
        start_date=start,
        end_date=end,
        confirmation=_f(conf),
        invalidation=_f(inv),
        target=_f(tgt),
        notes=notes,
    )
    print(f"✅ Manual pattern added: {entry.get('id')}")
    print(json.dumps(entry, indent=2, default=str))


def run_ticker_chart_cmd():
    """TERMINAL-2 — render ticker chart payload."""
    import json
    from src.app.ticker_terminal import build_ticker_chart_payload

    sym = _terminal_ticker_arg()
    tf = _parse_flag("--timeframe", "1D")
    result = build_ticker_chart_payload(sym, timeframe=tf)
    if result.get("status") == "ok":
        print(f"✅ Chart ready for {sym} ({tf}) — source: {result.get('source')}")
        print(f"   Open: /research/ticker/{sym}")
    else:
        print(f"⚠️  {result.get('message')}: {result.get('reason')}")
        print(f"   Run: {result.get('refresh_command')}")
    slim = {k: v for k, v in result.items() if k != "chart_html"}
    slim["chart_html_length"] = len(result.get("chart_html") or "")
    print(json.dumps(slim, indent=2, default=str))


def run_news_impact_report_cmd():
    """TERMINAL-2 — news/catalyst impact scoring report."""
    from src.research.news_impact import run_news_impact_report

    sym = _terminal_ticker_arg()
    result = run_news_impact_report(sym)
    print(f"✅ News impact: {result.get('item_count')} items · high impact: {result.get('high_impact_count')}")
    print(f"   Report: {result.get('report_paths', {}).get('markdown')}")


def run_universe_strategy_scan_cmd():
    """TERMINAL-2 — universe strategy match scan."""
    from src.research.universe_manager import universe_strategy_scan

    uni = _terminal_universe_arg()
    result = universe_strategy_scan(uni, safe="--safe" in sys.argv or True)
    strong = len(result.get("strong_matches") or [])
    print(f"✅ Universe strategy scan ({uni}): {result.get('tickers_scanned')} tickers · {strong} strong matches")
    print(f"   Progress: {result.get('progress')} · Report: {result.get('report_paths', {}).get('markdown')}")


def run_demo_screenshot_checklist_cmd():
    """TERMINAL-2 — demo/screenshot route checklist."""
    from src.app.demo_screenshot_checklist import print_screenshot_checklist

    print_screenshot_checklist()


def _options_dte_args(default_min: int = 90, default_max: int = 180) -> tuple:
    min_dte = int(_parse_flag("--min-dte", default_min) or default_min)
    max_dte = int(_parse_flag("--max-dte", default_max) or default_max)
    return min_dte, max_dte


def run_options_chain_cmd():
    """TERMINAL-3 — fetch options chain."""
    import json
    from src.research.options_chain import run_options_chain

    sym = _terminal_ticker_arg()
    min_dte, max_dte = _options_dte_args(60, 180)
    result = run_options_chain(sym, min_dte=min_dte, max_dte=max_dte)
    status = result.get("provider_status") or "NOT_AVAILABLE"
    count = result.get("contract_count") or len(result.get("contracts") or [])
    if count:
        print(f"✅ {sym}: {count} contracts ({status}) · DTE {min_dte}-{max_dte}")
    else:
        print(f"⚠️  {sym}: {result.get('message') or 'Options chain data not loaded'}")
        print(f"   Config: {result.get('config_hint', 'yfinance when available')}")
    slim = {k: v for k, v in result.items() if k != "contracts"}
    slim["contracts_count"] = count
    print(json.dumps(slim, indent=2, default=str))


def run_options_liquidity_cmd():
    """TERMINAL-3 — options liquidity scoring."""
    import json
    from src.research.options_chain import run_options_liquidity

    sym = _terminal_ticker_arg()
    result = run_options_liquidity(sym)
    if result.get("status") == "missing":
        print(f"⚠️  {result.get('message')}")
        print(f"   Run: {result.get('load_command')}")
    else:
        print(f"✅ Liquidity: high={result.get('high_liquidity_count')} acceptable={result.get('acceptable_count')} avoid={result.get('avoid_count')}")
    print(json.dumps(result, indent=2, default=str)[:2000])


def run_options_research_cmd():
    """TERMINAL-3 — full options research pipeline."""
    import json
    from src.research.options_chain import run_options_research

    sym = _terminal_ticker_arg()
    min_dte, max_dte = _options_dte_args()
    include_short = "--include-short-dte" in sys.argv
    result = run_options_research(sym, min_dte=min_dte, max_dte=max_dte, include_short_dte=include_short)
    if result.get("status") == "missing":
        print(f"⚠️  {result.get('message')}")
        print(f"   Run: {result.get('load_command')}")
    else:
        sm = result.get("strategy_match") or {}
        short_flag = "yes" if result.get("short_term_recommended") else "no"
        print(
            f"✅ Options research {sym}: {sm.get('strategy_label')} · "
            f"long={len(result.get('long_term_candidates') or [])} · short_dte_ok={short_flag}"
        )
    print(json.dumps({k: v for k, v in result.items() if k not in ("best_research_contracts", "rejected_contracts", "long_term_candidates", "short_term_candidates")}, indent=2, default=str)[:2500])


def run_options_opportunity_rank_cmd():
    """ARCA — rank options opportunities across DTE buckets (ROI proxy vs watchlist)."""
    import json

    from src.research.options_opportunity_ranker import (
        format_opportunity_rank_console,
        run_options_opportunity_rank,
        run_options_opportunity_universe,
    )
    from src.research.ticker_data import resolve_universe_tickers

    if "--universe" in sys.argv:
        uni = _terminal_universe_arg("custom_watchlist")
        safe = "--safe" in sys.argv or True
        result = run_options_opportunity_universe(uni, safe=safe)
        print(f"✅ Opportunity rank universe {uni}: scanned {result.get('tickers_scanned')}")
        for row in (result.get("top_opportunities") or [])[:5]:
            print(
                f"   · {row.get('ticker')}: {row.get('best_bucket')} "
                f"score {row.get('estimated_opportunity_score')}"
            )
        print(json.dumps({k: v for k, v in result.items() if k != "results"}, indent=2, default=str)[:2500])
        return

    sym = _terminal_ticker_arg()
    peers = [t for t in resolve_universe_tickers("custom_watchlist") if t != sym][:24]
    result = run_options_opportunity_rank(sym, watchlist_tickers=peers)
    print(format_opportunity_rank_console(result))
    slim = {k: v for k, v in result.items() if k not in ("ranked_buckets", "alternatives")}
    slim["ranked_bucket_count"] = len(result.get("ranked_buckets") or [])
    print(json.dumps(slim, indent=2, default=str)[:2500])


def run_options_dte_review_cmd():
    """ARCA — dual-track options DTE policy review."""
    import json
    from src.research.options_dte_policy import format_dte_review_console, run_options_dte_review

    sym = _terminal_ticker_arg()
    include_short = "--no-short-dte" not in sys.argv
    result = run_options_dte_review(sym, include_short=include_short)
    print(format_dte_review_console(result))
    slim = {k: v for k, v in result.items() if k not in ("long_term_candidates", "short_term_candidates")}
    slim["long_term_count"] = len(result.get("long_term_candidates") or [])
    slim["short_term_count"] = len(result.get("short_term_candidates") or [])
    print(json.dumps(slim, indent=2, default=str)[:2000])


def run_options_strategy_match_cmd():
    """TERMINAL-3 — options strategy match only."""
    import json
    from src.app.ticker_terminal import load_ticker_record
    from src.research.options_chain import run_options_chain
    from src.research.options_strategy_match import evaluate_options_strategy_match

    sym = _terminal_ticker_arg()
    min_dte, max_dte = _options_dte_args()
    rec = load_ticker_record(sym) or {"ticker": sym}
    chain = run_options_chain(sym, min_dte=min_dte, max_dte=max_dte, persist=False)
    result = evaluate_options_strategy_match(rec, chain.get("contracts") or [], min_dte=min_dte, max_dte=max_dte)
    print(f"✅ {sym}: {result.get('strategy_label')} ({result.get('options_strategy_match_score')})")
    print(json.dumps(result, indent=2, default=str)[:2500])


def run_options_watchlist_cmd():
    """TERMINAL-3 — contract watchlist."""
    import json
    from src.research.options_chain import run_options_watchlist

    sym = _terminal_ticker_arg()
    min_dte, max_dte = _options_dte_args()
    print(json.dumps(run_options_watchlist(sym, min_dte=min_dte, max_dte=max_dte), indent=2, default=str)[:2000])


def run_options_report_cmd():
    """TERMINAL-3 — multi-ticker options report."""
    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else ["PLTR", "AMD", "NVDA", "META", "TSLA"]
    min_dte, max_dte = _options_dte_args()
    from src.research.options_chain import run_options_report

    result = run_options_report(tickers, min_dte=min_dte, max_dte=max_dte)
    print(f"✅ Report: {result.get('report_paths', {}).get('markdown')}")


def run_options_universe_scan_cmd():
    """TERMINAL-3 — options universe scan (safe)."""
    from src.research.options_universe import options_universe_scan

    uni = _terminal_universe_arg()
    min_dte, max_dte = _options_dte_args()
    result = options_universe_scan(uni, min_dte=min_dte, max_dte=max_dte, safe="--safe" in sys.argv or True)
    print(f"✅ Scanned {result.get('tickers_scanned')} · {result.get('progress')}")
    print(f"   Report: {result.get('report_paths', {}).get('markdown')}")


def run_options_top_research_cmd():
    """TERMINAL-3 — top options research candidates."""
    from src.research.options_universe import options_top_research

    uni = _terminal_universe_arg()
    top = int(_parse_flag("--top", 10) or 10)
    min_dte, max_dte = _options_dte_args()
    result = options_top_research(uni, top=top, min_dte=min_dte, max_dte=max_dte, safe="--safe" in sys.argv or True)
    print(f"✅ Candidates: {len(result.get('options_research_candidates') or [])}")
    print(f"   Report: {result.get('report_paths', {}).get('markdown')}")


def run_supervisor_options_status_cmd():
    """TERMINAL-3 — supervisor options data status."""
    from src.supervisor.options_status import format_supervisor_options_console, run_supervisor_options_status

    payload = run_supervisor_options_status()
    print(format_supervisor_options_console(payload))


def run_earnings_options_confluence_cmd():
    """TERMINAL-4 — earnings + options timing confluence."""
    import json
    from src.research.confluence_report import earnings_options_confluence_report

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else [_terminal_ticker_arg()]
    result = earnings_options_confluence_report(tickers)
    for row in result.get("tickers") or []:
        print(f"  {row.get('ticker')}: {row.get('earnings_options_status')} — {row.get('earnings_risk_label')}")
    print(json.dumps(result, indent=2, default=str)[:2000])


def run_setup_quality_cmd():
    """TERMINAL-4 — setup quality diagnosis."""
    import json
    from src.research.confluence_report import setup_quality_report

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else [_terminal_ticker_arg()]
    result = setup_quality_report(tickers)
    for row in result.get("tickers") or []:
        print(f"  {row.get('ticker')}: {row.get('setup_quality_label')} ({row.get('setup_type')})")
    print(json.dumps(result, indent=2, default=str)[:2000])


def run_confluence_report_cmd():
    """TERMINAL-4 — multi-ticker confluence report."""
    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else ["PLTR", "AMD", "NVDA", "META", "TSLA"]
    from src.research.confluence_report import confluence_report

    result = confluence_report(tickers)
    print(f"✅ Report: {result.get('report_paths', {}).get('markdown')}")


def run_confluence_scan_cmd():
    """TERMINAL-4 — universe confluence scan."""
    from src.research.confluence_report import confluence_scan

    uni = _terminal_universe_arg()
    result = confluence_scan(uni, safe="--safe" in sys.argv or True)
    print(f"✅ Scanned {result.get('tickers_scanned')} · {result.get('progress')}")
    print(f"   Report: {result.get('report_paths', {}).get('markdown')}")


def run_confluence_top_cmd():
    """TERMINAL-4 — top confluence candidates."""
    from src.research.confluence_report import confluence_top

    uni = _terminal_universe_arg()
    top = int(_parse_flag("--top", 10) or 10)
    result = confluence_top(uni, top=top, safe="--safe" in sys.argv or True)
    print(f"✅ Highest: {len(result.get('highest_confluence_candidates') or [])}")
    print(f"   Report: {result.get('report_paths', {}).get('markdown')}")


def run_supervisor_confluence_status_cmd():
    """TERMINAL-4 — supervisor confluence status."""
    from src.supervisor.confluence_status import format_supervisor_confluence_console, run_supervisor_confluence_status

    print(format_supervisor_confluence_console(run_supervisor_confluence_status()))


def run_supervisor_next_research_action_cmd():
    """TERMINAL-4 — supervisor next research action."""
    from src.supervisor.confluence_status import supervisor_next_research_action

    payload = supervisor_next_research_action()
    for a in payload.get("next_actions") or []:
        print(f"  [{a.get('priority')}] {a.get('action')}")
        print(f"    $ {a.get('command')}")


def run_journal_confluence_report_cmd():
    """TERMINAL-4 — journal entries with confluence context."""
    from src.research.outcome_journal import write_journal_confluence_report

    paths = write_journal_confluence_report()
    print(f"✅ {paths.get('markdown')}")


def run_env_check_cmd():
    """TERMINAL-5 — environment and dependency validation."""
    from src.app.env_check import format_env_check_console, run_env_check

    report = run_env_check()
    print(format_env_check_console(report))


def run_server_check_cmd():
    """TERMINAL-5 — FastAPI import and route health."""
    from src.app.server_check import format_server_check_console, run_server_check

    report = run_server_check()
    print(format_server_check_console(report))


def run_route_audit_cmd():
    """TERMINAL-5 — audit key research routes."""
    from src.app.server_check import format_route_audit_console, run_route_audit

    report = run_route_audit()
    print(format_route_audit_console(report))


def run_app_health_cmd():
    """TERMINAL-5 — combined env + server health."""
    from src.app.server_check import run_app_health

    report = run_app_health()
    print(f"\n💚 APP HEALTH — {report.get('health_label')}")
    print(f"  Env: {(report.get('env_check') or {}).get('overall_status')}")
    print(f"  Server: {(report.get('server_check') or {}).get('overall_status')}")
    if report.get("deployment_blockers"):
        print("  Blockers:")
        for b in report["deployment_blockers"]:
            print(f"    • {b}")


def run_launch_check_cmd():
    """TERMINAL-5 — lightweight pre-launch validation (no heavy scans)."""
    from src.app.server_check import run_launch_check

    report = run_launch_check()
    print(f"\n🚀 LAUNCH CHECK — {'READY' if report.get('launch_ready') else 'NOT READY'}")
    print(f"  Env: {report.get('env_status')} | Import: {report.get('import_status')} | Routes: {report.get('route_audit_status')}")
    if report.get("blockers"):
        for b in report["blockers"]:
            print(f"  ❌ {b}")
    print("\n  URLs when server is running:")
    for url in report.get("urls") or []:
        print(f"    {url}")


def run_launch_cmd():
    """TERMINAL-5 — env-check + system-check --quick + start server."""
    from src.app.env_check import format_env_check_console, run_env_check
    from src.app.server_check import run_launch_check

    env = run_env_check()
    print(format_env_check_console(env))
    if env.get("overall_status") == "FAIL":
        print("\n❌ Fix environment failures before launch.")
        return

    launch = run_launch_check()
    print(f"\n🚀 LAUNCH CHECK — {'READY' if launch.get('launch_ready') else 'NOT READY'}")
    if not launch.get("launch_ready"):
        for b in launch.get("blockers") or []:
            print(f"  ❌ {b}")
        print("\n❌ Launch blocked — fix issues above.")
        return

    if "--skip-system-check" not in sys.argv:
        argv_saved = list(sys.argv)
        sys.argv = [sys.argv[0], "system-check", "--quick"]
        try:
            run_system_check()
        finally:
            sys.argv = argv_saved

    if "--with-supervisor" in sys.argv:
        run_supervisor_daily_cmd()

    from src.app.deployment_config import get_uvicorn_bind

    host, port = get_uvicorn_bind()
    base = f"http://{host if host != '0.0.0.0' else 'localhost'}:{port}"
    print(f"\n✅ Starting ARCA server on {base}")
    print(f"  Research board:    {base}/research")
    print(f"  Supervisor:        {base}/research/supervisor")
    print(f"  Ticker (QQQ):      {base}/research/ticker/QQQ")
    print("\n  Research-only — not financial advice, not trade execution.\n")
    run_server()


def run_demo_mode_cmd():
    """TERMINAL-5 — prepare demo state without heavy API calls."""
    from src.app.demo_mode import run_demo_mode

    safe = "--safe" in sys.argv or "-safe" in sys.argv
    report = run_demo_mode(safe=safe)
    print(f"\n🎬 DEMO MODE — {report.get('demo_label')}")
    print(f"  Env: {report.get('env_status')} | Routes: {report.get('route_audit_status')}")
    paths = report.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"  ✅ Report: {paths['markdown']}")
    print("\n  Screenshot routes:")
    for r in report.get("screenshot_routes") or []:
        print(f"    {r}")


def run_supervisor_app_status_cmd():
    """TERMINAL-5 — deployment readiness for supervisor."""
    from src.supervisor.app_status import format_supervisor_app_console, run_supervisor_app_status

    report = run_supervisor_app_status()
    print(format_supervisor_app_console(report))


def run_supervisor_demo_status_cmd():
    """TERMINAL-5 — demo readiness for supervisor."""
    from src.supervisor.app_status import run_supervisor_demo_status

    report = run_supervisor_demo_status()
    print(f"\n🎬 SUPERVISOR DEMO STATUS — {report.get('demo_label')}")
    print(f"  Routes: {report.get('route_audit_status')}")
    if report.get("blockers"):
        for b in report["blockers"]:
            print(f"  ⚠️ {b}")
    paths = report.get("demo_report_paths") or {}
    if paths.get("markdown"):
        print(f"  Report: {paths['markdown']}")


def run_terminal5_report_cmd():
    """TERMINAL-5 — deployment hardening final report."""
    from src.app.terminal5_report import write_terminal5_report

    payload = write_terminal5_report(pr9_merged=True)
    paths = payload.get("report_paths") or {}
    print(f"✅ {paths.get('markdown')}")


def run_terminal7_product_audit_cmd():
    """TERMINAL-7 — product quality audit report."""
    from src.app.terminal7_product_audit import run_product_audit

    payload = run_product_audit()
    paths = payload.get("report_paths") or {}
    print(f"✅ {paths.get('markdown')}")


def run_populate_workspace_cmd():
    """Phase 12 — one-click populate workspace for operator workflow."""
    from src.app.populate_workspace import format_populate_console, run_populate_workspace

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    result = run_populate_workspace(
        tickers=tickers,
        watchlist="--watchlist" in sys.argv,
        all_saved="--all-saved" in sys.argv,
        safe="--unsafe" not in sys.argv,
        fast="--fast" in sys.argv or True,
        open_browser="--open-browser" in sys.argv,
        skip_backtests="--skip-backtests" in sys.argv,
        save_report="--save-report" in sys.argv,
        dry_run="--dry-run" in sys.argv,
    )
    print(format_populate_console(result))
    if result.get("pipeline_status") == "POPULATE_FAILED":
        sys.exit(1)


def run_freshness_cmd():
    """Phase 12 — workspace desk freshness."""
    from src.research.freshness import (
        format_freshness_console,
        resolve_freshness_tickers,
        ticker_freshness,
        workspace_freshness,
    )

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    if "--ticker" in sys.argv:
        sym = _parse_single_ticker_argv()
        print(json.dumps(ticker_freshness(sym), indent=2, default=str))
        return
    syms = resolve_freshness_tickers(
        tickers=tickers,
        watchlist="--watchlist" in sys.argv,
        all_saved="--all-saved" in sys.argv,
    )
    payload = workspace_freshness(syms)
    print(format_freshness_console(payload))
    if "--json" in sys.argv:
        print(json.dumps(payload, indent=2, default=str))


def run_edge_scan_cmd():
    from src.app.phase12c_cli import run_edge_scan_cmd as _run
    _run()


def run_backtest_confidence_cmd():
    from src.app.phase12c_cli import run_backtest_confidence_cmd as _run
    _run()


def run_edge_dashboard_cmd():
    from src.app.phase12c_cli import run_edge_dashboard_cmd as _run
    _run()


def run_edge_journal_start_cmd():
    from src.app.phase12c_cli import run_edge_journal_start_cmd as _run
    _run()


def run_edge_journal_outcome_cmd():
    from src.app.phase12c_cli import run_edge_journal_outcome_cmd as _run
    _run()


def run_edge_journal_summary_cmd():
    from src.app.phase12c_cli import run_edge_journal_summary_cmd as _run
    _run()


def run_phase12c_report_cmd():
    from src.app.phase12c_cli import run_phase12c_report_cmd as _run
    _run()


def run_live_readiness_cmd():
    from src.app.phase12c_cli import run_live_readiness_cmd as _run
    _run()


def run_trading_intelligence_cmd():
    """Trading Intelligence V1 scan (research-only)."""
    from src.research.trading_intelligence import (
        format_trading_intelligence_console,
        run_trading_intelligence_scan,
    )

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    payload = run_trading_intelligence_scan(
        tickers=tickers,
        safe="--unsafe" not in sys.argv,
        notes=_parse_note_argv(),
    )
    print(format_trading_intelligence_console(payload))
    if "--json" in sys.argv:
        print(json.dumps(payload, indent=2, default=str))


def run_screenshot_readiness_check_cmd():
    """TERMINAL-7 — screenshot readiness validation."""
    from src.app.screenshot_readiness_check import (
        format_screenshot_readiness_console,
        run_screenshot_readiness_check,
    )

    report = run_screenshot_readiness_check()
    print(format_screenshot_readiness_console(report))
    print(f"\n{report.get('readiness_label')}")
    if report.get("readiness_label") == "NOT_READY":
        sys.exit(1)


def run_scenario_history_cmd():
    """Phase 12 — weekly outlook scenario history."""
    import json

    from src.research.scenario_history import (
        format_scenario_history_console,
        load_scenario_history,
        scenario_history_summary,
    )

    sym = _parse_single_ticker_argv()
    if "--json" in sys.argv:
        print(json.dumps({"summary": scenario_history_summary(sym), "rows": load_scenario_history(sym)}, indent=2, default=str))
    else:
        print(format_scenario_history_console(sym))


def run_phase12_report_cmd():
    """Phase 12 — operator workflow glue final report."""
    from src.app.phase12_report import write_phase12_report

    payload = write_phase12_report()
    print(f"Report: {payload.get('markdown')}")


def run_terminal7_report_cmd():
    """TERMINAL-7 — product polish final report."""
    from src.app.terminal7_report import write_terminal7_report

    payload = write_terminal7_report()
    paths = payload.get("report_paths") or {}
    print(f"✅ {paths.get('markdown')}")
    print(f"   Screenshot readiness: {payload.get('screenshot_readiness')}")


def run_terminal8_report_cmd():
    """TERMINAL-8 — AI research intelligence final report."""
    from src.app.terminal8_report import write_terminal8_report

    payload = write_terminal8_report()
    paths = payload.get("report_paths") or {}
    print(f"✅ {paths.get('markdown')}")
    print(f"   LLM configured: {payload.get('llm_configured')}")
    print(f"   Rules-only ready: {payload.get('rules_only_ready')}")


def run_ai_status_cmd():
    from src.app.ai_cli import run_ai_status_cmd as _run
    _run()


def run_ai_provider_health_cmd():
    from src.app.ai_cli import run_ai_provider_health_cmd as _run
    _run()


def run_ai_evidence_packet_cmd():
    from src.app.ai_cli import run_ai_evidence_packet_cmd as _run
    _run()


def run_ai_research_brief_cmd():
    from src.app.ai_cli import run_ai_research_brief_cmd as _run
    _run()


def run_ai_thesis_refresh_cmd():
    from src.app.ai_cli import run_ai_thesis_refresh_cmd as _run
    _run()


def run_ai_freshness_check_cmd():
    from src.app.ai_cli import run_ai_freshness_check_cmd as _run
    _run()


def run_ai_verify_output_cmd():
    from src.app.ai_cli import run_ai_verify_output_cmd as _run
    _run()


def run_ai_guardrail_check_cmd():
    from src.app.ai_cli import run_ai_guardrail_check_cmd as _run
    _run()


def run_ai_batch_review_cmd():
    from src.app.ai_cli import run_ai_batch_review_cmd as _run
    _run()


def run_ai_cost_report_cmd():
    from src.app.ai_cli import run_ai_cost_report_cmd as _run
    _run()


def run_ai_cache_clear_cmd():
    from src.app.ai_cli import run_ai_cache_clear_cmd as _run
    _run()


def run_ai_cache_status_cmd():
    from src.app.ai_cli import run_ai_cache_status_cmd as _run
    _run()


def run_ai_news_brief_cmd():
    from src.app.ai_cli import run_ai_news_brief_cmd as _run
    _run()


def run_ai_options_review_cmd():
    from src.app.ai_cli import run_ai_options_review_cmd as _run
    _run()


def run_ai_confluence_explain_cmd():
    from src.app.ai_cli import run_ai_confluence_explain_cmd as _run
    _run()


def run_supervisor_ai_status_cmd():
    from src.app.ai_cli import run_supervisor_ai_status_cmd as _run
    _run()


def run_supervisor_ai_review_cmd():
    from src.app.ai_cli import run_supervisor_ai_review_cmd as _run
    _run()


def run_demo_cleanup1_report_cmd():
    """DEMO-CLEANUP1 — demo readiness report before TERMINAL-6."""
    from src.app.demo_cleanup1_report import write_demo_cleanup1_report

    payload = write_demo_cleanup1_report()
    paths = payload.get("report_paths") or {}
    print(f"✅ {paths.get('markdown')}")
    print(f"   Ready for TERMINAL-6: {payload.get('ready_for_terminal6')}")


def run_docker_check_cmd():
    """TERMINAL-6 — verify Dockerfile and .dockerignore."""
    from src.app.docker_check import format_docker_check_console, run_docker_check

    report = run_docker_check()
    print(format_docker_check_console(report))


def run_auth_check_cmd():
    """TERMINAL-6 — optional private auth configuration."""
    from src.app.auth import format_auth_check_console, run_auth_check

    report = run_auth_check()
    print(format_auth_check_console(report))


def run_storage_check_cmd():
    """TERMINAL-6 — runtime storage paths and writability."""
    from src.app.storage import format_storage_check_console, run_storage_check

    report = run_storage_check()
    print(format_storage_check_console(report))


def run_deployment_health_cmd():
    """TERMINAL-6 — combined deployment health."""
    from src.app.deployment_health import format_deployment_health_console, run_deployment_health

    report = run_deployment_health()
    print(format_deployment_health_console(report))


def run_deployment_readiness_report_cmd():
    """TERMINAL-6 — deployment readiness report."""
    from src.app.deployment_health import run_deployment_readiness_report

    payload = run_deployment_readiness_report()
    paths = payload.get("report_paths") or {}
    print(f"✅ {paths.get('markdown')}")
    print(f"   Readiness: {payload.get('readiness_label')}")


def run_scheduler_status_cmd():
    """TERMINAL-6 — scheduler enabled/disabled status."""
    from src.app.scheduler import format_scheduler_status_console, get_scheduler_status

    print(format_scheduler_status_console(get_scheduler_status()))


def run_scheduler_run_once_cmd():
    """TERMINAL-6 — run safe lightweight scheduler jobs once."""
    from src.app.scheduler import run_scheduler_once

    safe = "--safe" in sys.argv or "-safe" in sys.argv
    result = run_scheduler_once(safe=safe)
    print(f"\n⏱️  SCHEDULER RUN — {result.get('status')}")
    for job in result.get("jobs_run") or []:
        print(f"  • {job.get('job')}: {job.get('status')}")


def run_supervisor_deployment_status_cmd():
    """TERMINAL-6 — supervisor deployment readiness."""
    from src.supervisor.deployment_status import format_supervisor_deployment_console, run_supervisor_deployment_status

    report = run_supervisor_deployment_status()
    print(format_supervisor_deployment_console(report))


def run_terminal6_report_cmd():
    """TERMINAL-6 — private deployment phase report."""
    from src.app.terminal6_report import write_terminal6_report

    payload = write_terminal6_report(pr11_merged=True)
    paths = payload.get("report_paths") or {}
    print(f"✅ {paths.get('markdown')}")
    print(f"   Readiness: {payload.get('deployment_readiness_label')}")


def run_supervisor_roadmap_cmd():
    """FULL TERMINAL — research terminal roadmap."""
    import json
    from src.supervisor.terminal_roadmap import build_terminal_roadmap

    print(json.dumps(build_terminal_roadmap(), indent=2, default=str))


def run_supervisor_next_action_cmd():
    """FULL TERMINAL — supervisor next best task."""
    import json
    from src.supervisor.terminal_roadmap import supervisor_next_action

    payload = supervisor_next_action()
    for a in payload.get("next_actions") or []:
        print(f"  [{a.get('priority')}] {a.get('action')}")
        print(f"    $ {a.get('command')}")


def run_full_terminal_report_cmd():
    """FULL TERMINAL — phase build report."""
    from src.app.full_terminal_report import run_full_terminal_report

    result = run_full_terminal_report()
    print(f"✅ {result.get('report_paths', {}).get('markdown')}")


def run_about_cmd():
    """STABILIZE-PR1 — ARCA product summary."""
    from src.app.about import format_about_console

    print(format_about_console())


def run_app_readiness_report_cmd():
    """STABILIZE-PR1 — dashboard + supervisor + ship mode readiness."""
    from src.app.app_readiness_report import format_app_readiness_console, run_app_readiness_report

    payload = run_app_readiness_report()
    print(format_app_readiness_console(payload))


def run_earnings_runup_study_cmd():
    """EARNINGS-RUNUP1 — historical pre/post earnings behavior study."""
    from src.research.earnings_runup_study import format_earnings_runup_console, run_earnings_runup_study

    ticker = (_parse_flag("--ticker") or "PLTR").upper()
    benchmark = (_parse_flag("--benchmark") or "QQQ").upper()
    window_raw = _parse_flag("--window", "30")
    try:
        window = int(window_raw)
    except (TypeError, ValueError):
        window = 30

    key_levels = None
    try:
        from src.app.research_dashboard import load_latest_research_records

        records, _, _ = load_latest_research_records()
        rec = next((r for r in records if str(r.get("ticker", "")).upper() == ticker), None)
        if rec:
            key_levels = rec.get("key_levels")
    except Exception:
        key_levels = None

    payload = run_earnings_runup_study(
        ticker,
        benchmark=benchmark,
        window=window,
        key_levels=key_levels,
    )
    print(format_earnings_runup_console(payload))


def _tv_equivalent_tickers() -> list:
    tickers = _parse_tickers_flag()
    if tickers:
        return tickers
    return _datafill_tickers()


def run_tv_equivalent_capabilities_cmd():
    """TV-MIRROR1 — TradingView-equivalent capability map report."""
    from src.data.tv_equivalent.run import write_capabilities_report

    paths = write_capabilities_report()
    print("✅ TV-equivalent capabilities report written")
    print(f"   MD: {paths.get('markdown')}")
    print(f"   JSON: {paths.get('json')}")


def run_refresh_tv_equivalent_data_cmd():
    """TV-MIRROR1 — refresh TradingView-equivalent caches from allowed providers."""
    from src.data.tv_equivalent.run import refresh_tv_equivalent_data

    tickers = _tv_equivalent_tickers()
    payload = refresh_tv_equivalent_data(tickers, safe=_datafill_safe_flag())
    print(payload.get("summary"))
    print(f"✅ Cache dir: data/cache/tv_equivalent/")


def run_tv_equivalent_coverage_cmd():
    """TV-MIRROR1 — TradingView-equivalent field coverage report."""
    from src.data.tv_equivalent.run import write_coverage_report

    ticker = _parse_flag("--ticker")
    latest = "--latest" in sys.argv
    payload = write_coverage_report(ticker=ticker.upper() if ticker else None, latest=latest)
    paths = payload.get("report_paths") or {}
    print(f"✅ Coverage report: {paths.get('markdown')}")


def run_tv_equivalent_run_cmd():
    """TV-MIRROR1 — full TradingView-equivalent pipeline."""
    from src.data.tv_equivalent.run import run_tv_equivalent_pipeline

    tickers = _tv_equivalent_tickers()
    payload = run_tv_equivalent_pipeline(tickers, safe=_datafill_safe_flag())
    paths = payload.get("report_paths") or {}
    print(f"✅ TV-MIRROR1 pipeline complete")
    print(f"   Report: {paths.get('markdown')}")


def run_market_summary_cmd():
    """PD1G — market summary from engine outputs."""
    from src.pro_dashboard.market_summary import format_market_summary_markdown, write_market_summary

    tickers = _parse_tickers_flag()
    payload = write_market_summary(tickers=tickers or None)
    print(format_market_summary_markdown(payload)[:2500])
    print(f"\n✅ Market summary: {payload.get('md_path')}")


def run_build_research_dossiers():
    """PD1E — build per-ticker research dossiers (local markdown)."""
    from src.pro_dashboard.research_dossiers import (
        build_research_dossiers_from_latest,
        format_dossiers_console,
    )

    dry_run = "--dry-run" in sys.argv or "--write" not in sys.argv
    limit = _parse_limit_flag()
    payload = build_research_dossiers_from_latest(dry_run=dry_run, limit=limit)
    print(format_dossiers_console(payload))
    if dry_run:
        print("✅ Dry run — add --write to write local dossier files.")


def run_sync_top5_dashboard():
    """PD1F — sync Top 5 page to Notion Command Center."""
    from src.integrations.notion_top5_dashboard import (
        format_top5_notion_console,
        sync_top5_dashboard_to_notion,
    )

    dry_run = "--dry-run" in sys.argv or "--sync" not in sys.argv
    top_n = _parse_top_flag(5)
    result = sync_top5_dashboard_to_notion(dry_run=dry_run, top_n=top_n)
    print(format_top5_notion_console(result))


def run_sync_research_dossiers():
    """PD1F — alias for sync-ticker-research-pages (Notion dossiers)."""
    run_sync_ticker_research_pages()


def run_professional_research_run():
    """PD1H — full professional research pipeline (backtest-first)."""
    from src.app.professional_research_run import (
        format_professional_run_console,
        run_professional_research_run,
    )

    result = run_professional_research_run()
    print(format_professional_run_console(result))
    if result.get("pipeline_status") == "FAIL":
        sys.exit(1)
    elif result.get("pipeline_status") == "WARNING":
        print("⚠️  Pipeline completed with WARNING — review analyst audit before promoting candidates.")


def run_full_cycle_run_cmd():
    """FULL-CYCLE1 — end-to-end datafill → scan → research → AI → Top 5 → dashboard validation."""
    from src.app.full_cycle import format_full_cycle_console, run_full_cycle

    result = run_full_cycle()
    print(format_full_cycle_console(result))
    if result.get("pipeline_status") == "FAIL":
        sys.exit(1)
    elif result.get("pipeline_status") == "WARNING":
        print("⚠️  Full cycle completed with WARNING — review evidence gates and blocker report.")


def run_build_risk_plans_cmd():
    """RISKPLAN1 / FULL-CYCLE1 — persist risk plans from latest scan records."""
    from src.research.build_risk_plans import build_risk_plans

    tickers = None
    if "--tickers" in sys.argv:
        tickers = _parse_ticker_list_argv()
    elif "--ticker" in sys.argv:
        tickers = [_parse_single_ticker_argv()]
    recompute = "--no-recompute" not in sys.argv
    result = build_risk_plans(tickers, recompute=recompute)
    print(f"✅ Risk plans processed: {result.get('tickers_processed')}")
    for row in result.get("results") or []:
        mark = "✅" if row.get("status") == "ok" else "⚠️"
        reason = "; ".join(row.get("missing_reason") or []) or "none"
        print(
            f"  {mark} {row.get('ticker')} — type={row.get('risk_plan_type')} "
            f"R/R={row.get('estimated_rr')} target={row.get('target_price')} ({reason})"
        )


def run_build_risk_plan_cmd():
    """Alias: build-risk-plan --ticker TICKER --latest"""
    run_build_risk_plans_cmd()


def run_dashboard_audit_cmd():
    """FULL-CYCLE1 — audit /research dashboard payloads and routes."""
    from src.app.dashboard_audit import run_dashboard_audit

    ticker = _parse_single_ticker_argv()
    payload = run_dashboard_audit(ticker=ticker)
    print(f"Dashboard audit: {payload.get('pipeline_status')}")
    for c in payload.get("missing_panels") or []:
        print(f"  ⚠️  {c.get('panel')}: {c.get('fix_command') or c.get('status')}")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_blocker_report_cmd():
    """FULL-CYCLE1 — summarize why candidates are blocked (does not weaken gates)."""
    from src.app.blocker_report import format_blocker_report_console, run_blocker_report

    payload = run_blocker_report(latest="--latest" in sys.argv or True)
    print(format_blocker_report_console(payload))


def run_system_status_report_cmd():
    """FULL-CYCLE1 — one-page system status (run this first)."""
    from src.app.system_status_report import format_system_status_console, run_system_status_report

    payload = run_system_status_report()
    print(format_system_status_console(payload))


def _parse_note_argv() -> str:
    argv = sys.argv
    if "--note" in argv:
        idx = argv.index("--note")
        if idx + 1 < len(argv):
            return argv[idx + 1]
    return ""


def run_journal_add_cmd():
    """JOURNAL1 — create research journal entry."""
    from src.research.outcome_journal import (
        create_from_ai_evaluation,
        create_from_company_research,
        create_from_latest,
        create_manual,
    )

    ticker = _parse_single_ticker_argv()
    try:
        if "--from-company-research" in sys.argv:
            result = create_from_company_research(ticker)
        elif "--from-ai-evaluation" in sys.argv:
            result = create_from_ai_evaluation(ticker)
        elif "--from-confluence" in sys.argv:
            from src.research.outcome_journal import create_from_confluence

            result = create_from_confluence(ticker)
        elif "--type" in sys.argv or ("--note" in sys.argv and "--from-latest" not in sys.argv):
            note = _parse_note_argv()
            rtype = "manual-thesis"
            if "--type" in sys.argv:
                idx = sys.argv.index("--type")
                if idx + 1 < len(sys.argv) and not sys.argv[idx + 1].startswith("-"):
                    rtype = sys.argv[idx + 1]
            result = create_manual(ticker, research_type=rtype, note=note)
        else:
            result = create_from_latest(ticker)
        entry = result.get("entry") or {}
        print(f"✅ Journal entry: {entry.get('journal_id')}")
        print(f"   Type: {entry.get('research_type')} · Status: {entry.get('status')}")
        report = result.get("report") or {}
        if report.get("markdown"):
            print(f"   Report: {report['markdown']}")
    except FileNotFoundError as exc:
        print(f"❌ {exc}")
        sys.exit(1)


def run_journal_list_cmd():
    """JOURNAL1 — list journal entries."""
    from src.research.outcome_journal import list_entries

    open_only = "--open" in sys.argv
    entries = list_entries(open_only=open_only)
    print(f"\nJOURNAL ENTRIES ({len(entries)})")
    for e in entries[:30]:
        out = e.get("outcome") or {}
        print(
            f"  · {e.get('ticker')} [{e.get('status')}] {e.get('research_type')} — "
            f"{out.get('outcome_label', '—')}"
        )


def run_journal_show_cmd():
    """JOURNAL1 — show ticker journal history."""
    from src.research.outcome_journal import show_ticker_journal

    ticker = _parse_single_ticker_argv()
    data = show_ticker_journal(ticker)
    print(f"\nJOURNAL — {ticker} ({data.get('count')} entries, {data.get('open_count')} open)")
    for e in data.get("entries") or []:
        out = e.get("outcome") or {}
        print(json.dumps({"id": e.get("journal_id"), "status": e.get("status"), "outcome": out.get("outcome_label")}, indent=2))


def run_journal_update_outcomes_cmd():
    """JOURNAL1 — update open journal outcomes from price data."""
    from src.research.outcome_tracker import update_outcomes

    safe = "--unsafe" not in sys.argv
    result = update_outcomes(safe=safe)
    print(f"✅ Updated {result.get('updated')} open entries")


def run_journal_earnings_review_cmd():
    """JOURNAL1 — earnings-linked journal outcome review."""
    from src.research.outcome_tracker import run_earnings_outcome_review

    ticker = _parse_single_ticker_argv()
    payload = run_earnings_outcome_review(ticker)
    paths = payload.get("report_paths") or {}
    print(f"✅ Earnings review for {ticker}")
    if paths.get("markdown"):
        print(f"   Report: {paths['markdown']}")


def run_journal_accuracy_report_cmd():
    """JOURNAL1 — system accuracy from journal outcomes."""
    from src.research.system_accuracy import format_accuracy_console, run_system_accuracy_report

    payload = run_system_accuracy_report()
    print(format_accuracy_console(payload))


def run_journal_score_validations_cmd():
    """Score logged weekly validation forecasts against later daily closes (writes derived files only)."""
    from src.learning.validation_outcomes import format_accuracy_console, run_scoring

    summary = run_scoring(write="--dry-run" not in sys.argv)
    print(format_accuracy_console(summary))


def run_journal_accuracy_discord_cmd():
    """Post the weekly forecast check to Discord once per ISO week (--force to resend; THESISIQ_ALERTS_DRY_RUN=1 to preview)."""
    from src.learning.validation_outcomes import ACCURACY_JSON, send_weekly_summary

    if not ACCURACY_JSON.is_file():
        print("No scored forecasts yet: run python main.py journal-score-validations first.")
        return
    summary = json.loads(ACCURACY_JSON.read_text(encoding="utf-8"))
    out = send_weekly_summary(summary, force="--force" in sys.argv)
    if out.get("embed") and out.get("reason") == "dry_run":
        print(out["embed"]["description"])
    print(f"Weekly forecast check {out['week']}: " + ("sent" if out.get("sent") else f"not sent ({out.get('reason')})"))


def run_refresh_indicators_cmd():
    """Refresh the 1D indicator cache from current bars (ARCA morning job, before anything reads it)."""
    from src.research.chart_indicators import refresh_indicator_cache

    tickers = [t.upper() for t in _parse_list_flag("--tickers", [])]
    if not tickers:
        print("Usage: python main.py refresh-indicators --tickers T1 T2 ...")
        sys.exit(2)
    failed = 0
    for t in tickers:
        r = refresh_indicator_cache(t, "1D")
        if r["status"] == "ok":
            print(f"{t} 1D indicators: bar {r['bar_date']} (was {r['previous_bar_date']}), ATR 14 {r['atr_14']:.4f}"
                  + (f", dropped forming bar {r['dropped_forming_bar']}" if r.get("dropped_forming_bar") else ""))
        else:
            failed += 1
            print(f"{t} 1D indicators NOT refreshed ({r['status']}); cache left as {r['previous_bar_date']}")
    sys.exit(1 if failed else 0)


def run_journal_validation_log_cmd():
    """7-day validation — log thesis/scenario baseline for watchlist ticker."""
    from src.learning.journal_scoring import format_validation_console, log_validation_entry

    ticker = _parse_single_ticker_argv()
    notes = _parse_note_argv()
    entry = log_validation_entry(ticker, notes=notes)
    print(format_validation_console(entry))


def run_dashboard_polish_check_cmd():
    """DASHBOARD-POLISH1 — verify command center panels are populated."""
    from src.app.dashboard_polish import run_dashboard_polish_check

    result = run_dashboard_polish_check()
    print(f"Dashboard polish: {result.get('pipeline_status')}")
    print(f"  Top 5: {result.get('top5_count')} · Manual review queue: {result.get('manual_review_count')} · AI eval: {result.get('ai_evaluated_count')}")
    for c in result.get("checks") or []:
        mark = "✅" if c.get("ok") else "⚠️"
        print(f"  {mark} {c.get('panel')}")
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_pr_ready_report_cmd():
    """PR-READY1 — generate pull-request readiness build report."""
    from src.app.pr_ready_report import run_pr_ready_report

    result = run_pr_ready_report()
    print(f"PR-READY1 — branch `{result.get('branch')}` → `{result.get('base_branch')}`")
    print(f"  Files changed vs main: {result.get('files_changed_count')}")
    for doc, ok in (result.get("docs_present") or {}).items():
        mark = "✅" if ok else "❌"
        print(f"  {mark} {doc}")
    paths = result.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_learning_loop_report_cmd():
    """JOURNAL1 — learning loop recommendations (no auto rule changes)."""
    from src.research.learning_loop import format_learning_loop_console, run_learning_loop_report

    payload = run_learning_loop_report()
    print(format_learning_loop_console(payload))


def _parse_single_ticker_argv(default: str = "PLTR") -> str:
    argv = sys.argv
    if "--ticker" in argv:
        idx = argv.index("--ticker")
        if idx + 1 < len(argv) and not argv[idx + 1].startswith("-"):
            return argv[idx + 1].upper()
    return default


def _parse_ticker_list_argv() -> list:
    argv = sys.argv
    if "--tickers" in argv:
        idx = argv.index("--tickers")
        out = []
        for arg in argv[idx + 1 :]:
            if arg.startswith("-"):
                break
            if arg.strip():
                out.append(arg.upper())
        if out:
            return out
    return [_parse_single_ticker_argv()]


def run_ai_research_evaluate_cmd():
    """AI-RESEARCH1 — evaluate company research packet (rules-only or optional LLM)."""
    from src.research.ai_research_evaluator import format_evaluate_console, run_ai_research_evaluate

    ticker = _parse_single_ticker_argv()
    mode = "rules-only"
    if "--llm" in sys.argv:
        mode = "llm"
    elif "--rules-only" not in sys.argv:
        mode = "auto"
    rebuild = "--rebuild-packet" in sys.argv
    try:
        result = run_ai_research_evaluate(ticker, mode=mode, rebuild_packet=rebuild)
        print(format_evaluate_console(result))
    except FileNotFoundError as exc:
        print(f"❌ {exc}")
        print(f"   Try: python main.py company-research-packet --ticker {ticker}")
        sys.exit(1)


def run_ai_research_batch_cmd():
    """AI-RESEARCH1 — batch evaluate multiple tickers."""
    from src.research.ai_research_evaluator import format_evaluate_console, run_ai_research_batch

    tickers = _parse_ticker_list_argv()
    mode = "rules-only" if "--rules-only" in sys.argv else ("llm" if "--llm" in sys.argv else "auto")
    batch = run_ai_research_batch(tickers, mode=mode)
    for r in batch.get("results") or []:
        print(format_evaluate_console(r))


def run_company_research_ai_run_cmd():
    """AI-RESEARCH1 — full company research + AI evaluation workflow."""
    from src.research.company_research_ai import format_company_ai_run_console, run_company_research_ai_run

    payload = run_company_research_ai_run()
    print(format_company_ai_run_console(payload))
    if payload.get("pipeline_status") == "FAIL":
        sys.exit(1)


def run_company_research_packet_cmd():
    """Build or refresh llm_research_packet.json for one ticker."""
    from src.research.company_research_ai import company_research_packet

    ticker = _parse_single_ticker_argv()
    try:
        result = company_research_packet(ticker)
        print(f"✅ Packet: {result.get('packet_path')}")
    except FileNotFoundError as exc:
        print(f"❌ {exc}")
        sys.exit(1)


def run_pro_dashboard_execution_report():
    """PD1I — professional dashboard execution verification report."""
    from src.app.pro_dashboard_execution_report import (
        format_pro_dashboard_markdown,
        write_pro_dashboard_report,
    )

    payload = write_pro_dashboard_report()
    print(format_pro_dashboard_markdown(payload)[:2000])
    print(f"\n✅ Report MD: {payload.get('md_path')}")
    print(f"✅ Report JSON: {payload.get('json_path')}")


def run_notion_pipeline_audit():
    """Audit Research Board export fill rates vs Notion schema and operating views."""
    from pathlib import Path

    from src.integrations.notion_pipeline_audit import (
        audit_latest_research_board_csv,
        format_pipeline_audit_console,
        run_notion_pipeline_audit,
    )

    verbose = "--verbose" in sys.argv
    path_arg = _parse_path_flag()
    try:
        if "--latest" in sys.argv or not path_arg:
            result = audit_latest_research_board_csv()
        else:
            result = run_notion_pipeline_audit(Path(path_arg))
        print(format_pipeline_audit_console(result, verbose=verbose))
        if result.passed:
            print("✅ Notion pipeline audit PASSED.")
        else:
            print("❌ Notion pipeline audit FAILED.")
            sys.exit(1)
    except FileNotFoundError as exc:
        print(f"❌ {exc}")


def run_notion_health():
    """Notion connection health snapshot (same token path as live sync)."""
    from src.integrations.notion_health import build_notion_health_report, format_notion_health_console

    canary = "--canary-write" in sys.argv
    print(format_notion_health_console(build_notion_health_report(canary_write=canary)))


def run_notion_agent_handoff():
    """Sync Agent Handoff page for Cursor ↔ Notion AI collaboration."""
    from pathlib import Path

    from src.integrations.notion_agent_handoff import (
        format_handoff_console,
        sync_agent_handoff_to_notion,
    )

    dry_run = "--sync" not in sys.argv
    inspect_page = _parse_flag("--inspect-page", "")
    result = sync_agent_handoff_to_notion(
        dry_run=dry_run,
        inspect_page_id=inspect_page or None,
    )
    print(format_handoff_console(result))
    if result.snapshot:
        out = Path(__file__).resolve().parent / "reports" / "notion_agent_handoff.md"
        out.write_text(result.snapshot.to_markdown(), encoding="utf-8")
        print(f"✅ Local copy: {out}")
    if result.page_url:
        print(f"✅ Notion page: {result.page_url}")


def run_notion_search():
    """Search Notion workspace visible to local NOTION_API_KEY."""
    from src.integrations.notion_sync_database import (
        NotionSyncConfigError,
        format_notion_search_console,
        search_notion_workspace,
    )

    query = _parse_flag("--query", "")
    if not query:
        print('Usage: python3 main.py notion-search --query "Research Board Sync"')
        return
    try:
        hits = search_notion_workspace(query)
        print(format_notion_search_console(hits, query=query))
    except NotionSyncConfigError as exc:
        print(f"❌ {exc}")


def run_create_notion_sync_database():
    """Create Research Board Sync database under dashboard page using local token."""
    from src.integrations.notion_sync_database import (
        NotionSyncConfigError,
        create_and_configure_sync_database,
        format_create_sync_database_console,
    )

    parent_page_id = _parse_flag("--parent-page-id", "")
    if not parent_page_id:
        print(
            "Usage: python3 main.py create-notion-sync-database "
            "--parent-page-id PAGE_ID [--write-env]"
        )
        return
    write_env = "--write-env" in sys.argv
    try:
        result = create_and_configure_sync_database(
            parent_page_id=parent_page_id,
            write_env=write_env,
        )
        print(format_create_sync_database_console(result))
        if result.env_updated:
            print("✅ .env updated with new NOTION_RESEARCH_DATABASE_ID")
    except NotionSyncConfigError as exc:
        print(f"❌ {exc}")


def run_notion_status():
    """Phase V3E — Notion sync status."""
    from src.integrations.notion_sync_status import build_notion_status, format_notion_status_console

    print(format_notion_status_console(build_notion_status()))


def run_dashboard_data():
    """Phase V3F — dashboard-ready JSON."""
    from src.app.dashboard_data import write_dashboard_data

    if "--latest" not in sys.argv:
        print("Usage: python main.py dashboard-data --latest")
        return
    path = write_dashboard_data()
    print(f"✅ Dashboard data: {path}")


def run_v3_report():
    """Phase V3G — V3 intelligence report."""
    from src.app.v3_validation_report import write_v3_intelligence_report

    paths = write_v3_intelligence_report()
    print(f"✅ V3 report: {paths['markdown_path']}")
    print(f"✅ V3 JSON:   {paths['json_path']}")


def run_calibration_report():
    """Phase V4A — outcome calibration report."""
    from src.learning.calibration_report import format_calibration_console, write_calibration_report

    paths = write_calibration_report()
    import json
    from pathlib import Path

    report = json.loads(Path(paths["json_path"]).read_text(encoding="utf-8"))
    print(format_calibration_console(report))
    print(f"✅ Calibration report: {paths['markdown_path']}")


def run_rule_suggestions():
    """Phase V4B — rule improvement suggestions (no auto-changes)."""
    from src.learning.rule_suggestions import build_rule_suggestions, format_rule_suggestions_console

    print(format_rule_suggestions_console(build_rule_suggestions()))


def run_ml_readiness():
    """Phase V4C — ML readiness audit (no training)."""
    from src.app.ml_readiness_audit import format_ml_readiness_console, write_ml_readiness_report

    paths = write_ml_readiness_report()
    import json
    from pathlib import Path

    report = json.loads(Path(paths["json_path"]).read_text(encoding="utf-8"))
    print(format_ml_readiness_console(report))
    print(f"✅ ML readiness: {paths['markdown_path']}")


def run_learning_review():
    """Phase V4D — non-ML learning review."""
    from src.learning.learning_review_v4 import format_learning_review_console, write_learning_review_report

    paths = write_learning_review_report()
    import json
    from pathlib import Path

    review = json.loads(Path(paths["json_path"]).read_text(encoding="utf-8"))
    print(format_learning_review_console(review))
    print(f"✅ Learning review: {paths['markdown_path']}")


def run_final_roadmap():
    """Phase V4E — final 100/10 roadmap report."""
    from src.app.final_roadmap_report import write_final_roadmap_report

    paths = write_final_roadmap_report()
    print(f"✅ Final roadmap: {paths['markdown_path']}")
    print(f"✅ Final JSON:    {paths['json_path']}")


def run_system_check():
    """Phase F — run self-test checks and write health reports."""
    from src.app.system_health import format_health_markdown, run_system_check as _run

    quick = "--quick" in sys.argv
    report = _run(
        live_data_probe=not quick,
        live_scan_smoke=not quick,
        run_unit_tests=not quick,
        quick=quick,
    )
    paths = report.get("report_paths") or {}
    print("\n🩺 SYSTEM CHECK" + (" (quick)" if quick else ""))
    print(f"Overall: {report.get('overall_status', 'UNKNOWN')}")
    print(f"tests_status: {report.get('tests_status')}")
    print(f"scan_status: {report.get('scan_status')}")
    print(f"backtest_status: {report.get('backtest_status')}")
    print(f"data_fetch_status: {report.get('data_fetch_status')}")
    print(f"polygon_status: {report.get('polygon_status')}")
    print(f"yahoo_ohlcv_status: {report.get('yahoo_ohlcv_status')}")
    print(f"yahoo_quote_status: {report.get('yahoo_quote_status')}")
    print(f"fallback_status: {report.get('fallback_status')}")
    print(f"latest_successful_source: {report.get('latest_successful_source')}")
    print(f"report_export_status: {report.get('report_export_status')}")
    print(f"analyst_reports_status: {report.get('analyst_reports_status')}")
    print(f"secrets_masking_status: {report.get('secrets_masking_status')}")
    print(f"recommended_next_fix: {report.get('recommended_next_fix')}")
    if paths.get("json"):
        print(f"✅ Health JSON: {paths['json']}")
    if paths.get("markdown"):
        print(f"✅ Health Markdown: {paths['markdown']}")
    if report.get("overall_status") != "PASS":
        print("\n" + format_health_markdown(report))


def run_fix_plan_cmd():
    """Phase F — read latest health report and print fix guidance."""
    from src.app.system_health import run_fix_plan

    run_fix_plan()


def run_import_quartr_notes(csv_path=None):
    from configs.quartr_research import QUARTR_TEMPLATE
    from src.strategy.quartr_research import (
        format_import_report,
        import_quartr_csv,
        merge_notes_into_store,
    )

    path = csv_path or str(QUARTR_TEMPLATE)
    if not Path(path).exists():
        print(f"❌ CSV not found: {path}")
        print(f"   Template: {QUARTR_TEMPLATE}")
        return
    try:
        notes, invalid = import_quartr_csv(path)
        merge_notes_into_store(notes)
        print(format_import_report(notes, invalid, csv_path=Path(path)))
        if notes:
            print("\n✅ Quartr notes saved. Re-run scan to attach to matching tickers.")
    except Exception as exc:
        print(f"❌ Import failed: {exc}")


def run_quartr_summary(ticker=None):
    from src.strategy.quartr_research import format_quartr_summary_console

    if not ticker:
        print("Usage: python main.py quartr-summary TICKER")
        return
    print(format_quartr_summary_console(ticker.upper()))


def run_catalyst_research(ticker=None):
    from src.earnings_intelligence.engine import format_earnings_intelligence_console

    if not ticker:
        print("Usage: python main.py catalyst-research TICKER")
        return
    print(format_earnings_intelligence_console(ticker.upper()))


def run_earnings_intelligence(ticker=None):
    from src.earnings_intelligence.engine import format_earnings_intelligence_console

    if not ticker:
        print("Usage: python main.py earnings-intelligence TICKER")
        return
    print(format_earnings_intelligence_console(ticker.upper()))


def run_earnings_intelligence_run_cmd():
    from src.earnings_intelligence.pipeline import run_earnings_intelligence_pipeline

    tickers = _parse_ticker_list_argv() if "--tickers" in sys.argv else None
    if not tickers:
        tickers = ["PLTR", "AMD", "NVDA", "META", "TSLA"]
    rebuild = "--rebuild-desks" in sys.argv
    payload = run_earnings_intelligence_pipeline(tickers, safe=_datafill_safe_flag(), rebuild_desks=rebuild)
    print(f"\n📋 {payload.get('title')}")
    for step in payload.get("steps") or []:
        print(f"  {step.get('step')}: {step.get('status')}")
    if payload.get("refresh_summary"):
        print(f"✅ {payload['refresh_summary']}")
    paths = payload.get("report_paths") or {}
    if paths.get("markdown"):
        print(f"✅ Report: {paths['markdown']}")


def run_weekly_review():
    """Phase G — generate weekly learning review from observations and idea bank."""
    from src.learning.weekly_review import format_weekly_review_markdown
    from src.learning.learning_loop import run_weekly_review as _run

    review = _run()
    paths = review.get("report_paths") or {}
    print("\n📚 WEEKLY LEARNING REVIEW (manual research review only)")
    print(review.get("summary"))
    if paths.get("json"):
        print(f"✅ Review JSON: {paths['json']}")
    if paths.get("markdown"):
        print(f"✅ Review Markdown: {paths['markdown']}")
    print("\n" + format_weekly_review_markdown(review))


def run_etfs():
    run_universe_scan("etfs")


def run_tradovate():
    run_universe_scan("tradovate")


def run_ninjatrader():
    run_universe_scan("ninjatrader")


def run_backtest_research_board():
    """Phase BT1 — Research Board historical backtest (validation lab)."""
    from src.app.validation_lab_cli import build_config_from_argv
    from src.backtest.validation_lab.research_board_backtest import (
        format_backtest_console,
        run_research_board_backtest,
        write_research_board_backtest_reports,
    )

    config = build_config_from_argv(default_tickers=["AMD", "NVDA", "PLTR", "UNH", "COIN", "TSLA"])
    payload = run_research_board_backtest(config)
    paths = write_research_board_backtest_reports(payload)
    print(format_backtest_console(payload))
    print(f"✅ Backtest JSON: {paths['json']}")
    if paths.get("csv"):
        print(f"✅ Backtest CSV:  {paths['csv']}")
    print(f"✅ Backtest MD:   {paths['markdown']}")


def run_walk_forward_validate_cmd():
    """Phase BT2 — Walk-forward validation."""
    from src.app.validation_lab_cli import build_config_from_argv
    from src.backtest.validation_lab.walk_forward import (
        format_walk_forward_console,
        run_walk_forward_validate,
        write_walk_forward_reports,
    )

    config = build_config_from_argv(default_tickers=["AMD", "NVDA", "PLTR", "UNH", "COIN", "TSLA"])
    if "--period" not in sys.argv:
        config.period = "2y"
    payload = run_walk_forward_validate(config)
    paths = write_walk_forward_reports(payload)
    print(format_walk_forward_console(payload))
    print(f"✅ Walk-forward JSON: {paths['json']}")
    print(f"✅ Walk-forward MD:   {paths['markdown']}")


def run_strategy_attribution_cmd():
    """Phase BT3 — Strategy component attribution."""
    from src.backtest.validation_lab.strategy_attribution import (
        format_attribution_console,
        run_strategy_attribution,
        write_strategy_attribution_reports,
    )

    payload = run_strategy_attribution()
    paths = write_strategy_attribution_reports(payload)
    print(format_attribution_console(payload))
    print(f"✅ Attribution JSON: {paths['json']}")


def run_failure_analysis_cmd():
    """Phase BT4 — Failure analysis engine."""
    from src.backtest.validation_lab.failure_analysis import (
        format_failure_console,
        run_failure_analysis,
        write_failure_analysis_reports,
    )

    payload = run_failure_analysis()
    paths = write_failure_analysis_reports(payload)
    print(format_failure_console(payload))
    print(f"✅ Failure analysis JSON: {paths['json']}")


def run_edge_discovery_cmd():
    """Phase BT5 — Edge discovery engine."""
    import json

    from src.backtest.validation_lab.common import find_latest_report
    from src.backtest.validation_lab.edge_discovery import (
        format_edge_console,
        run_edge_discovery,
        write_edge_discovery_reports,
    )

    walk_forward = None
    walk_forward_path = find_latest_report("walk_forward_validation")
    if walk_forward_path:
        try:
            loaded = json.loads(walk_forward_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                walk_forward = loaded
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            walk_forward = None
    payload = run_edge_discovery(walk_forward=walk_forward)
    paths = write_edge_discovery_reports(payload)
    print(format_edge_console(payload))
    print(f"✅ Edge discovery JSON: {paths['json']}")


def run_improve_research_rules_cmd():
    """Phase BT6 — Rule improvement suggestions (human approval required)."""
    from src.backtest.validation_lab.rule_improvements import (
        format_suggestions_console,
        run_rule_improvement_suggestions,
        write_rule_improvement_reports,
    )

    payload = run_rule_improvement_suggestions()
    paths = write_rule_improvement_reports(payload)
    print(format_suggestions_console(payload))
    print(f"✅ Rule suggestions JSON: {paths['json']}")


def run_apply_approved_rule_suggestions_cmd():
    """Phase BT7 — Approved rule change dry-run (no modifications)."""
    from src.backtest.validation_lab.approved_rule_dry_run import (
        apply_approved_rule_suggestions_dry_run,
        format_dry_run_console,
    )

    path = _parse_flag("--path")
    if "--dry-run" not in sys.argv:
        print("Usage: python main.py apply-approved-rule-suggestions --path reports/...json --dry-run")
        return
    payload = apply_approved_rule_suggestions_dry_run(path)
    print(format_dry_run_console(payload))


def run_validation_dashboard_data_cmd():
    """Phase BT8 — Validation dashboard JSON."""
    from src.backtest.validation_lab.validation_dashboard import write_validation_dashboard

    if "--latest" not in sys.argv:
        print("Usage: python main.py validation-dashboard-data --latest")
        return
    path = write_validation_dashboard()
    print(f"✅ Validation dashboard: {path}")


def run_validation_lab_report_cmd():
    """Final — Professional validation lab consolidated report."""
    from src.backtest.validation_lab.lab_report import (
        format_lab_report_console,
        write_validation_lab_report,
    )

    paths = write_validation_lab_report()
    import json
    from pathlib import Path

    report = json.loads(Path(paths["json"]).read_text(encoding="utf-8"))
    print(format_lab_report_console(report))
    print(f"✅ Validation lab report: {paths['markdown']}")


def run_strategy_factory_cmd():
    """S&P-first strategy discovery pipeline (runs scripts/mac/thesisiq_strategy_factory.sh)."""
    import subprocess
    from pathlib import Path

    script = Path(__file__).resolve().parent / "scripts" / "mac" / "thesisiq_strategy_factory.sh"
    if not script.exists():
        print(f"❌ Missing strategy factory script: {script}")
        return
    subprocess.run(["bash", str(script)], check=False)


def run_help():
    """Professional categorized CLI help."""
    from src.app.cli_help import format_help

    print(format_help())


def run_daily():
    """Safe daily research workflow — no auto Notion live sync."""
    from src.app.daily_workflow import format_daily_console, run_daily_workflow

    result = run_daily_workflow()
    print(format_daily_console(result))


def run_cache_ohlcv():
    """Cache historical OHLCV for reproducible validation."""
    from src.app.cache_ohlcv_cmd import format_cache_console, run_cache_ohlcv as _run

    payload = _run()
    print(format_cache_console(payload))


def run_data_sources():
    """List registered data sources and API key status (no secrets)."""
    from src.data.data_source_registry import build_data_sources_report, format_data_sources_console

    report = build_data_sources_report()
    print(format_data_sources_console(report))


def run_document_status():
    """Document/filing availability for tickers (manual + SEC hints)."""
    from src.data.document_source_manager import build_document_status
    import sys as _sys

    tickers = []
    for i, arg in enumerate(_sys.argv):
        if arg == "--tickers" and i + 1 < len(_sys.argv):
            tickers = [t.upper() for t in _sys.argv[i + 1].split()]
    if not tickers:
        tickers = ["AMD", "NVDA", "PLTR"]
    payload = build_document_status(tickers)
    print("\nDOCUMENT STATUS")
    for sym, info in (payload.get("tickers") or {}).items():
        sec = info.get("sec_filings") or {}
        print(
            f"  · {sym}: confidence={info.get('document_source_confidence')} "
            f"quartr={info.get('manual_quartr_notes_available')} "
            f"sec={sec.get('available')}"
        )
        if sec.get("latest_8k_date"):
            print(f"    SEC 8-K: {sec.get('latest_8k_date')} — {sec.get('latest_8k_description', '')[:60]}")
        for m in info.get("missing_document_inputs") or []:
            print(f"    missing: {m}")


def run_sec_filing_status():
    """SEC EDGAR filing context for one or more tickers."""
    from src.data_fetchers.sec_edgar_fetcher import fetch_sec_filing_context

    tickers = _parse_tickers_flag()
    if not tickers and len(sys.argv) > 2 and not sys.argv[2].startswith("-"):
        tickers = [sys.argv[2].upper()]
    if not tickers:
        print("Usage: python3 main.py sec-filing-status AAPL")
        print("   or: python3 main.py sec-filing-status --tickers AAPL NVDA PLTR")
        return
    print("\nSEC EDGAR FILING STATUS")
    for sym in tickers:
        ctx = fetch_sec_filing_context(sym, include_excerpt=True)
        print(f"  · {sym}: available={ctx.available} cik={ctx.cik or 'n/a'}")
        if ctx.latest_10k_date:
            print(f"    10-K: {ctx.latest_10k_date}")
        if ctx.latest_10q_date:
            print(f"    10-Q: {ctx.latest_10q_date}")
        if ctx.latest_8k_date:
            print(f"    8-K: {ctx.latest_8k_date} — {ctx.latest_8k_description or ''}")
        if ctx.management_tone_label != "Unknown":
            print(f"    tone/quality: {ctx.management_tone_label} / {ctx.earnings_quality_label}")
        if ctx.document_summary:
            print(f"    excerpt: {ctx.document_summary[:120]}…")
        if ctx.reason and not ctx.available:
            print(f"    reason: {ctx.reason}")


def run_clear_data_cache():
    """Remove OHLCV cache files older than N days."""
    from src.data_fetchers.ohlcv_cache import clear_cache_older_than

    days = 30
    for i, arg in enumerate(sys.argv):
        if arg == "--older-than" and i + 1 < len(sys.argv):
            try:
                days = int(sys.argv[i + 1].replace("d", ""))
            except ValueError:
                pass
    result = clear_cache_older_than(days)
    print(f"✅ Removed {result.get('count')} cache entries older than {days} days")


def run_data_intelligence_report():
    """Multi-source data intelligence report."""
    from src.app.data_intelligence_report import write_data_intelligence_report

    paths = write_data_intelligence_report()
    print(f"✅ Data intelligence report: {paths['markdown']}")
    print(f"✅ Data intelligence JSON:   {paths['json']}")


def run_data_status():
    """OHLCV cache and data source status."""
    from src.app.data_status_cmd import build_data_status, format_data_status_console

    print(format_data_status_console(build_data_status()))


def run_validation_summary():
    """Summarize latest validation lab reports."""
    from src.backtest.validation_lab.validation_summary import (
        build_validation_summary,
        format_validation_summary_console,
    )

    payload = build_validation_summary()
    print(format_validation_summary_console(payload))


def run_final_release_report():
    """Professional release freeze report."""
    from src.app.final_release_report import write_final_release_report

    paths = write_final_release_report()
    print(f"✅ Final release report: {paths['markdown']}")
    print(f"✅ Final release JSON:   {paths['json']}")


def run_weekly_brief():
    """WR1 — Weekly market research brief (local + optional Notion)."""
    from src.reports.weekly_research_brief import build_weekly_brief, write_weekly_brief_reports

    week = None
    tickers: list = []
    for i, arg in enumerate(sys.argv):
        if arg == "--week" and i + 1 < len(sys.argv):
            week = sys.argv[i + 1]
        if arg == "--tickers":
            tickers = [t.upper() for t in sys.argv[i + 1 :] if not t.startswith("-")]

    sync_notion = "--sync-notion" in sys.argv
    notion_dry_run = "--dry-run" in sys.argv
    force = "--force" in sys.argv
    no_openai = "--no-openai" in sys.argv
    no_news = "--no-news" in sys.argv
    parent_override = None
    for i, arg in enumerate(sys.argv):
        if arg == "--parent-page-id" and i + 1 < len(sys.argv):
            parent_override = sys.argv[i + 1]

    payload = build_weekly_brief(
        week=week,
        tickers=tickers or None,
        no_news=no_news,
        use_openai=not no_openai,
    )
    paths = write_weekly_brief_reports(payload)
    print(f"✅ Weekly brief MD:   {paths['markdown']}")
    print(f"✅ Weekly brief JSON: {paths['json']}")
    print(f"OpenAI used: {'yes' if payload.get('openai_used') else 'no'}")
    print(f"Title: {payload.get('title')}")

    if sync_notion:
        from src.integrations.notion_weekly_brief import sync_weekly_brief_to_notion

        try:
            result = sync_weekly_brief_to_notion(
                title=str(payload.get("title")),
                markdown_body=str(payload.get("markdown") or ""),
                dry_run=notion_dry_run,
                force=force,
                parent_page_id=parent_override,
            )
            print(result.message)
            if result.page_url:
                print(f"Notion URL: {result.page_url}")
            payload["notion_page_url"] = result.page_url
            Path(paths["json"]).write_text(
                json.dumps(
                    {k: v for k, v in payload.items() if k != "markdown"},
                    indent=2,
                    default=str,
                ),
                encoding="utf-8",
            )
        except Exception as exc:
            print(f"❌ Notion weekly brief: {exc}")
    elif "--dry-run" in sys.argv and "--sync-notion" not in sys.argv:
        print("Local brief only (use --sync-notion --dry-run to preview Notion target).")


def run_organize_reports():
    """Organize local reports/ archive + optional Notion dashboard (dry-run default)."""
    from src.app.reports_archive import organize_local_reports, write_reports_index

    dry_run = "--apply" not in sys.argv
    do_notion = "--notion" in sys.argv

    print("")
    print("REPORTS ORGANIZER")
    print(f"Mode: {'DRY RUN' if dry_run else 'APPLY (moves only — no deletes)'}")
    print("")

    local = organize_local_reports(dry_run=dry_run)
    index_path = write_reports_index(local_result=local)

    print(f"Kept in reports/ root: {len(local.kept_in_root)} files")
    print(f"To archive: {len(local.archived)} files")
    print(f"Review before deletion: {len(local.review)} files")
    if local.archived[:8]:
        print("Archive sample:")
        for a in local.archived[:8]:
            print(f"  · {a.path} → archive/{a.section}/ ({a.reason})")
    if local.errors:
        print("Errors:", local.errors)
    print(f"✅ Index: {index_path}")

    if do_notion:
        from src.integrations.notion_dashboard_organizer import (
            explain_notion_apply_contract,
            format_notion_dashboard_inventory_console,
            format_notion_organize_console,
            organize_notion_dashboard,
        )

        list_only = "--list-notion-dashboard" in sys.argv
        explain_apply = "--explain-apply" in sys.argv
        notion = organize_notion_dashboard(dry_run=dry_run)
        if list_only:
            print(
                format_notion_dashboard_inventory_console(
                    notion.dashboard_inventory,
                    dashboard_page_id=notion.dashboard_page_id,
                )
            )
        print(format_notion_organize_console(notion))
        if explain_apply:
            print(explain_notion_apply_contract(notion))
        import json

        manifest = Path(__file__).resolve().parent / "reports" / "notion_organize_manifest.json"
        manifest.write_text(json.dumps(notion.to_dict(), indent=2), encoding="utf-8")
        print(f"✅ Notion manifest: {manifest}")

    if dry_run:
        print("")
        print("Dry run complete. Re-run with --apply to move files.")
        if do_notion:
            print("Add --apply --notion to apply Notion page moves.")


def _parse_status_flag(default: str = "researched") -> str:
    if "--status" in sys.argv:
        idx = sys.argv.index("--status")
        if idx + 1 < len(sys.argv):
            return sys.argv[idx + 1]
    return default


def _parse_note_flag(default: str = "") -> str:
    if "--note" in sys.argv:
        idx = sys.argv.index("--note")
        if idx + 1 < len(sys.argv):
            return sys.argv[idx + 1]
    return default


def _parse_ticker_arg() -> Optional[str]:
    if "--ticker" in sys.argv:
        idx = sys.argv.index("--ticker")
        if idx + 1 < len(sys.argv):
            return sys.argv[idx + 1].upper()
    if len(sys.argv) > 2 and not sys.argv[2].startswith("-"):
        return sys.argv[2].upper()
    return None


def run_cost_model_report():
    """Transaction cost + slippage report from latest backtest."""
    from src.backtest.transaction_costs import build_cost_model_report, write_cost_model_report

    if build_cost_model_report().get("error"):
        print("⚠️  No latest research_board_backtest — run backtest-research-board first.")
        return
    paths = write_cost_model_report()
    print(f"✅ Cost model report: {paths['markdown']}")
    print(f"✅ Cost model JSON:   {paths['json']}")


def run_pit_fundamentals_status():
    """Point-in-time fundamentals disclosure status."""
    from src.data.point_in_time_fundamentals import build_pit_status, format_pit_console

    tickers = _parse_tickers_flag() or ["AMD", "NVDA", "PLTR"]
    payload = build_pit_status(tickers)
    print(format_pit_console(payload))


def run_options_realism_cmd():
    """Options chain realism checklist (manual review only)."""
    from src.options.options_realism import build_options_realism, format_options_realism_console

    ticker = _parse_ticker_arg() or "PLTR"
    payload = build_options_realism({"ticker": ticker})
    print(format_options_realism_console(payload))


def run_portfolio_sim():
    """Portfolio risk simulation — no execution."""
    from src.risk.portfolio_simulator import (
        _parse_weights,
        run_portfolio_simulation,
        write_portfolio_sim_report,
    )

    tickers = _parse_tickers_flag() or ["AMD", "NVDA", "PLTR"]
    payload = run_portfolio_simulation(tickers, weights=_parse_weights(sys.argv, tickers))
    paths = write_portfolio_sim_report(payload)
    print(payload.get("portfolio_risk_summary"))
    print(f"✅ Portfolio sim report: {paths['markdown']}")


def run_regime_diagnostics_cmd():
    """Regime-aware rule diagnostics from latest backtest."""
    from src.backtest.regime_rule_diagnostics import build_regime_diagnostics, write_regime_diagnostics_reports

    if build_regime_diagnostics().get("error"):
        print("⚠️  No latest backtest — run backtest-research-board first.")
        return
    paths = write_regime_diagnostics_reports()
    print(f"✅ Regime diagnostics: {paths['markdown']}")


def run_review_decision():
    """Log a manual research decision review."""
    from src.journal.decision_review import log_decision_review

    ticker = _parse_ticker_arg()
    if not ticker:
        print("Usage: python3 main.py review-decision TICKER --status watched --note \"...\"")
        return
    path = log_decision_review(
        ticker,
        _parse_status_flag("researched"),
        _parse_note_flag("manual review only"),
    )
    print(f"✅ Decision review logged: {path}")


def run_decision_summary_cmd():
    """Summarize decision review journal."""
    from src.journal.decision_review import (
        build_decision_summary,
        format_decision_summary_console,
        write_decision_summary_report,
    )

    payload = build_decision_summary()
    paths = write_decision_summary_report()
    print(format_decision_summary_console(payload))
    print(f"✅ Decision summary: {paths['markdown']}")


def run_security_audit_cmd():
    """Security and secrets hardening audit."""
    from src.app.security_audit import format_security_console, run_security_audit, write_security_audit_report

    payload = run_security_audit()
    paths = write_security_audit_report()
    print(format_security_console(payload))
    print(f"✅ Security audit: {paths['markdown']}")


def run_release_status_cmd():
    """Release version and milestone status."""
    from src.app.release_manager import build_release_status, format_release_status_console

    print(format_release_status_console(build_release_status()))


def run_changelog_cmd():
    """Show or create CHANGELOG.md."""
    from src.app.release_manager import ensure_changelog

    path = ensure_changelog()
    print(f"✅ Changelog: {path}")
    print(Path(path).read_text(encoding="utf-8")[:2000])


def run_professional_release_report_cmd():
    """Final professional release artifact (GAP 10)."""
    from src.app.professional_release_report import (
        build_professional_release_report,
        print_final_console,
        write_professional_release_report,
    )

    payload = build_professional_release_report()
    paths = write_professional_release_report()
    print(f"✅ Professional release report: {paths['markdown']}")
    print(f"✅ Professional release JSON:   {paths['json']}")
    print_final_console(payload)


def run_auto():
    flag = _parse_flag("--mode", None)
    if not flag and len(sys.argv) > 2:
        flag = sys.argv[2] if sys.argv[2].startswith("--") else None
    
    # Handle both --daemon and raw positional args
    for arg in sys.argv[2:]:
        if arg in ("--daemon", "--once", "--stop"):
            flag = arg
            break
    
    if flag == "--daemon":
        print("🚀 Starting auto-backtest daemon...")
        from src.app.auto_backtest import run_daemon
        run_daemon()
    elif flag == "--once":
        print("▶️  Running all automation tasks once...")
        from src.app.auto_backtest import run_all_once
        receipt = run_all_once()
        if not receipt.get("success", False):
            raise SystemExit(1)
    elif flag == "--stop":
        print("🛑 Sending stop signal to daemon...")
        from src.app.auto_backtest import create_stop_flag
        create_stop_flag()
    else:
        print("Usage: python main.py auto [--daemon | --once | --stop]")


def main():
    from src.config.settings import validate_config

    validate_config(exit_on_error=False)

    if len(sys.argv) >= 2 and sys.argv[1] in ("--help", "-h", "help"):
        banner()
        run_help()
        return

    banner()

    if len(sys.argv) < 2:
        print("Usage: python main.py <command>")
        print("Commands:")
        print("  arca-agent ...           Bounded ARCA research CLI (trial hold enforced)")
        print("  scan-opportunities       Primary broad opportunity scan (recommended)")
        print("                           Add --no-news --sync-notion for one-shot batch + Notion")
        print("  scan-universe NAME       Scan one category universe")
        print("  scan-all-universes       Scan all predefined universes")
        print("  export-research-board --latest  Export Research Board CSV from latest scan")
        print("  sync-research-board --latest   Push Research Board CSV to Notion (NS1)")
        print("  system-check [--quick]   Run health checks (quick = fast local check)")
        print("  continuous-improvement  Engine steward: bounded audits, proposals, and AI/rules review")
        print("                           --status | --check-only [--offline] | --max-actions N")
        print("  research-evals          Replay offline research guardrail contracts")
        print("  capability-watch        Check official AI release pages (weekly cache; --force)")
        print("  backtest-replay --ticker SYM  Verify sealed-input backtest reproducibility offline")
        print("  reliability-audit --ticker SYM  Verify sealed evidence + report every reliability gate")
        print("  relationship-audit     Source-bound cross-asset association audit (not causality)")
        print("  knowledge-pack-validate  Validate an inert NotebookLM knowledge pack + trusted registry")
        print("  trading-knowledge-status  Optional Notebook/Gemini trading-library status")
        print("  trading-knowledge-search --query TEXT  Citation-bound educational retrieval")
        print("  review-handoff         Build/optionally export a NOT_READY independent-review packet")
        print("  prospective-shadow      Audit, register/supersede, or --observe research-only shadow ledgers")
        print("  paper-research          Human-manual paper evidence: audit, status, register, lifecycle")
        print("  doctor                   Local env, deps, .env, API key status")
        print("  train --model random_forest  Train + register candidate only; never promotes")
        print("  auto --daemon|--once|--stop  Candidate-only weekly training scheduler")
        print("  help                     Categorized command help (recommended)")
        print("  daily                    Safe daily workflow (scan, export, session)")
        print("  workflow                 Short daily research command list (Phase S1)")
        print("  project-status           Project snapshot + V1/V2 readiness")
        print("  v1-report                V1 validation report (V1G)")
        print("  v2-report                V2 upgrade report")
        print("  research-session --latest  Research session report from latest watchlist")
        print("  log-outcome TICKER \"...\"  Log manual research outcome")
        print("  outcome-summary          Summarize logged outcomes")
        print("  compare-universes U1 U2   Compare two opportunity universes (V3)")
        print("  deep-dive TICKER         One-ticker research report (V3)")
        print("  pltr-context             PLTR vs driver universe context (V3)")
        print("  what-changed             Session-to-session diff (V3)")
        print("  notion-health              Notion connection health snapshot")
        print("  notion-pipeline-audit --latest  Export fill-rate vs Notion views (PASS/FAIL)")
        print("  notion-debug             Notion ID resolution debug (no secrets)")
        print("  notion-search --query Q  Search Notion pages/databases (local token)")
        print(
            "  create-notion-sync-database --parent-page-id ID [--write-env]  "
            "Create sync database"
        )
        print("  validate-notion-sync-schema [--show-views]  Verify Notion DB schema (required before live sync)")
        print("  repair-notion-sync-schema [--show-views]    Add missing Notion DB properties")
        print("  dashboard-data --latest  Dashboard-ready JSON (V3)")
        print("  v3-report                V3 intelligence report")
        print("  calibration-report       Outcome calibration (V4)")
        print("  rule-suggestions         Rule improvement suggestions (V4)")
        print("  ml-readiness             ML readiness audit — no training (V4)")
        print("  learning-review          Non-ML learning review (V4)")
        print("  final-roadmap            Final 100/10 roadmap report (V4)")
        print("  backtest-research-board  Research Board historical backtest (BT1)")
        print("  walk-forward-validate    Walk-forward validation (BT2)")
        print("  strategy-attribution     Strategy component attribution (BT3)")
        print("  strategy-inventory       Implemented strategies, prototypes, and validation blockers")
        print("  futures-data-audit [--probe]  ES/NQ datasets, provider access, and admission decision")
        print("  orb-fvg-spec             Frozen deterministic ES/NQ baseline specification")
        print("  futures-acquire [--start YYYY-MM-DD --end YYYY-MM-DD]  Contract minute dataset")
        print("  futures-admission [--manifest PATH]  Validate dataset, schedules, gaps, and rolls")
        print("  futures-orb-baseline     Frozen, unoptimized ORB+FVG historical replay")
        print("  futures-zero-trade-diagnostics  Zero-trade funnel and strategy compatibility")
        print("  failure-analysis         Failure analysis engine (BT4)")
        print("  edge-discovery           Edge discovery engine (BT5)")
        print("  improve-research-rules   Rule improvement suggestions (BT6)")
        print("  apply-approved-rule-suggestions --path FILE --dry-run  Rule dry-run (BT7)")
        print("  validation-dashboard-data --latest  Validation dashboard JSON (BT8)")
        print("  validation-lab-report    Professional validation lab report")
        print("  strategy-factory         S&P discovery → validate → watchlist transfer")
        print("  validation-summary       Summarize latest validation reports")
        print("  cache-ohlcv              Cache OHLCV for reproducible backtests")
        print("  data-status              OHLCV cache status")
        print("  data-sources             Data source registry")
        print("  document-status          Filing/manual document status")
        print("  data-intelligence-report Multi-source data quality report")
        print("  cost-model-report        Transaction cost / slippage (latest backtest)")
        print("  pit-fundamentals-status  Point-in-time fundamentals disclosure")
        print("  options-realism          Options chain realism checklist")
        print("  portfolio-sim            Portfolio risk simulation")
        print("  regime-diagnostics       Regime-aware rule diagnostics")
        print("  review-decision          Log manual decision review")
        print("  decision-summary         Decision journal summary")
        print("  security-audit           Secrets and token safety audit")
        print("  release-status           Version and release milestone")
        print("  changelog                Project changelog")
        print("  weekly-brief               Weekly market research brief (WR1)")
        print("  professional-release-report  Final professional release artifact")
        print("  final-release-report     Professional release freeze report")
        print("  fix-plan                 Read latest health report and suggest next fix")
        print("  weekly-review            Generate learning loop weekly review (Phase G)")
        print("  catalyst-research TICKER       Earnings Intelligence document (Quartr replacement)")
        print("  earnings-intelligence TICKER   Same — full automated earnings document")
        print("  earnings-intelligence-run --tickers T1 T2 [--rebuild-desks] [--safe]")
        print("  import-quartr-notes [CSV] Optional Quartr CSV override (high confidence)")
        print("  quartr-summary TICKER    Show stored manual Quartr override for a ticker")
        print("  research-qqq              QQQ orchestrator (market + macro + holdings)")
        print("  research-ticker --ticker SYM  Multi-ticker orchestrator + analyst network")
        print("  server                  Webhook server")
        print("  test                    System test")
        print("  macro                   Macro context only")
        print("  ticker SYM [--debug]     Price check for a symbol (--debug for Yahoo source detail)")
        print("  price-debug [TICKERS...] Verify Yahoo price source (default: SOXL AMD MU SPY QQQ)")
        print("  replay-import [CSV]     Import TradingView replay journal CSV")
        print("  replay-summary [CSV]    Summarize replay journal accuracy")
        print("  backtest-ticker --ticker SYM --strategy manifest-s-r   HTF S/R strategy backtest")
        print("  backtest-patterns --tickers PLTR AMD --period 6mo   Automated pattern backtest")
        print("  backtest-watchlist [--universe KEY] [--safe]        Batch backtest saved watchlist")
        print("  populate-workspace [--watchlist] [--safe] [--fast]  One-click workspace populate")
        print("  freshness [--watchlist] [--ticker SYM]              Desk artifact freshness")
        print("  gate-explain --ticker SYM [--profile strict]          Per-ticker gate explanation")
        print("  edge-scan [--universe KEY] [--all-universes]        Edge workflow scan")
        print("  edge-dashboard [--save-report]                      Low-stress morning dashboard")
        print("  backtest-confidence [--universe KEY] [--ticker SYM] Backtest confidence stats")
        print("  edge-journal-start --ticker SYM --setup \"…\"         Start edge journal entry")
        print("  edge-journal-outcome --ticker SYM --outcome win     Log journal outcome")
        print("  edge-journal-summary [--universe KEY]               Journal confidence summary")
        print("  trading-intelligence [--tickers T1 T2] [--json]     V1 Trading Intelligence scan")
        print("  phase12c-report                                     Phase 12C completion report")
        print("  live-readiness [--ticker SYM] [--universe KEY]    Retired route; canonical reliability only")
        print("  desk-inspection --ticker SYM | --universe KEY       Rules-only desk checklist")
        print("  analyst-synthesis --ticker SYM | --universe KEY    Historical pattern thesis synthesis")
        print("  pattern-accuracy --ticker PLTR --period 6mo         Single-ticker pattern stats")
        print("  setup-report --pattern triangle --period 6mo        Filtered setup report")
        print("  price-debug [TICKERS...] Verify Yahoo price source (default: SOXL AMD MU SPY QQQ)")
        return

    cmd = sys.argv[1].lower()
    cmds = {
        "research-qqq": run_qqq_research_cmd,
        "research-ticker": run_ticker_research_cmd,
        "server": run_server, "test": run_test,
        "train": run_train, "auto": run_auto,
        "macro": run_macro,
        "scan-universe": run_scan_universe, "scan-all-universes": run_scan_all_universes,
        "export-research-board": run_export_research_board,
        "import-watchlist-csv": run_import_watchlist_csv,
        "mac-workflow-status": run_mac_workflow_status,
        "scan-opportunities": run_scan_opportunities,
        "recover-watchlist": run_recover_watchlist,
        "system-check": run_system_check,
        "doctor": run_doctor,
        "fix-plan": run_fix_plan_cmd,
        "workflow": run_workflow,
        "project-status": run_project_status_cmd,
        "v1-report": run_v1_report,
        "v2-report": run_v2_report,
        "research-session": run_research_session,
        "log-outcome": run_log_outcome,
        "outcome-summary": run_outcome_summary,
        "compare-universes": run_compare_universes,
        "deep-dive": run_deep_dive,
        "pltr-context": run_pltr_context,
        "what-changed": run_what_changed,
        "analyst-audit": run_analyst_audit,
        "verify-fundamentals-logic": run_verify_fundamentals_logic,
        "verify-technical-logic": run_verify_technical_logic,
        "verify-pattern-logic": run_verify_pattern_logic,
        "evidence-report": run_evidence_report,
        "verify-analyst-engine": run_verify_analyst_engine,
        "source-health-check": run_source_health_check_cmd,
        "data-coverage-audit": run_data_coverage_audit_cmd,
        "fetch-gap-plan": run_fetch_gap_plan_cmd,
        "multi-source-check": run_multi_source_check_cmd,
        "source-agreement-report": run_source_agreement_report_cmd,
        "refresh-multi-source-data": run_refresh_multi_source_data_cmd,
        "datafill-baseline": run_datafill_baseline_cmd,
        "refresh-prices": run_refresh_prices_cmd,
        "refresh-market-context": run_refresh_market_context_cmd,
        "market-context-report": run_market_context_report_cmd,
        "market-pulse": run_market_pulse_cmd,
        "market-pulse-backtest": run_market_pulse_backtest_cmd,
        "market-movers": run_market_movers_cmd,
        "diagnose-price-data": run_diagnose_price_data_cmd,
        "diagnose-backtest-coverage": run_diagnose_backtest_coverage_cmd,
        "diagnose-risk-plan": run_diagnose_risk_plan_cmd,
        "risk-plan-report": run_risk_plan_report_cmd,
        "diagnose-options-chain": run_diagnose_options_chain_cmd,
        "diagnose-promotion-path": run_diagnose_promotion_path_cmd,
        "gate-explain": run_gate_explain_cmd,
        "strategy-calibration": run_strategy_calibration_cmd,
        "strategy-gate-audit": run_strategy_gate_audit_cmd,
        "sync-board-enrichment": run_sync_board_enrichment_cmd,
        "connect-research": run_connect_research_cmd,
        "riskplan1-deep-report": run_riskplan1_deep_report_cmd,
        "readiness-report": run_readiness_report_cmd,
        "fix-readiness-report": run_fix_readiness_report_cmd,
        "refresh-fundamentals": run_refresh_fundamentals_cmd,
        "refresh-sec-filings": run_refresh_sec_filings_cmd,
        "refresh-catalysts": run_refresh_catalysts_cmd,
        "refresh-earnings-history": run_refresh_earnings_history_cmd,
        "refresh-options-data": run_refresh_options_data_cmd,
        "refresh-pattern-backtests": run_refresh_pattern_backtests_cmd,
        "datafill-run": run_datafill_run_cmd,
        "datafill-build-report": run_datafill_build_report_cmd,
        "verify-data-edge": run_verify_data_edge_cmd,
        "dataedge-build-report": run_dataedge_build_report_cmd,
        "run-research-pipeline": run_research_pipeline,
        "source-handles": run_source_handles,
        "analyst-execution-controller-report": run_analyst_execution_controller_report,
        "rank-top-candidates": run_rank_top_candidates,
        "top5-dashboard": run_top5_dashboard,
        "market-summary": run_market_summary_cmd,
        "earnings-runup-study": run_earnings_runup_study_cmd,
        "earnings-runup-conditions": run_earnings_runup_conditions_cmd,
        "earnings-timing": run_earnings_timing_cmd,
        "chart-watch": run_chart_watch_cmd,
        "chart-events": run_chart_events_cmd,
        "chart-patterns": run_chart_patterns_cmd,
        "chart-indicators": run_chart_indicators_cmd,
        "chart-watch-loop": run_chart_watch_loop_cmd,
        "supervisor-status": run_supervisor_status_cmd,
        "supervisor-review": run_supervisor_review_cmd,
        "supervisor-plan": run_supervisor_plan_cmd,
        "supervisor-queue": run_supervisor_queue_cmd,
        "supervisor-daily": run_supervisor_daily_cmd,
        "auto-improve": run_auto_improve_cmd,
        "continuous-improvement": run_continuous_improvement_cmd,
        "research-evals": run_research_evals_cmd,
        "capability-watch": run_capability_watch_cmd,
        "ai-upgrade-scout": run_ai_upgrade_scout_cmd,
        "supervisor-proposals": run_supervisor_proposals_cmd,
        "supervisor-proposal-create": run_supervisor_proposal_create_cmd,
        "supervisor-proposal-approve": run_supervisor_proposal_approve_cmd,
        "implementation-gate": run_implementation_gate_cmd,
        "ship-mode-status": run_ship_mode_status_cmd,
        "demo-workflow": run_demo_workflow_cmd,
        "ticker-refresh": run_ticker_refresh_cmd,
        "ticker-full-report": run_ticker_full_report_cmd,
        "ticker-page-data": run_ticker_page_data_cmd,
        "weekly-expectancy": run_weekly_expectancy_cmd,
        "ticker-technicals": run_ticker_technicals_cmd,
        "ticker-patterns": run_ticker_patterns_cmd,
        "pattern-validity-report": run_pattern_validity_report_cmd,
        "strategy-backtest": run_strategy_backtest_cmd,
        "backtest-ticker": run_ticker_backtest_cmd,
        "backtest-watchlist": run_backtest_watchlist_cmd,
        "backtest-replay": run_backtest_replay_cmd,
        "reliability-audit": run_reliability_audit_cmd,
        "relationship-audit": run_relationship_audit_cmd,
        "knowledge-pack-validate": run_knowledge_pack_validate_cmd,
        "trading-knowledge-status": run_trading_knowledge_status_cmd,
        "trading-knowledge-search": run_trading_knowledge_search_cmd,
        "review-handoff": run_review_handoff_cmd,
        "prospective-shadow": run_prospective_shadow_cmd,
        "paper-research": run_paper_research_cmd,
        "populate-workspace": run_populate_workspace_cmd,
        "freshness": run_freshness_cmd,
        "edge-scan": run_edge_scan_cmd,
        "edge-dashboard": run_edge_dashboard_cmd,
        "backtest-confidence": run_backtest_confidence_cmd,
        "edge-journal-start": run_edge_journal_start_cmd,
        "edge-journal-outcome": run_edge_journal_outcome_cmd,
        "edge-journal-summary": run_edge_journal_summary_cmd,
        "trading-intelligence": run_trading_intelligence_cmd,
        "intelligence-scan": run_trading_intelligence_cmd,
        "phase12c-report": run_phase12c_report_cmd,
        "live-readiness": run_live_readiness_cmd,
        "desk-inspection": run_desk_inspection_cmd,
        "analyst-synthesis": run_analyst_synthesis_cmd,
        "strategy-match-scan": run_strategy_match_scan_cmd,
        "strategy-match-report": run_strategy_match_report_cmd,
        "ticker-risk-plan": run_ticker_risk_plan_cmd,
        "ticker-news": run_ticker_news_cmd,
        "ticker-thesis": run_ticker_thesis_cmd,
        "analyst-report": run_analyst_report_cmd,
        "analyst-consensus": run_analyst_consensus_cmd,
        "universe-list": run_universe_list_cmd,
        "universe-refresh": run_universe_refresh_cmd,
        "universe-scan": run_universe_scan_cmd,
        "universe-top-research": run_universe_top_research_cmd,
        "pattern-list": run_pattern_list_cmd,
        "pattern-add": run_pattern_add_cmd,
        "pattern-validate": run_pattern_validate_cmd,
        "ticker-chart": run_ticker_chart_cmd,
        "news-impact-report": run_news_impact_report_cmd,
        "universe-strategy-scan": run_universe_strategy_scan_cmd,
        "demo-screenshot-checklist": run_demo_screenshot_checklist_cmd,
        "options-chain": run_options_chain_cmd,
        "options-liquidity": run_options_liquidity_cmd,
        "options-research": run_options_research_cmd,
        "options-dte-review": run_options_dte_review_cmd,
        "options-opportunity-rank": run_options_opportunity_rank_cmd,
        "options-strategy-match": run_options_strategy_match_cmd,
        "options-watchlist": run_options_watchlist_cmd,
        "options-report": run_options_report_cmd,
        "options-universe-scan": run_options_universe_scan_cmd,
        "options-top-research": run_options_top_research_cmd,
        "supervisor-options-status": run_supervisor_options_status_cmd,
        "earnings-options-confluence": run_earnings_options_confluence_cmd,
        "setup-quality": run_setup_quality_cmd,
        "confluence-report": run_confluence_report_cmd,
        "confluence-scan": run_confluence_scan_cmd,
        "confluence-top": run_confluence_top_cmd,
        "supervisor-confluence-status": run_supervisor_confluence_status_cmd,
        "supervisor-next-research-action": run_supervisor_next_research_action_cmd,
        "journal-confluence-report": run_journal_confluence_report_cmd,
        "env-check": run_env_check_cmd,
        "server-check": run_server_check_cmd,
        "route-audit": run_route_audit_cmd,
        "app-health": run_app_health_cmd,
        "launch-check": run_launch_check_cmd,
        "launch": run_launch_cmd,
        "demo-mode": run_demo_mode_cmd,
        "supervisor-app-status": run_supervisor_app_status_cmd,
        "supervisor-demo-status": run_supervisor_demo_status_cmd,
        "terminal5-report": run_terminal5_report_cmd,
        "demo-cleanup1-report": run_demo_cleanup1_report_cmd,
        "terminal7-product-audit": run_terminal7_product_audit_cmd,
        "screenshot-readiness-check": run_screenshot_readiness_check_cmd,
        "terminal7-report": run_terminal7_report_cmd,
        "terminal8-report": run_terminal8_report_cmd,
        "ai-status": run_ai_status_cmd,
        "ai-provider-health": run_ai_provider_health_cmd,
        "ai-evidence-packet": run_ai_evidence_packet_cmd,
        "ai-research-brief": run_ai_research_brief_cmd,
        "ai-thesis-refresh": run_ai_thesis_refresh_cmd,
        "ai-freshness-check": run_ai_freshness_check_cmd,
        "ai-verify-output": run_ai_verify_output_cmd,
        "ai-guardrail-check": run_ai_guardrail_check_cmd,
        "ai-batch-review": run_ai_batch_review_cmd,
        "ai-cost-report": run_ai_cost_report_cmd,
        "ai-cache-clear": run_ai_cache_clear_cmd,
        "ai-cache-status": run_ai_cache_status_cmd,
        "ai-news-brief": run_ai_news_brief_cmd,
        "ai-options-review": run_ai_options_review_cmd,
        "ai-confluence-explain": run_ai_confluence_explain_cmd,
        "supervisor-ai-status": run_supervisor_ai_status_cmd,
        "supervisor-ai-review": run_supervisor_ai_review_cmd,
        "docker-check": run_docker_check_cmd,
        "auth-check": run_auth_check_cmd,
        "storage-check": run_storage_check_cmd,
        "deployment-health": run_deployment_health_cmd,
        "deployment-readiness-report": run_deployment_readiness_report_cmd,
        "scheduler-status": run_scheduler_status_cmd,
        "scheduler-run-once": run_scheduler_run_once_cmd,
        "supervisor-deployment-status": run_supervisor_deployment_status_cmd,
        "terminal6-report": run_terminal6_report_cmd,
        "supervisor-roadmap": run_supervisor_roadmap_cmd,
        "supervisor-next-action": run_supervisor_next_action_cmd,
        "full-terminal-report": run_full_terminal_report_cmd,
        "board-record": lambda: __import__("src.app.phase9_cli", fromlist=["run_board_record_cmd"]).run_board_record_cmd(),
        "board-sync": lambda: __import__("src.app.phase9_cli", fromlist=["run_board_sync_cmd"]).run_board_sync_cmd(),
        "board-health": lambda: __import__("src.app.phase9_cli", fromlist=["run_board_health_cmd"]).run_board_health_cmd(),
        "thesis-assistant": lambda: __import__("src.app.phase9_cli", fromlist=["run_thesis_assistant_cmd"]).run_thesis_assistant_cmd(),
        "daily-report": lambda: __import__("src.app.phase9_cli", fromlist=["run_daily_report_cmd"]).run_daily_report_cmd(),
        "watchlist": lambda: __import__("src.app.phase9_cli", fromlist=["run_watchlist_cmd"]).run_watchlist_cmd(),
        "phase9-report": lambda: __import__("src.app.phase9_cli", fromlist=["run_phase9_report_cmd"]).run_phase9_report_cmd(),
        "chart-refresh": lambda: __import__("src.app.phase10_cli", fromlist=["run_chart_refresh_cmd"]).run_chart_refresh_cmd(),
        "chart-status": lambda: __import__("src.app.phase10_cli", fromlist=["run_chart_status_cmd"]).run_chart_status_cmd(),
        "chart-timeframes": lambda: __import__("src.app.phase10_cli", fromlist=["run_chart_timeframes_cmd"]).run_chart_timeframes_cmd(),
        "chart-export": lambda: __import__("src.app.phase10_cli", fromlist=["run_chart_export_cmd"]).run_chart_export_cmd(),
        "technicals-refresh": lambda: __import__("src.app.phase10_cli", fromlist=["run_technicals_refresh_cmd"]).run_technicals_refresh_cmd(),
        "technicals-status": lambda: __import__("src.app.phase10_cli", fromlist=["run_technicals_status_cmd"]).run_technicals_status_cmd(),
        "pattern-scan": lambda: __import__("src.app.phase10_cli", fromlist=["run_pattern_scan_cmd"]).run_pattern_scan_cmd(),
        "pattern-status": lambda: __import__("src.app.phase10_cli", fromlist=["run_pattern_status_cmd"]).run_pattern_status_cmd(),
        "pattern-report": lambda: __import__("src.app.phase10_cli", fromlist=["run_pattern_report_cmd"]).run_pattern_report_cmd(),
        "pattern-qa": lambda: __import__("src.app.phase10_cli", fromlist=["run_pattern_qa_cmd"]).run_pattern_qa_cmd(),
        "ai-chart-review": lambda: __import__("src.app.phase10_cli", fromlist=["run_ai_chart_review_cmd"]).run_ai_chart_review_cmd(),
        "ai-chart-loop": lambda: __import__("src.app.phase10_cli", fromlist=["run_ai_chart_loop_cmd"]).run_ai_chart_loop_cmd(),
        "phase10-report": lambda: __import__("src.app.phase10_cli", fromlist=["run_phase10_report_cmd"]).run_phase10_report_cmd(),
        "phase11-report": lambda: __import__("src.app.phase11_report", fromlist=["write_phase11_reports"]).write_phase11_reports(),
        "scenario-history": run_scenario_history_cmd,
        "phase12-report": run_phase12_report_cmd,
        "about": run_about_cmd,
        "app-readiness-report": run_app_readiness_report_cmd,
        "tv-equivalent-capabilities": run_tv_equivalent_capabilities_cmd,
        "refresh-tv-equivalent-data": run_refresh_tv_equivalent_data_cmd,
        "tv-equivalent-coverage": run_tv_equivalent_coverage_cmd,
        "tv-equivalent-run": run_tv_equivalent_run_cmd,
        "earnings-intelligence": lambda: run_earnings_intelligence(sys.argv[2] if len(sys.argv) > 2 else None),
        "earnings-intelligence-run": run_earnings_intelligence_run_cmd,
        "earn-intel-run": run_earnings_intelligence_run_cmd,
        "build-research-dossiers": run_build_research_dossiers,
        "sync-research-dossiers": run_sync_research_dossiers,
        "professional-research-run": run_professional_research_run,
        "full-cycle-run": run_full_cycle_run_cmd,
        "build-risk-plans": run_build_risk_plans_cmd,
        "build-risk-plan": run_build_risk_plan_cmd,
        "dashboard-audit": run_dashboard_audit_cmd,
        "dashboard-polish-check": run_dashboard_polish_check_cmd,
        "pr-ready-report": run_pr_ready_report_cmd,
        "blocker-report": run_blocker_report_cmd,
        "system-status-report": run_system_status_report_cmd,
        "journal-add": run_journal_add_cmd,
        "journal-list": run_journal_list_cmd,
        "journal-show": run_journal_show_cmd,
        "journal-update-outcomes": run_journal_update_outcomes_cmd,
        "journal-earnings-review": run_journal_earnings_review_cmd,
        "journal-accuracy-report": run_journal_accuracy_report_cmd,
        "journal-validation-log": run_journal_validation_log_cmd,
        "refresh-indicators": run_refresh_indicators_cmd,
        "journal-score-validations": run_journal_score_validations_cmd,
        "journal-accuracy-discord": run_journal_accuracy_discord_cmd,
        "learning-loop-report": run_learning_loop_report_cmd,
        "ai-research-evaluate": run_ai_research_evaluate_cmd,
        "ai-research-batch": run_ai_research_batch_cmd,
        "company-research-ai-run": run_company_research_ai_run_cmd,
        "company-research-packet": run_company_research_packet_cmd,
        "pro-dashboard-execution-report": run_pro_dashboard_execution_report,
        "dashboard-data": run_dashboard_data,
        "v3-report": run_v3_report,
        "calibration-report": run_calibration_report,
        "rule-suggestions": run_rule_suggestions,
        "ml-readiness": run_ml_readiness,
        "learning-review": run_learning_review,
        "final-roadmap": run_final_roadmap,
        "backtest-research-board": run_backtest_research_board,
        "walk-forward-validate": run_walk_forward_validate_cmd,
        "strategy-attribution": run_strategy_attribution_cmd,
        "strategy-inventory": run_strategy_inventory_cmd,
        "futures-data-audit": run_futures_data_audit_cmd,
        "orb-fvg-spec": run_orb_fvg_spec_cmd,
        "futures-acquire": run_futures_acquire_cmd,
        "futures-admission": run_futures_admission_cmd,
        "futures-orb-baseline": run_futures_orb_baseline_cmd,
        "futures-zero-trade-diagnostics": run_futures_zero_trade_diagnostics_cmd,
        "failure-analysis": run_failure_analysis_cmd,
        "edge-discovery": run_edge_discovery_cmd,
        "improve-research-rules": run_improve_research_rules_cmd,
        "apply-approved-rule-suggestions": run_apply_approved_rule_suggestions_cmd,
        "validation-dashboard-data": run_validation_dashboard_data_cmd,
        "validation-lab-report": run_validation_lab_report_cmd,
        "strategy-factory": run_strategy_factory_cmd,
        "validation-summary": run_validation_summary,
        "help": run_help,
        "daily": run_daily,
        "cache-ohlcv": run_cache_ohlcv,
        "data-status": run_data_status,
        "data-sources": run_data_sources,
        "document-status": run_document_status,
        "sec-filing-status": run_sec_filing_status,
        "clear-data-cache": run_clear_data_cache,
        "data-intelligence-report": run_data_intelligence_report,
        "final-release-report": run_final_release_report,
        "cost-model-report": run_cost_model_report,
        "pit-fundamentals-status": run_pit_fundamentals_status,
        "options-realism": run_options_realism_cmd,
        "portfolio-sim": run_portfolio_sim,
        "regime-diagnostics": run_regime_diagnostics_cmd,
        "review-decision": run_review_decision,
        "decision-summary": run_decision_summary_cmd,
        "security-audit": run_security_audit_cmd,
        "release-status": run_release_status_cmd,
        "changelog": run_changelog_cmd,
        "professional-release-report": run_professional_release_report_cmd,
        "organize-reports": run_organize_reports,
        "weekly-brief": run_weekly_brief,
        "weekly-review": run_weekly_review,
        "import-quartr-notes": lambda: run_import_quartr_notes(
            sys.argv[2] if len(sys.argv) > 2 else None
        ),
    }

    if cmd == "ticker" and len(sys.argv) > 2:
        run_ticker(sys.argv[2])
    elif cmd == "price-debug":
        extra = [t.upper() for t in sys.argv[2:] if not t.startswith("-")]
        run_price_debug(extra or None)
    elif cmd == "replay-import":
        run_replay_import(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "replay-summary":
        run_replay_summary(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "backtest-patterns":
        run_backtest_patterns()
    elif cmd == "pattern-accuracy":
        run_pattern_accuracy()
    elif cmd == "setup-report":
        run_setup_report()
    elif cmd == "quartr-summary" and len(sys.argv) > 2:
        run_quartr_summary(sys.argv[2])
    elif cmd == "catalyst-research" and len(sys.argv) > 2:
        run_catalyst_research(sys.argv[2])
    elif cmd in cmds:
        try:
            cmds[cmd]()
        except KeyboardInterrupt:
            print("\nInterrupted.")
        except Exception as e:
            print(f"\n❌ Error: {e}")
            traceback.print_exc()
            raise SystemExit(1)
    else:
        print(f"Unknown command: {cmd}")


if __name__ == "__main__":
    main()
