from __future__ import annotations

import pandas as pd
from dataclasses import replace
from typing import Optional
from datetime import datetime, timedelta
from configs.branding import ENGINE_NAME, ENGINE_TAGLINE, LEGACY_PRODUCT_NOTE
from configs.research_labels import display_risk_gate_yes_no
from configs.settings import (
    SOXL_HOLDINGS,
    SOXL_TOP_10,
    SWING_CANDIDATES,
    INDEX_ETFS,
    get_scan_plan,
    ticker_scan_group,
    SOXL_QUICK_SCAN_TICKERS,
    SOXL_FULL_SCAN_TICKERS,
)
from src.data import YahooDataFetcher, MarketDataService, get_tv_fetcher
from src.data.market_data_service import enrich_record_with_market_data
from src.features import (
    IndicatorEngine,
    PatternEngine,
    MacroAnalyzer,
    SentimentAnalyzer,
    FVGAnalyzer,
    HTFStructureAnalyzer,
    OptionsAnalyzer,
)
from src.strategy_engine import get_legacy_scorer, get_rules_grader, ORBFVGStrategy
from src.integrations import SOXLExcelReporter
from src.journal import DecisionLogger, build_ticker_record, build_scan_summary, format_scan_summary_console
from src.journal.sentiment_fields import enrich_record_sentiment
from src.journal.backtest_context import enrich_record_with_backtest_context, format_backtest_context_console
from src.backtest.accuracy_lookup import AccuracyLookup
from configs.scan_performance import (
    DEFAULT_SCAN_OHLCV_PERIOD,
    FAST_SCAN_OHLCV_PERIOD,
    SCAN_TICKER_TIMEOUT_SEC,
)
from src.app.scan_timing import ScanSectionTimer
from src.ml.scan_helpers import OptionalMLResearch, is_ml_scan_enabled
from src.utils.time_bounded import call_with_timeout
from src.processors.price_sanity import (
    validate_ticker_price,
)
import gc
import time
import schedule
import time as tm

from src.utils.fd_guard import ensure_nofile_limit

"""
Daily Scan Orchestrator
Full scan, quick scan, ORB scan, live mode
Uses TradingView for real-time intraday, Yahoo for daily backup

Canonical location: ``src.app.daily_scan``
"""


class DailyScanner:
    def __init__(
        self,
        tickers=None,
        mode="full",
        *,
        verbose_console: bool = True,
        skip_news: bool = False,
        fast_mode: bool = False,
    ):
        self.mode = mode
        self.verbose_console = verbose_console
        self.skip_news = skip_news
        self.fast_mode = fast_mode
        self.fetcher = YahooDataFetcher()
        self.market_data = MarketDataService()
        self.tv_fetcher = None  # Lazy init
        self.indicator_engine = IndicatorEngine()
        self.pattern_engine = PatternEngine()
        self.scorer = get_legacy_scorer()
        self.rules_grader = get_rules_grader()
        self.decision_logger = DecisionLogger()
        self.htf_analyzer = HTFStructureAnalyzer()
        self.macro = MacroAnalyzer()
        self.sentiment = SentimentAnalyzer()
        self.fvg = FVGAnalyzer()
        self.ml_research = OptionalMLResearch()
        self.orb_strategy = ORBFVGStrategy()
        self.reporter = SOXLExcelReporter()

        if tickers is not None:
            self.tickers = tickers
            self.scan_sections = [("custom", "Custom Universe", list(tickers))]
        elif mode in ("quick", "verification"):
            self.scan_sections = get_scan_plan("quick")
            self.tickers = SOXL_QUICK_SCAN_TICKERS
        else:
            self.scan_sections = get_scan_plan("full")
            self.tickers = SOXL_FULL_SCAN_TICKERS

    def _market_data_status(self, indicators, df: pd.DataFrame) -> str:
        if indicators.price <= 0 or indicators.date == "N/A":
            return "missing"
        if df is None or df.empty:
            return "missing"
        try:
            last = df.index[-1]
            if hasattr(last, "to_pydatetime"):
                last = last.to_pydatetime()
            if getattr(last, "tzinfo", None):
                last = last.replace(tzinfo=None)
            if (datetime.now() - last).days > 4:
                return "stale"
        except Exception:
            pass
        return "available"

    def _scan_pause_seconds(self) -> float:
        if str(self.mode).startswith("universe:"):
            return 0.25
        return 1.0 if self.mode in ("quick", "verification") else 3.0

    def _get_tv(self):
        """Lazy init TradingView fetcher."""
        if self.tv_fetcher is None:
            self.tv_fetcher = get_tv_fetcher()
        return self.tv_fetcher

    def run(self, *, emit_legacy_summary: bool = True, verbose_console: Optional[bool] = None):
        vc = self.verbose_console if verbose_console is None else verbose_console
        universe_opportunity = str(self.mode).startswith("universe:")
        compact = universe_opportunity and not vc
        self._compact_failures: list[str] = []
        timer = ScanSectionTimer(enabled=universe_opportunity)

        if len(self.tickers) >= 20:
            old_soft, new_soft = ensure_nofile_limit(minimum=4096)
            if old_soft is not None and new_soft is not None and new_soft > old_soft:
                print(f"ℹ️  Raised open-file limit: {old_soft} → {new_soft}")

        if not compact:
            print(f"\n{'='*60}")
            print(f"{ENGINE_NAME.upper()} — {len(self.tickers)} tickers ({self.mode})")
            print(f"{'='*60}\n")

        self.market_data.clear_cache()
        try:
            from src.strategy.company_evaluation import clear_company_evaluation_cache
            from src.strategy.catalyst_intelligence import clear_catalyst_cache

            clear_company_evaluation_cache()
            clear_catalyst_cache()
        except Exception:
            pass
        if vc or not universe_opportunity:
            print("📡 Market data: unified OHLCV + live quote (Polygon if keyed, else Yahoo)\n")
        elif compact:
            print("📡 Market data: unified OHLCV + live quote\n")

        print("📊 Fetching macro context...")
        macro_ctx = self.macro.get_full_context()
        vix = macro_ctx.get("vix", 20)
        bias = self.macro.get_trading_bias(macro_ctx)
        print(f"   VIX: {vix} | Regime bias: {bias.upper()}")
        if str(self.mode).startswith("universe:"):
            print(f"   {ENGINE_TAGLINE}\n")
        else:
            print(f"   Legacy scan mode — use `python main.py scan-opportunities` for default broad scan\n")

        if is_ml_scan_enabled():
            print("ℹ️  Optional ML research enabled (predict-only, production model)")
            if not self.ml_research.available:
                self.ml_research._ensure_loaded()
            if self.ml_research.available:
                print(f"   Model: {self.ml_research.model_path}")
            else:
                print("   No production model loaded — ML columns will be empty")
            print()
        else:
            print("ℹ️  ML research disabled (rules-first scan). Enable: ENABLE_ML_SCAN=1\n")

        if self.skip_news:
            print("News/sentiment skipped (--no-news)" if not self.fast_mode else "News/sentiment skipped (--fast mode)")
            sentiment_data = self.sentiment.batch_sentiment(
                self.tickers, quiet=True, skip_news=True
            )
        else:
            if vc:
                print("📊 Fetching sentiment data...")
            elif compact:
                print("📊 Fetching sentiment data (compact)...")
            else:
                print("📊 Fetching sentiment data...")
            timer.start("sentiment fetch")
            sentiment_data = self.sentiment.batch_sentiment(self.tickers, quiet=compact)
            timer.finish("sentiment fetch")
        if vc:
            print()

        setups = []
        journal_records = []
        indicators_data = {}
        ml_results = {}
        total = len(self.tickers)
        counter = 0
        accuracy_lookup = AccuracyLookup.from_reports_dir("reports")
        if vc:
            if accuracy_lookup.available:
                print(f"📈 Backtest context: {accuracy_lookup.source}\n")
            else:
                print("📈 Backtest context: No backtest accuracy report found — run pattern backtest first.\n")
        elif compact:
            if accuracy_lookup.available:
                print(f"📈 Backtest context: {accuracy_lookup.source}")
            print(f"📊 Scanning {total} tickers (use --verbose for per-ticker detail)...\n")

        timer.start("market data fetch")
        ohlcv_period = FAST_SCAN_OHLCV_PERIOD if self.fast_mode else DEFAULT_SCAN_OHLCV_PERIOD
        for group_key, group_label, group_tickers in self.scan_sections:
            if vc:
                print(f"\n{'─'*60}")
                print(f"📂 {group_label.upper()} ({len(group_tickers)} tickers)")
                print(f"{'─'*60}")

            for ticker in group_tickers:
                counter += 1
                if vc:
                    print(f"[{counter}/{total}] {ticker}...")
                try:
                    snap = call_with_timeout(
                        lambda t=ticker, p=ohlcv_period: self.market_data.fetch(
                            t, period=p, interval="1d"
                        ),
                        SCAN_TICKER_TIMEOUT_SEC,
                        default=None,
                    )
                    if snap is None:
                        if vc:
                            print(f"   ⚠️  {ticker}: scan timed out ({SCAN_TICKER_TIMEOUT_SEC:.0f}s)")
                        else:
                            self._compact_failures.append(f"{ticker} (timeout)")
                        continue
                    df = snap.ohlcv
                    if df.empty:
                        if vc:
                            print(snap.console_failure_line())
                        else:
                            self._compact_failures.append(ticker)
                        continue

                    indicators = self.indicator_engine.calculate(df, ticker, "1D")
                    if snap.current_price and snap.current_price > 0:
                        indicators = replace(indicators, price=snap.current_price)

                    price_gate = validate_ticker_price(
                        df,
                        indicators,
                        ticker=ticker,
                        quote_price=snap.live_price,
                        quote_source=snap.live_quote_source,
                    )

                    indicators_data[ticker] = {
                        'price': indicators.price, 'ema_20': indicators.ema_20,
                        'ema_50': indicators.ema_50, 'ema_200': indicators.ema_200,
                        'rsi': indicators.rsi, 'macd': indicators.macd,
                        'macd_hist': indicators.macd_hist, 'bollinger_pct': indicators.bollinger_pct,
                        'stoch_k': indicators.stoch_k, 'vwap': indicators.vwap,
                        'atr': indicators.atr, 'support': indicators.support,
                        'resistance': indicators.resistance,
                        'data_status': price_gate.status,
                        'data_warnings': price_gate.warnings,
                        'price_source': price_gate.price_source,
                        'latest_close': price_gate.latest_close,
                        'current_price': price_gate.current_price,
                    }

                    patterns = self.pattern_engine.detect(df, ticker, "1D")
                    info = self.fetcher.get_info(ticker)

                    htf = None
                    try:
                        df_m = self.fetcher.get_data(ticker, "5y", "1mo")
                        df_w = self.fetcher.get_data(ticker, "2y", "1wk")
                        if not df.empty:
                            htf = self.htf_analyzer.analyze(ticker, df_m, df_w, df)
                    except Exception:
                        htf = None

                    ticker_sentiment = sentiment_data.get(ticker) if sentiment_data else None
                    market_status = (
                        "available"
                        if snap.data_freshness in ("realtime", "recent")
                        else ("stale" if snap.data_freshness == "stale" else self._market_data_status(indicators, df))
                    )
                    data_status = {
                        "market_data": market_status,
                        "news": ticker_sentiment.get("data_status", "missing") if ticker_sentiment else "missing",
                    }

                    rules_result = self.rules_grader.grade(
                        indicators,
                        htf=htf,
                        patterns=patterns,
                        macro_ctx=macro_ctx,
                        sentiment_data=ticker_sentiment,
                        data_status=data_status,
                    )

                    indicators_data[ticker]["data_status"] = price_gate.status
                    indicators_data[ticker]["data_warnings"] = price_gate.warnings

                    ml_result = self.ml_research.predict_research(ticker, df)
                    if is_ml_scan_enabled():
                        ml_results[ticker] = ml_result

                    setup = self.scorer.score(ticker, indicators, patterns, macro_ctx, info, sentiment_data)
                    setups.append(setup)

                    fvg_labels = []
                    try:
                        fvgs = self.fvg.detect_fvg(df, "1D")
                        fvg_labels = [
                            f"{f.fvg_type.value} {f.bottom:.2f}-{f.top:.2f}"
                            for f in fvgs[:3]
                            if not f.mitigated
                        ]
                    except Exception:
                        pass

                    scan_group = group_key if group_key != "custom" else ticker_scan_group(ticker)
                    record = build_ticker_record(
                        rules_result,
                        indicators,
                        patterns=patterns,
                        sentiment=ticker_sentiment,
                        macro_ctx=macro_ctx,
                        legacy_grade=setup.grade,
                        fair_value_gaps=fvg_labels,
                        ml_research=ml_result if is_ml_scan_enabled() else None,
                        scan_group=scan_group,
                        market_data_status=market_status,
                        price_gate=price_gate,
                        df=df,
                    )
                    record.update(enrich_record_sentiment(record, ticker_sentiment))
                    enrich_record_with_market_data(record, snap)
                    enrich_record_with_backtest_context(
                        record,
                        lookup=accuracy_lookup,
                        patterns=patterns,
                        indicators=indicators,
                    )
                    self.decision_logger.append_decision(record)
                    journal_records.append(record)

                    if vc:
                        ml = ml_results.get(ticker, {})
                        ml_str = ""
                        if is_ml_scan_enabled() and ml.get("model_trained"):
                            ml_str = (
                                f" | ML research: {ml.get('prediction', 'N/A')} "
                                f"({ml.get('up_probability', 0):.0%})"
                            )
                        print(
                            f"   ★ RULES {record['setup_label']} | {record['trade_bias'].upper()} | "
                            f"Data: {record['data_status']} | "
                            f"Freshness: {record.get('data_freshness', 'unknown')} | "
                            f"Price: ${record.get('current_price', 0):.2f} ({record.get('price_basis', 'n/a')}) | "
                            f"Risk: {record.get('risk_status', 'OK')} | "
                            f"Risk gate: {display_risk_gate_yes_no(record.get('trade_allowed_label', 'NO'))}"
                        )
                        if snap.live_price:
                            print(
                                f"   · Live {snap.live_price:.2f} via {snap.live_quote_source} "
                                f"(vs close {snap.quote_vs_close_pct or 0}%)"
                            )
                        if record["data_status"] == "BAD_DATA":
                            print(f"   ⛔ DATA BAD: {record['data_warnings'][0] if record.get('data_warnings') else 'invalid data'}")
                        elif record["data_status"] == "WARNING" and record.get("data_warnings"):
                            print(f"   ⚠️  DATA WARNING: {record['data_warnings'][0]}")
                        rp = record.get("risk_plan", {})
                        if rp.get("complete") or rp.get("invalidation_price") is not None:
                            rr = rp.get("risk_reward_ratio", "N/A")
                            print(
                                f"   · Stop: ${rp.get('invalidation_price', 'N/A')} "
                                f"({rp.get('invalidation_source', 'n/a')}, "
                                f"{rp.get('invalidation_quality', 'MISSING')}) | "
                                f"Target: ${rp.get('target_price', 'N/A')} "
                                f"({rp.get('target_source', 'n/a')}, "
                                f"{rp.get('target_quality', 'MISSING')})"
                            )
                            print(
                                f"   · R/R {rr} ({rp.get('rr_quality', 'BAD')}) | "
                                f"Risk: {record.get('risk_status', 'OK')} | "
                                f"Risk gate: {display_risk_gate_yes_no(record.get('trade_allowed_label', 'NO'))}"
                            )
                            if rp.get("complete"):
                                print(
                                    f"   · Size: max loss ${rp.get('max_dollar_risk', 0):.2f} | "
                                    f"position ${rp.get('position_value', 0):.2f}"
                                )
                        if not record.get("trade_allowed") and record.get("block_reasons"):
                            print(f"   · Blocked: {'; '.join(record['block_reasons'][:2])}")
                        print(
                            f"   · Legacy (Excel): {setup.grade} | Score {setup.score} | "
                            f"R/R {setup.risk_reward}{ml_str}"
                        )
                        if rules_result.risk_warning:
                            print(f"   ⚠️  {rules_result.risk_warning}")
                        if setup.pattern_list:
                            print(f"   Patterns: {', '.join(setup.pattern_list)}")
                        if patterns and any(p.confidence > 0.5 for p in patterns):
                            print(format_backtest_context_console(record))
                        elif not accuracy_lookup.available:
                            print(
                                "   Backtest context: No backtest accuracy report found — "
                                "run pattern backtest first."
                            )

                    time.sleep(self._scan_pause_seconds())
                    if len(self.tickers) >= 20:
                        gc.collect()

                except Exception as e:
                    if vc:
                        print(f"   ❌ Error analyzing {ticker}: {e}")
                    elif compact:
                        self._compact_failures.append(f"{ticker} (error)")

        if universe_opportunity:
            timer.finish("market data fetch")

        if compact and self._compact_failures:
            print(f"   ⚠️  Skipped: {', '.join(self._compact_failures)}")

        watchlist_path = None
        scan_summary = None
        if journal_records:
            vix_val = float(macro_ctx.get("vix", vix) if macro_ctx else vix)
            scan_summary = build_scan_summary(
                journal_records,
                macro_ctx=macro_ctx,
                vix=vix_val,
                accuracy_lookup=accuracy_lookup,
            )
            if vc:
                print(f"\n{'='*60}")
                print("WRITING RULES WATCHLIST & DECISION JOURNAL...")
                print(f"{'='*60}")
            watchlist_path = self.decision_logger.write_watchlist(
                journal_records,
                mode=self.mode,
                macro_ctx=macro_ctx,
                tickers_scanned=len(self.tickers),
                scan_summary=scan_summary,
            )
            if vc:
                print(f"✅ Watchlist: {watchlist_path}")
                print(f"✅ Journal:   {self.decision_logger.journal_path}")
            elif compact:
                print(f"✅ Watchlist + journal written")

        if vc or not universe_opportunity:
            print(f"\n{'='*60}")
            print("GENERATING EXCEL DASHBOARD...")
            print(f"{'='*60}")
        report_path = self.reporter.generate(
            setups,
            vix,
            macro_ctx,
            ml_results,
            indicators_data,
            sentiment_data,
            journal_records=journal_records,
        )
        if vc or not universe_opportunity:
            print(f"✅ Report saved: {report_path}")

        a_plus = sum(1 for s in setups if s.grade == "A+")
        a = sum(1 for s in setups if s.grade == "A")
        b = sum(1 for s in setups if s.grade == "B")
        rules_a = sum(1 for r in journal_records if r.get("setup_label") == "A")
        rules_b = sum(1 for r in journal_records if r.get("setup_label") == "B")
        rules_c = sum(1 for r in journal_records if r.get("setup_label") == "C")
        rules_nt = sum(1 for r in journal_records if r.get("setup_label") == "No Trade")
        data_ok = sum(1 for r in journal_records if r.get("data_status") == "OK")
        data_warn = sum(1 for r in journal_records if r.get("data_status") == "WARNING")
        data_bad = sum(1 for r in journal_records if r.get("data_status") == "BAD_DATA")
        risk_ok = sum(1 for r in journal_records if r.get("risk_status") == "OK")
        risk_warn = sum(1 for r in journal_records if r.get("risk_status") == "WARNING")
        risk_bad = sum(1 for r in journal_records if r.get("risk_status") == "BAD_RISK")
        trades_allowed = sum(1 for r in journal_records if r.get("trade_allowed"))

        print(f"\n📈 SCAN COMPLETE")
        universe_opportunity = str(self.mode).startswith("universe:")
        if universe_opportunity:
            print(
                f"   · Setup grades — A: {rules_a} | B: {rules_b} | C: {rules_c} | "
                f"Weak Evidence: {rules_nt}"
            )
            print(f"   · Legacy workbook grades — A+: {a_plus} | A: {a} | B: {b} | Total: {len(setups)}")
            print(f"   · Data gate — OK: {data_ok} | WARNING: {data_warn} | BAD_DATA: {data_bad}")
            print(f"   · Risk gate — OK: {risk_ok} | WARNING: {risk_warn} | BAD_RISK: {risk_bad}")
            print(f"   · Meets research criteria: {trades_allowed}")
        else:
            print(f"   ★ Rules (primary) — A: {rules_a} | B: {rules_b} | C: {rules_c} | No Trade: {rules_nt}")
            print(f"   · Legacy (Excel) — A+: {a_plus} | A: {a} | B: {b} | Total: {len(setups)}")
            print(f"   · Data gate — OK: {data_ok} | WARNING: {data_warn} | BAD_DATA: {data_bad}")
            print(f"   · Risk gate — OK: {risk_ok} | WARNING: {risk_warn} | BAD_RISK: {risk_bad}")
            print(f"   · Meets research criteria (risk gate passed): {trades_allowed}")

        if scan_summary and emit_legacy_summary:
            print(format_scan_summary_console(scan_summary))

        return {
            "legacy_setups": setups,
            "journal_records": journal_records,
            "watchlist_path": watchlist_path,
            "journal_path": str(self.decision_logger.journal_path),
            "excel_path": report_path,
            "scan_summary": scan_summary,
            "scan_timing_elapsed": dict(timer.elapsed),
        }

    def run_orb(self):
        """Opening Range Breakout + FVG scan using TradingView real-time data."""
        print(f"\n{'='*60}")
        print("ORB + FVG INTRADAY SCAN (TradingView Real-Time)")
        print(f"{'='*60}\n")

        tv = self._get_tv()
        orb_setups = []

        for ticker in self.tickers:
            print(f"Analyzing {ticker} ORB...")
            try:
                exchange = tv.get_exchange_for_ticker(ticker) if tv.tv else "NASDAQ"
                tf_data = {}

                # Try TradingView first
                if tv.tv:
                    tf_data = tv.get_multi_timeframe(ticker, exchange)

                df_15m = tf_data.get("15m", pd.DataFrame())
                df_1h = tf_data.get("1h", pd.DataFrame())
                df_daily = tf_data.get("1d", pd.DataFrame())

                # Fallback to Yahoo if TV fails
                if df_15m.empty or df_daily.empty:
                    print(f"   ⚠️  TV data missing, using Yahoo fallback...")
                    df_15m = self.fetcher.get_data(ticker, "5d", "15m")
                    df_daily = self.fetcher.get_data(ticker, "3mo", "1d")
                    df_1h = self.fetcher.get_data(ticker, "1mo", "1h")

                if df_15m.empty or df_daily.empty:
                    print(f"   ⚠️  No data available")
                    continue

                setup = self.orb_strategy.generate_setup(ticker, df_15m, df_daily, df_1h)
                orb_setups.append(setup)

                if setup.grade in ["A+", "A"]:
                    print(f"   🎯 {setup.grade} | {setup.direction.upper()} | Entry: ${setup.entry_price} | Stop: ${setup.stop_loss}")
                    print(f"      {setup.notes}")
                else:
                    print(f"   {setup.grade} | {setup.direction.upper()} | {setup.notes}")

                time.sleep(2)

            except Exception as e:
                print(f"   ❌ Error: {e}")

        print(f"\n📈 ORB SCAN COMPLETE")
        a_count = sum(1 for s in orb_setups if s.grade in ["A+", "A"])
        print(f"   A+/A Setups: {a_count} | Total: {len(orb_setups)}")

        if a_count > 0:
            print("\n🎯 TOP ORB SETUPS:")
            for s in sorted(orb_setups, key=lambda x: x.confidence, reverse=True):
                if s.grade in ["A+", "A"]:
                    print(f"   {s.ticker}: {s.direction.upper()} at ${s.entry_price} (conf: {s.confidence}%)")

        return orb_setups

    def run_structure(self):
        """Higher timeframe structure analysis."""

        print(f"\n{'='*60}")
        print("📊 HIGHER TIMEFRAME STRUCTURE ANALYSIS")
        print(f"{'='*60}\n")

        analyzer = HTFStructureAnalyzer()

        for ticker in self.tickers:
            print(f"\n{ticker}:")
            try:
                df_m = self.fetcher.get_data(ticker, "5y", "1mo")
                df_w = self.fetcher.get_data(ticker, "2y", "1wk")
                df_d = self.fetcher.get_data(ticker, "1y", "1d")

                if df_d.empty:
                    continue

                result = analyzer.analyze(ticker, df_m, df_w, df_d)

                print(f"   1M: {result.monthly_bias.upper()} | 1W: {result.weekly_bias.upper()} | 1D: {result.daily_bias.upper()}")
                print(f"   Overall: {result.overall_bias.upper()} | {result.premium_discount.upper()}")
                print(f"   Price: ${result.current_price} | Range: ${result.dealing_range_low} - ${result.dealing_range_high}")
                print(f"   Support: ${result.nearest_support} | Resistance: ${result.nearest_resistance}")
                print(f"   Key Levels: {', '.join(map(str, result.key_levels[:4]))}")
                print(f"   🎯 RECOMMENDATION: {result.recommendation}")

                time.sleep(1)
            except Exception as e:
                print(f"   ⚠️  Error: {e}")

    def run_swing(self):
        """3-6 month options analysis."""

        print(f"\n{'='*60}")
        print("🎯 SWING OPTIONS ANALYSIS (3-6 Month LEAPS/Calls)")
        print(f"{'='*60}\n")

        analyzer = OptionsAnalyzer()

        for ticker in SWING_CANDIDATES:
            print(f"\n{ticker}:")
            try:
                df = self.fetcher.get_data(ticker, "1y", "1d")
                if df.empty:
                    continue

                metrics = analyzer.analyze(ticker, df, trade_type="leaps")

                print(f"   Price: ${metrics.current_price} | IV Rank: {metrics.iv_rank}%")
                print(f"   Expected 6M Move: ${metrics.expected_move_30d * 3:.0f} ({metrics.expected_move_pct * 3:.0f}%)")
                print(f"   Suggested Strike: ${metrics.strike_suggestion} (Delta ~0.70 ITM)")
                print(f"   Optimal Expiration: {metrics.optimal_expiration}")
                print(f"   Strategy: {metrics.recommendation}")
                print(f"   {metrics.notes}")

                time.sleep(1)
            except Exception as e:
                print(f"   ⚠️  Error: {e}")

    def run_options_daytrade(self):
        """0DTE/daytrade options analysis."""

        print(f"\n{'='*60}")
        print("⚡ DAYTRADE OPTIONS ANALYSIS (0DTE/1DTE)")
        print(f"{'='*60}\n")

        analyzer = OptionsAnalyzer()
        all_tickers = list(SOXL_TOP_10) + list(INDEX_ETFS.keys())

        for ticker in all_tickers:
            print(f"\n{ticker}:")
            try:
                df = self.fetcher.get_data(ticker, "5d", "15m")
                if df.empty:
                    df = self.fetcher.get_data(ticker, "1mo", "1d")

                metrics = analyzer.analyze(ticker, df, trade_type="daytrade")

                print(f"   Price: ${metrics.current_price} | IV Rank: {metrics.iv_rank}%")
                print(f"   Expected Daily Move: ${metrics.expected_move_30d / 6:.2f} ({metrics.expected_move_pct / 5:.1f}%)")
                print(f"   Suggested Strike: ${metrics.strike_suggestion} (Delta ~0.30 OTM)")
                print(f"   Optimal Expiration: {metrics.optimal_expiration}")
                print(f"   Strategy: {metrics.recommendation}")

                time.sleep(1)
            except Exception as e:
                print(f"   ⚠️  Error: {e}")


def quick_scan():
    print(f"\n⚡ LEGACY QUICK SCAN — prefer `python main.py scan-opportunities`")
    scanner = DailyScanner(mode="quick")
    return scanner.run()


def orb_scan():
    print("\n🔴 ORB SCAN — SOXL-focused universe")
    scanner = DailyScanner(tickers=SOXL_QUICK_SCAN_TICKERS, mode="orb")
    return scanner.run_orb()


def structure_scan():
    scanner = DailyScanner(tickers=SOXL_HOLDINGS, mode="structure")
    return scanner.run_structure()


def swing_scan():
    scanner = DailyScanner(mode="swing")
    return scanner.run_swing()


def options_scan():
    scanner = DailyScanner(mode="options")
    return scanner.run_options_daytrade()


def live_mode():
    print("\n🔴 LIVE MODE - Refreshing every 5 minutes")
    print("Press Ctrl+C to stop\n")

    def job():
        quick_scan()

    schedule.every(5).minutes.do(job)
    job()

    while True:
        schedule.run_pending()
        tm.sleep(1)