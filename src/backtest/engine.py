"""
Backtesting Engine v3.0 — Realistic Portfolio Simulation

Changes from v2:
- Proper position sizing (20% equity per trade, max 2 positions)
- Compounding returns via daily equity curve
- Tracks open positions across days (no double-counting)
- Realistic Sharpe and max drawdown from portfolio value series
- Respects min_grade filter correctly
"""

import pandas as pd
import numpy as np
from dataclasses import dataclass, replace
from typing import List, Dict, Optional
from datetime import datetime

from src.processors.setup_scorer import SOXLSetupScorer
from src.processors.patterns import PatternEngine
from configs.settings import MAX_POSITION_PCT


@dataclass
class BacktestTrade:
    ticker: str
    entry_date: str
    exit_date: str
    direction: str
    entry_price: float
    exit_price: float
    pnl_pct: float
    pnl_dollar: float
    holding_days: int
    exit_reason: str
    grade: str
    position_size: float


class BacktestEngine:
    GRADE_RANK = {"A+": 5, "A": 4, "B": 3, "C": 2, "D": 1}

    def __init__(self, min_grade="A+", max_days=5, stop_pct=0.08, target_pct=0.20,
                 initial_capital=100_000.0):
        if min_grade != "A+":
            raise ValueError("The legacy strategy is A+ only")
        self.min_grade = min_grade
        self.max_days = max_days
        self.stop_pct = stop_pct
        self.target_pct = target_pct
        self.skip_tickers = ["NVDA"]
        self.max_positions = 2
        self.initial_capital = initial_capital
        self.position_pct = MAX_POSITION_PCT  # 20% default
        self.patterns = PatternEngine()
        self.cost_bps_per_side = 10.0

    def simulate(self, ticker: str, df: pd.DataFrame, indicator_engine, scorer) -> List[BacktestTrade]:
        return self.simulate_portfolio({ticker.upper(): df}, indicator_engine, scorer)

    def simulate_portfolio(self, frames, indicator_engine, scorer):
        """Shared capital, global two-position cap, prior-close A+ signals."""
        from src.backtest.execution import validate_ohlcv, net_pnl

        self.simulation_errors = []
        frames = {t: validate_ohlcv(df) for t, df in frames.items()
                  if t.upper() not in self.skip_tickers and len(df) >= 201}
        indexed = {t: {str(stamp)[:10]: i for i, stamp in enumerate(df.index)} for t, df in frames.items()}
        dates = sorted(set(d for ids in indexed.values() for d in ids))
        trades, positions, curve = [], [], []
        cash = self.initial_capital
        fee = self.cost_bps_per_side/10000
        evaluation_start = min((str(df.index[200])[:10] for df in frames.values()), default="")
        evaluation_start = max(evaluation_start, getattr(self, "evaluation_start", ""))

        def mark(position, date, field):
            df = frames[position["ticker"]]
            idx = indexed[position["ticker"]].get(date)
            price = float(df[field].iloc[idx]) if idx is not None else position["last_price"]
            direction = "bullish" if position["direction"] == "long" else "bearish"
            profit = net_pnl(position["entry"], price, direction, self.cost_bps_per_side)[0]*position["shares"]
            return position["size"]+profit

        for date in dates:
            # Orders at today's open only use yesterday's completed indicators.
            for ticker in sorted(frames):
                i = indexed[ticker].get(date)
                if date < evaluation_start or i is None or i < 200 or len(positions) >= self.max_positions:
                    continue
                history = frames[ticker].iloc[:i]
                try:
                    indicators = indicator_engine.calculate(history, ticker, "1D")
                    detected = self.patterns.detect(history, ticker, "1D")
                    setup = scorer.score(ticker, indicators, detected, None, None)
                    trend = indicators.trend
                    if setup.grade != "A+" or indicators.atr <= 0 or trend not in ("bullish", "strong_bullish", "bearish", "strong_bearish"):
                        continue
                    direction = "long" if "bullish" in trend else "short"
                    sign = 1 if direction == "long" else -1
                    entry = float(frames[ticker].Open.iloc[i])
                    stop, target = entry-sign*2*indicators.atr, entry+sign*3*indicators.atr
                    if min(stop, target) <= 0:
                        continue
                    equity = cash + sum(mark(p, date, "Open") for p in positions)
                    size = min(cash, max(0, equity*self.position_pct))
                    if size <= 0:
                        continue
                    cash -= size
                    positions.append({"ticker": ticker, "entry_idx": i, "entry_date": date, "entry": entry,
                                      "stop": stop, "target": target, "direction": direction, "peak": entry,
                                      "size": size, "shares": size/(entry*(1+fee)), "last_price": entry})
                except Exception as exc:
                    self.simulation_errors.append({
                        "ticker": ticker,
                        "date": date,
                        "error_type": type(exc).__name__,
                        "message": str(exc),
                    })
                    continue
            remaining = []
            for pos in positions:
                ticker = pos["ticker"]
                i = indexed[ticker].get(date)
                if i is None:
                    remaining.append(pos)
                    continue
                bar = frames[ticker].iloc[i]
                op, high, low, close = (float(bar[k]) for k in ("Open", "High", "Low", "Close"))
                long = pos["direction"] == "long"
                stop, target = pos["stop"], pos["target"]
                price = reason = None
                if (long and op <= stop) or (not long and op >= stop):
                    price, reason = op, "gap_stop"
                elif (long and op >= target) or (not long and op <= target):
                    price, reason = target, "target_conservative_gap"
                elif (long and low <= stop) or (not long and high >= stop):
                    price, reason = stop, "trailing" if pos.get("trail_active") else "stop"
                elif (long and high >= target) or (not long and low <= target):
                    price, reason = target, "target"
                elif i-pos["entry_idx"]+1 >= self.max_days:
                    price, reason = close, "time"
                elif i == len(frames[ticker])-1:
                    price, reason = close, "end_of_data"
                if price is not None:
                    profit = net_pnl(pos["entry"], price, "bullish" if long else "bearish", self.cost_bps_per_side)[0]*pos["shares"]
                    cash += pos["size"]+profit
                    trades.append(BacktestTrade(ticker, pos["entry_date"], date, pos["direction"], pos["entry"], price,
                                               profit/pos["size"]*100, profit, i-pos["entry_idx"]+1, reason, "A+", pos["size"]))
                else:
                    pos["last_price"] = close
                    if long:
                        pos["peak"] = max(pos["peak"], high)
                        if pos["peak"] >= pos["entry"]*1.10:
                            pos["stop"] = max(stop, pos["entry"]*(1+fee)/(1-fee), pos["peak"]*.95)
                            pos["trail_active"] = True
                    else:
                        pos["peak"] = min(pos["peak"], low)
                        if pos["peak"] <= pos["entry"]*.90:
                            pos["stop"] = min(stop, pos["entry"]*(1-fee)/(1+fee), pos["peak"]*1.05)
                            pos["trail_active"] = True
                    remaining.append(pos)
            positions = remaining
            if date >= evaluation_start:
                curve.append({"date": date, "equity": cash+sum(mark(p, date, "Close") for p in positions),
                              "open_positions": len(positions)})
        self.equity_curve = curve
        self._simulated_trades = trades
        return trades

    def metrics(self, trades: List[BacktestTrade]) -> Dict:
        if not trades:
            return {
                "trades": 0, "win_rate": None, "profit_factor": None,
                "total_return_pct": 0, "total_return_dollar": 0,
                "sharpe_ratio": None, "max_drawdown_pct": 0,
                "avg_win": 0, "avg_loss": 0,
                "max_win": 0, "max_loss": 0,
                "trailing_exits": 0,
                "grade_distribution": {},
                "profit_factor_status": "no_trades",
                "execution_contract": "prior_close_Aplus_next_open_costed_global_max2",
            }

        wins = [t for t in trades if t.pnl_pct > 0]
        losses = [t for t in trades if t.pnl_pct <= 0]

        total_wins_pct = sum(t.pnl_pct for t in wins)
        total_losses_pct = abs(sum(t.pnl_pct for t in losses))
        total_wins_dollar = sum(t.pnl_dollar for t in wins)
        total_losses_dollar = abs(sum(t.pnl_dollar for t in losses))

        # Build daily equity curve from trade P&L dollar amounts
        try:
            df_pnl = pd.DataFrame([
                {"date": pd.to_datetime(t.exit_date), "pnl": t.pnl_dollar}
                for t in trades
            ])
            daily_pnl = df_pnl.groupby("date")["pnl"].sum().sort_index()
            equity = pd.concat([pd.Series([self.initial_capital], index=[daily_pnl.index[0]-pd.Timedelta(days=1)]),
                                self.initial_capital + daily_pnl.cumsum()])
            returns = equity.pct_change().dropna()

            if len(returns) > 1 and returns.std() > 0:
                sharpe = None  # Exit-event returns cannot be annualized as daily returns.
            else:
                sharpe = None

            running_max = equity.cummax()
            drawdowns = (equity - running_max) / running_max * 100
            max_dd = round(float(drawdowns.min()), 2)

            total_return_pct = round((equity.iloc[-1] - self.initial_capital) / self.initial_capital * 100, 2)
            total_return_dollar = round(equity.iloc[-1] - self.initial_capital, 2)
        except Exception:
            sharpe = None
            max_dd = 0.0
            total_return_pct = round(sum(t.pnl_pct for t in trades), 2)
            total_return_dollar = round(sum(t.pnl_dollar for t in trades), 2)

        curve = getattr(self, "equity_curve", [])
        matched = trades == getattr(self, "_simulated_trades", None)
        if curve and matched:
            values = pd.Series([self.initial_capital]+[r["equity"] for r in curve], dtype=float)
            daily_returns = values.pct_change().dropna()
            sharpe = round(float(daily_returns.mean()/daily_returns.std()*np.sqrt(252)), 4) if len(daily_returns) > 1 and daily_returns.std() > 0 else None
            max_dd = round(float((values/values.cummax()-1).min()*100), 4)
            total_return_dollar = float(values.iloc[-1]-self.initial_capital)
            total_return_pct = total_return_dollar/self.initial_capital*100

        grade_dist = {}
        for t in trades:
            grade_dist[t.grade] = grade_dist.get(t.grade, 0) + 1

        return {
            "trades": len(trades),
            "win_rate": round(len(wins) / len(trades) * 100, 1),
            "profit_factor": round(total_wins_dollar / total_losses_dollar, 2) if total_losses_dollar > 0 else None,
            "profit_factor_status": "defined" if total_losses_dollar else "no_losing_trades",
            "drawdown_basis": "daily_close_mark_to_market" if curve and matched else "closed_trades_only",
            "sharpe_basis": "daily_sessions_rf_zero" if curve and matched else "unavailable_without_daily_equity",
            "execution_contract": "prior_close_Aplus_next_open_costed_global_max2",
            "cost_bps_per_side": self.cost_bps_per_side,
            "limitations": "Underlying-only research. Assumed costs; short borrow/dividends and real fills not available.",
            "total_return_pct": total_return_pct,
            "total_return_dollar": total_return_dollar,
            "avg_win": round(np.mean([t.pnl_pct for t in wins]), 2) if wins else 0,
            "avg_loss": round(np.mean([t.pnl_pct for t in losses]), 2) if losses else 0,
            "max_win": max([t.pnl_pct for t in trades]),
            "max_loss": min([t.pnl_pct for t in trades]),
            "trailing_exits": len([t for t in trades if t.exit_reason == "trailing"]),
            "sharpe_ratio": sharpe,
            "max_drawdown_pct": max_dd,
            "grade_distribution": grade_dist,
        }

    def report(self, metrics: Dict, ticker: str):
        print(f"\n{'='*50}")
        print(f"BACKTEST: {ticker}")
        print(f"{'='*50}")
        print(f"Trades:       {metrics['trades']}")
        print(f"Win Rate:     {metrics['win_rate']}%")
        print(f"Profit Factor: {metrics['profit_factor']}")
        print(f"Total Return: {metrics['total_return_pct']}% (${metrics['total_return_dollar']:,.0f})")
        print(f"Sharpe:       {metrics['sharpe_ratio']}")
        print(f"Max DD:       {metrics['max_drawdown_pct']}%")
        print(f"Avg Win:      +{metrics['avg_win']}%")
        print(f"Avg Loss:     {metrics['avg_loss']}%")
        print(f"Best:         +{metrics['max_win']}%")
        print(f"Worst:        {metrics['max_loss']}%")
        print(f"Trailing:     {metrics.get('trailing_exits', 0)} exits")


class PortfolioBacktester:
    def __init__(self, tickers: List[str], period: str = "2y", min_grade: str = "A+"):
        self.tickers = tickers
        self.period = period
        self.engine = BacktestEngine(min_grade=min_grade)

    def run(self, fetcher, indicator_engine, scorer):
        from src.backtest.execution import validate_ohlcv

        frames = {}
        for ticker in self.tickers:
            if ticker.upper() in self.engine.skip_tickers:
                print(f"⏭️ {ticker}: excluded from A+ strategy")
                continue
            print(f"📊 Loading portfolio history: {ticker}")
            try:
                frame = fetcher.get_data(ticker, self.period, "1d")
                if len(frame) < 201:
                    frame = fetcher.get_data(ticker, "2y", "1d")
                if len(frame) >= 201:
                    frames[ticker.upper()] = validate_ohlcv(frame)
                else:
                    print(f"⚠️ {ticker}: insufficient SMA200 warmup history")
            except Exception as exc:
                print(f"⚠️ {ticker}: {type(exc).__name__}")
        import re

        match = re.fullmatch(r"(\d+)(d|mo|y)", self.period)
        if match and frames:
            count, unit = int(match[1]), match[2]
            last = max(df.index[-1] for df in frames.values())
            offset = pd.DateOffset(**{{"d": "days", "mo": "months", "y": "years"}[unit]: count})
            self.engine.evaluation_start = str(last-offset)[:10]
        trades = self.engine.simulate_portfolio(frames, indicator_engine, scorer)
        metrics = self.engine.metrics(trades)
        metrics["equity_curve"] = self.engine.equity_curve
        metrics["max_positions"] = self.engine.max_positions
        metrics["initial_capital"] = self.engine.initial_capital
        metrics["missing_tickers"] = [t for t in self.tickers if t.upper() not in frames and t.upper() not in self.engine.skip_tickers]
        metrics["simulation_errors"] = list(getattr(self.engine, "simulation_errors", []))
        metrics["run_status"] = (
            "failed" if not frames or metrics["simulation_errors"]
            else "partial" if metrics["missing_tickers"]
            else "complete"
        )
        self.engine.report(metrics, "PORTFOLIO")
        return trades, metrics
