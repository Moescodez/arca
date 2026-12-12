"""
SOXL Pre-Market Briefing Generator v2.0
Runs before market open (~8:30 AM ET).
Fetches overnight news, earnings, futures, model confidence, key levels,
and outputs a formatted text brief to console, file, and Discord.

Usage:
    python src/output/premarket_briefing.py              # generate for today
    python src/output/premarket_briefing.py --date 2026-05-26  # override date
"""

import os
import sys
import argparse
import time
from datetime import datetime, timedelta
from typing import Dict, List, Optional

import pytz

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from src.data_fetchers.yahoo_fetcher import YahooDataFetcher
from src.data_fetchers.news_fetcher import NewsDataFetcher
from src.data_fetchers.finnhub_fetcher import FinnhubDataFetcher
from src.processors.indicators import IndicatorEngine
from src.processors.setup_scorer import SOXLSetupScorer
from src.ml.predictor import MLPredictor
from src.ml import model_registry
from src.output.alert_manager import send_discord_alert
from configs.settings import SOXL_HOLDINGS

ET = pytz.timezone("US/Eastern")


class PreMarketBriefing:
    """Generates the SOXL Pre-Market Brief."""

    FUTURES_TICKERS = {
        "ES=F": "S&P 500 Futures",
        "NQ=F": "Nasdaq-100 Futures",
    }

    def __init__(self):
        self.fetcher = YahooDataFetcher()
        self.news = NewsDataFetcher()
        self.finnhub = FinnhubDataFetcher()
        self.indicators = IndicatorEngine()
        self.scorer = SOXLSetupScorer()

    def _now_et(self) -> datetime:
        return datetime.now(ET)

    def _fetch_soxl_snapshot(self) -> Dict:
        """Fetch SOXL price and recent change."""
        result = {"price": 0.0, "change_pct": 0.0, "prev_close": 0.0}
        try:
            df = self.fetcher.get_data("SOXL", "5d", "1d")
            if not df.empty and len(df) >= 2:
                result["price"] = float(df["Close"].iloc[-1])
                result["prev_close"] = float(df["Close"].iloc[-2])
                result["change_pct"] = round(
                    (result["price"] - result["prev_close"]) / result["prev_close"] * 100, 2
                )
        except Exception as e:
            print(f"   ⚠️  SOXL snapshot error: {e}")
        return result

    def _fetch_key_levels(self) -> Dict:
        """Fetch previous day high/low and VWAP for SOXL."""
        result = {
            "prev_high": 0.0,
            "prev_low": 0.0,
            "vwap": 0.0,
            "pivot_r1": 0.0,
            "pivot_s1": 0.0,
        }
        try:
            df = self.fetcher.get_data("SOXL", "3mo", "1d")
            if not df.empty and len(df) >= 2:
                prev_day = df.iloc[-2]
                result["prev_high"] = float(prev_day["High"])
                result["prev_low"] = float(prev_day["Low"])

            # VWAP + pivots from indicator engine
            ind = self.indicators.calculate(df, "SOXL", "1D")
            result["vwap"] = ind.vwap
            result["pivot_r1"] = ind.pivot_r1
            result["pivot_s1"] = ind.pivot_s1
        except Exception as e:
            print(f"   ⚠️  Key levels error: {e}")
        return result

    def _fetch_futures(self) -> List[Dict]:
        """Fetch futures data for context."""
        futures = []
        for ticker, name in self.FUTURES_TICKERS.items():
            try:
                df = self.fetcher.get_data(ticker, "2d", "1d")
                if not df.empty and len(df) >= 2:
                    last = float(df["Close"].iloc[-1])
                    prev = float(df["Close"].iloc[-2])
                    change_pct = round((last - prev) / prev * 100, 2)
                    futures.append({"name": name, "price": last, "change_pct": change_pct})
                time.sleep(0.5)
            except Exception as e:
                print(f"   ⚠️  Futures {ticker} error: {e}")
        return futures

    def _fetch_news_sentiment(self) -> Dict:
        """Fetch overnight news and compute sentiment."""
        result = {"headlines": [], "sentiment": {}, "top_headline": "N/A"}
        try:
            headlines = self.news.get_headlines("SOXL semiconductor", days_back=1)
            sentiment = self.news.get_sentiment_score(headlines)
            result["headlines"] = headlines
            result["sentiment"] = sentiment
            if headlines:
                result["top_headline"] = headlines[0].get("title", "N/A")
        except Exception as e:
            print(f"   ⚠️  News fetch error: {e}")
        return result

    def _fetch_earnings(self, target_date: datetime) -> List[Dict]:
        """Fetch earnings for SOXL holdings on the target date."""
        earnings = []
        date_str = target_date.strftime("%Y-%m-%d")
        # Look for earnings today + 1 day ahead (some announcements come pre-market next day)
        week_ahead = (target_date + timedelta(days=1)).strftime("%Y-%m-%d")
        for ticker in SOXL_HOLDINGS[:10]:  # Top 10 to respect rate limits
            try:
                cal = self.finnhub.get_earnings_calendar(ticker, date_str, week_ahead)
                if cal:
                    for entry in cal:
                        earnings.append({
                            "ticker": ticker,
                            "date": entry.get("date", "N/A"),
                            "eps_estimate": entry.get("epsEstimate", "N/A"),
                            "revenue_estimate": entry.get("revenueEstimate", "N/A"),
                            "hour": entry.get("hour", "N/A"),
                        })
                time.sleep(1.1)  # Respect Finnhub free-tier rate limit
            except Exception as e:
                print(f"   ⚠️  Earnings {ticker} error: {e}")
        return earnings

    def _fetch_model_confidence(self) -> Dict:
        """Load production model and predict SOXL direction."""
        result = {"prediction": "N/A", "up_probability": 0.0, "confidence": 0.0}
        try:
            prod_path = model_registry.get_production_model_path()
            if prod_path and os.path.exists(prod_path):
                predictor = MLPredictor.load(prod_path)
                df = self.fetcher.get_data("SOXL", "3mo", "1d")
                if not df.empty:
                    pred = predictor.predict("SOXL", df)
                    result["prediction"] = pred.get("prediction", "N/A")
                    result["up_probability"] = pred.get("up_probability", 0.0)
                    result["confidence"] = pred.get("confidence", 0.0)
            else:
                print("   ⚠️  No production model available")
        except Exception as e:
            print(f"   ⚠️  Model confidence error: {e}")
        return result

    def _fetch_setup_score(self) -> float:
        """Run full indicator pipeline on SOXL for latest setup score."""
        try:
            df = self.fetcher.get_data("SOXL", "3mo", "1d")
            if not df.empty:
                ind = self.indicators.calculate(df, "SOXL", "1D")
                setup = self.scorer.score("SOXL", ind, [], None, None)
                return setup.score
        except Exception as e:
            print(f"   ⚠️  Setup score error: {e}")
        return 0.0

    def generate(self, target_date: Optional[datetime] = None, save: bool = True, discord: bool = True) -> str:
        """
        Generate the pre-market brief.

        Parameters
        ----------
        target_date : datetime, optional
            Override the date used for the briefing filename and earnings lookup.
            Defaults to today in ET.
        save : bool
            Write the brief to reports/premarket_YYYYMMDD.txt.
        discord : bool
            Send the brief to the configured Discord webhook.

        Returns
        -------
        str
            The full briefing text.
        """
        now = self._now_et()
        brief_date = target_date or now
        date_label = brief_date.strftime("%Y-%m-%d")

        print("\n📡 SOXL Pre-Market Briefing Generator")
        print("=" * 60)
        print(f"   Time: {now.strftime('%Y-%m-%d %H:%M:%S %Z')}")
        print(f"   Brief Date: {date_label}")
        print("   Fetching data...\n")

        soxl = self._fetch_soxl_snapshot()
        levels = self._fetch_key_levels()
        futures = self._fetch_futures()
        news = self._fetch_news_sentiment()
        earnings = self._fetch_earnings(brief_date)
        model = self._fetch_model_confidence()
        setup_score = self._fetch_setup_score()

        # Build text brief
        lines = []
        lines.append("=" * 60)
        lines.append("SOXL PRE-MARKET BRIEF")
        lines.append(f"Generated: {now.strftime('%A, %B %d, %Y at %I:%M %p %Z')}")
        lines.append(f"Session:   {date_label} Pre-Market")
        lines.append("=" * 60)
        lines.append("")

        # SOXL snapshot
        lines.append("📈 SOXL SNAPSHOT")
        lines.append(f"   Last Close:   ${soxl['price']:.2f}")
        lines.append(f"   Prev Close:   ${soxl['prev_close']:.2f}")
        lines.append(f"   Change:       {soxl['change_pct']:+.2f}%")
        lines.append(f"   Setup Score:  {setup_score:.1f}")
        lines.append("")

        # Key Levels
        lines.append("🎯 KEY LEVELS (Previous Session)")
        lines.append(f"   Prev High:    ${levels['prev_high']:.2f}")
        lines.append(f"   Prev Low:     ${levels['prev_low']:.2f}")
        lines.append(f"   VWAP:         ${levels['vwap']:.2f}")
        lines.append(f"   Pivot R1:     ${levels['pivot_r1']:.2f}")
        lines.append(f"   Pivot S1:     ${levels['pivot_s1']:.2f}")
        lines.append("")

        # Futures
        lines.append("🌐 FUTURES OVERNIGHT")
        if futures:
            for f in futures:
                lines.append(f"   {f['name']}: {f['price']:.2f} ({f['change_pct']:+.2f}%)")
        else:
            lines.append("   No futures data available")
        lines.append("")

        # News & sentiment
        lines.append("📰 OVERNIGHT NEWS & SENTIMENT")
        lines.append(f"   Top Headline: {news['top_headline']}")
        if news["sentiment"]:
            sig = news["sentiment"].get("signal", "neutral")
            comp = news["sentiment"].get("compound_avg", 0.0)
            lines.append(f"   Sentiment:    {sig.upper()} (compound {comp:+.3f})")
            lines.append(f"   Headlines:    {news['sentiment'].get('headlines_analyzed', 0)} analyzed")
        lines.append("")

        # Earnings
        lines.append("💼 EARNINGS (SOX HOLDINGS)")
        today_earnings = [e for e in earnings if e["date"] == date_label]
        if today_earnings:
            for e in today_earnings:
                hour_label = f" ({e['hour']})" if e.get("hour") and e["hour"] != "N/A" else ""
                lines.append(
                    f"   {e['ticker']}: {e['date']}{hour_label} | EPS est {e['eps_estimate']} | Rev est {e['revenue_estimate']}"
                )
        else:
            lines.append("   No earnings scheduled for today")
        tomorrow = (brief_date + timedelta(days=1)).strftime("%Y-%m-%d")
        tomorrow_earnings = [e for e in earnings if e["date"] == tomorrow]
        if tomorrow_earnings:
            lines.append("   Tomorrow:")
            for e in tomorrow_earnings:
                hour_label = f" ({e['hour']})" if e.get("hour") and e["hour"] != "N/A" else ""
                lines.append(
                    f"      {e['ticker']}: {e['date']}{hour_label} | EPS est {e['eps_estimate']} | Rev est {e['revenue_estimate']}"
                )
        lines.append("")

        # Model
        lines.append("🤖 PRODUCTION MODEL SIGNAL")
        lines.append(f"   Direction:     {model['prediction'].upper()}")
        lines.append(f"   Up Probability: {model['up_probability']:.1%}")
        lines.append(f"   Confidence:    {model['confidence']:.2f}")
        lines.append("")

        # Summary / bias
        lines.append("⚡ BRIEFING SUMMARY")
        bias = "BULLISH" if soxl["change_pct"] > 0.5 else "BEARISH" if soxl["change_pct"] < -0.5 else "NEUTRAL"
        lines.append(f"   Overnight Bias: {bias}")
        if setup_score >= 9.0:
            lines.append("   Grade: A+ — Optimal setup conditions")
        elif setup_score >= 8.0:
            lines.append("   Grade: A — Strong setup conditions")
        elif setup_score >= 6.5:
            lines.append("   Grade: B — Good setup conditions")
        else:
            lines.append("   Grade: C/D — Marginal / weak conditions")
        lines.append("=" * 60)

        text = "\n".join(lines)

        # Console output
        print(text)

        # Save to file
        if save:
            out_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "reports")
            os.makedirs(out_dir, exist_ok=True)
            filename = os.path.join(out_dir, f"premarket_{brief_date.strftime('%Y%m%d')}.txt")
            with open(filename, "w") as f:
                f.write(text)
            print(f"\n💾 Saved to {filename}")

        # Discord output
        if discord:
            self._send_to_discord(text, soxl, levels, futures, news, model, setup_score, bias, date_label)

        return text

    def _send_to_discord(
        self,
        full_text: str,
        soxl: Dict,
        levels: Dict,
        futures: List[Dict],
        news: Dict,
        model: Dict,
        setup_score: float,
        bias: str,
        date_label: str,
    ) -> bool:
        """Send a formatted embed summary to Discord."""
        color = 3066993 if bias == "BULLISH" else 15158332 if bias == "BEARISH" else 3447003

        # Build fields
        fields = [
            {"name": "SOXL Close", "value": f"${soxl['price']:.2f} ({soxl['change_pct']:+.2f}%)", "inline": True},
            {"name": "Setup Score", "value": f"{setup_score:.1f}", "inline": True},
            {"name": "Model Signal", "value": f"{model['prediction'].upper()} ({model['up_probability']:.0%})", "inline": True},
            {"name": "Prev High", "value": f"${levels['prev_high']:.2f}", "inline": True},
            {"name": "Prev Low", "value": f"${levels['prev_low']:.2f}", "inline": True},
            {"name": "VWAP", "value": f"${levels['vwap']:.2f}", "inline": True},
        ]

        if futures:
            for f in futures:
                fields.append(
                    {"name": f["name"], "value": f"{f['price']:.2f} ({f['change_pct']:+.2f}%)", "inline": True}
                )

        if news["sentiment"]:
            sig = news["sentiment"].get("signal", "neutral").upper()
            comp = news["sentiment"].get("compound_avg", 0.0)
            fields.append({"name": "News Sentiment", "value": f"{sig} ({comp:+.3f})", "inline": True})

        embed = {
            "title": f"📡 SOXL Pre-Market Brief — {date_label}",
            "description": f"Overnight bias: **{bias}** | Grade: {'A+' if setup_score >= 9.0 else 'A' if setup_score >= 8.0 else 'B' if setup_score >= 6.5 else 'C/D'}",
            "color": color,
            "fields": fields,
            "footer": {"text": "SOXL Ultimate v4.0 | Pre-Market Briefing"},
            "timestamp": self._now_et().isoformat(),
        }

        success = send_discord_alert(content="", embed=embed)
        if success:
            print("✅ Discord alert sent")
        else:
            print("⚠️  Discord alert failed (check DISCORD_WEBHOOK_URL)")
        return success


def main():
    """CLI entry point for pre-market briefing."""
    parser = argparse.ArgumentParser(description="SOXL Pre-Market Briefing Generator")
    parser.add_argument(
        "--date",
        dest="target_date",
        type=str,
        default=None,
        help="Target date in YYYY-MM-DD format (default: today ET)",
    )
    parser.add_argument(
        "--no-discord",
        action="store_true",
        help="Skip Discord webhook delivery",
    )
    parser.add_argument(
        "--no-save",
        action="store_true",
        help="Skip writing to reports/premarket_YYYYMMDD.txt",
    )
    args = parser.parse_args()

    target_date = None
    if args.target_date:
        target_date = datetime.strptime(args.target_date, "%Y-%m-%d")
        target_date = ET.localize(target_date)

    briefing = PreMarketBriefing()
    briefing.generate(
        target_date=target_date,
        save=not args.no_save,
        discord=not args.no_discord,
    )


if __name__ == "__main__":
    main()
