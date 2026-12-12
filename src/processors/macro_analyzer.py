from src.data_fetchers.yahoo_fetcher import YahooDataFetcher

"""
Macro Context Analyzer
Analyzes market-wide conditions for SOXL trading
"""


class MacroAnalyzer:
    def __init__(self):
        self.fetcher = YahooDataFetcher()

    def get_full_context(self) -> dict:
        ctx = {}

        # VIX
        try:
            vix_data = self.fetcher.get_data("^VIX", "1mo", "1d")
            if not vix_data.empty:
                ctx["vix"] = round(float(vix_data["Close"].iloc[-1]), 2)
                vix_prev = float(vix_data["Close"].iloc[-5])
                ctx["vix_trend"] = "rising" if ctx["vix"] > vix_prev else "falling"
            else:
                ctx["vix"] = 20
                ctx["vix_trend"] = "stable"
        except:
            ctx["vix"] = 20
            ctx["vix_trend"] = "stable"

        # DXY
        try:
            dxy_data = self.fetcher.get_data("DX-Y.NYB", "1mo", "1d")
            if not dxy_data.empty:
                ctx["dxy"] = round(float(dxy_data["Close"].iloc[-1]), 2)
            else:
                ctx["dxy"] = 103.0
        except:
            ctx["dxy"] = 103.0

        # 10Y Treasury
        try:
            tnx_data = self.fetcher.get_data("^TNX", "1mo", "1d")
            if not tnx_data.empty:
                ctx["tnx"] = round(float(tnx_data["Close"].iloc[-1]), 2)
            else:
                ctx["tnx"] = 4.3
        except:
            ctx["tnx"] = 4.3

        # Copper/Gold ratio
        try:
            copper = self.fetcher.get_data("HG=F", "1mo", "1d")
            gold = self.fetcher.get_data("GC=F", "1mo", "1d")
            if not copper.empty and not gold.empty:
                ctx["copper_gold_ratio"] = round(float(copper["Close"].iloc[-1]) / float(gold["Close"].iloc[-1]), 4)
            else:
                ctx["copper_gold_ratio"] = 0.0025
        except:
            ctx["copper_gold_ratio"] = 0.0025

        # SMH performance
        try:
            smh = self.fetcher.get_data("SMH", "1mo", "1d")
            if not smh.empty and len(smh) >= 5:
                perf = (float(smh["Close"].iloc[-1]) / float(smh["Close"].iloc[-5]) - 1) * 100
                ctx["sector_perf"] = round(perf, 2)
                ctx["sector_rank"] = 1 if perf > 2 else 3 if perf > 0 else 5
            else:
                ctx["sector_perf"] = 0
                ctx["sector_rank"] = 3
        except:
            ctx["sector_perf"] = 0
            ctx["sector_rank"] = 3

        # Market breadth (simplified)
        ctx["market_breadth"] = "neutral"
        ctx["risk_on_off"] = "risk_on" if ctx["vix"] < 20 else "risk_off" if ctx["vix"] > 25 else "mixed"

        # Overall context string
        if ctx["vix"] < 15 and ctx["sector_perf"] > 1:
            ctx["context"] = "strongly_bullish"
        elif ctx["vix"] < 20 and ctx["sector_perf"] > 0:
            ctx["context"] = "bullish"
        elif ctx["vix"] > 25 or ctx["sector_perf"] < -2:
            ctx["context"] = "bearish"
        else:
            ctx["context"] = "neutral"

        return ctx

    def get_trading_bias(self, ctx: dict) -> str:
        vix = ctx.get("vix", 20)
        sector = ctx.get("sector_perf", 0)
        context = ctx.get("context", "neutral")

        if context == "strongly_bullish":
            return "aggressive_long"
        elif context == "bullish":
            return "moderate_long"
        elif context == "bearish":
            return "defensive_cash"
        else:
            if sector > 0 and vix < 22:
                return "selective_long"
            return "neutral"