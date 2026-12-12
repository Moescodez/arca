"""Rules-first fundamentals desk from observed normalized financial fields."""
from datetime import datetime, timezone


def synthesize_cached_fundamentals(ticker, record=None):
    from src.data.datafill.refresh_fundamentals import load_fundamentals_cache
    from src.research.ticker_data import load_artifact, save_artifact
    from src.strategy.fundamentals_analyst import apply_fundamentals_blueprint, build_fundamentals_analyst_report

    cached = load_fundamentals_cache(ticker) or {}
    normalized = cached.get("normalized") or {}
    if not normalized or not any(v is not None for v in normalized.values()):
        return {"status": "partial", "reason": "No observed financial fields; existing desk preserved"}
    record = dict(record or load_artifact(ticker, "board_record.json") or {"ticker": ticker})
    aliases = {"profit_margin": "net_margin", "free_cashflow": "free_cash_flow",
               "total_cash": "cash", "total_debt": "debt", "description": "company_description",
               "earnings_growth": "eps_growth"}
    financials = {**normalized, **{k: normalized.get(v) for k, v in aliases.items()},
                  "available": True, "fundamentals_sources": list((cached.get("sources") or {}).keys()),
                  "source": "normalized_financial_cache"}
    record.update(apply_fundamentals_blueprint(record, financials))
    report = build_fundamentals_analyst_report(record)
    report.update(ticker=ticker, fetched_at=cached.get("fetched_at"), evidence_as_of=cached.get("fetched_at"),
                  generated_at=datetime.now(timezone.utc).isoformat(), source_status="verified",
                  source="normalized_financial_cache", source_agreement=cached.get("agreement") or {},
                  sector=normalized.get("sector"), company_description=normalized.get("company_description"),
                  current_snapshot_only=True, point_in_time_backtest_safe=False)
    path = save_artifact(ticker, "fundamentals.json", report)
    return {"status": "ok", "path": str(path), "foundation_label": report.get("foundation_label"),
            "missing_inputs": report.get("missing_fundamental_inputs") or [], "steps": ["synthesize_observed_financials"]}
