"""
ThesisIQ Webhook Server
FastAPI app with TradingView alerts, research dashboard, status API,
backtest reports, and Discord test alerts.
"""

import os
import sys
import json
import glob
import logging
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Dict, List, Optional

import pytz
import requests
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, HTMLResponse, RedirectResponse

from configs.branding import ENGINE_NAME, ENGINE_VERSION

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

ET = pytz.timezone("US/Eastern")
UTC = pytz.utc

QQQ_V1_FOCUS = "QQQ-v1-core"
LEGACY_DEACTIVATED = {"status": "deactivated", "focus": QQQ_V1_FOCUS}


def _normalize_route_ticker(ticker: str) -> str:
    from fastapi import HTTPException
    from src.utils.instrument_id import normalize_instrument_id

    try:
        return normalize_instrument_id(ticker)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@asynccontextmanager
async def _app_lifespan(app: FastAPI):
    """Start background research scheduler without blocking server startup."""
    try:
        from src.research.research_scheduler import start_background_scheduler

        start_background_scheduler()
    except Exception as exc:
        logger.warning("Background scheduler failed to start: %s", exc)
    from src.research import futures_controller
    futures_controller.start()
    try:
        yield
    finally:
        futures_controller.stop()
    try:
        from src.research.research_scheduler import stop_background_scheduler

        stop_background_scheduler()
    except Exception as exc:
        logger.warning("Background scheduler shutdown error: %s", exc)


app = FastAPI(
    title=f"{ENGINE_NAME} Webhook Server",
    version=ENGINE_VERSION,
    lifespan=_app_lifespan,
)

from pathlib import Path as _Path
_static_dir = _Path(__file__).resolve().parents[1] / "static"
if _static_dir.is_dir():
    from fastapi.staticfiles import StaticFiles
    app.mount("/static", StaticFiles(directory=str(_static_dir)), name="static")

from src.app.auth import install_auth_middleware

install_auth_middleware(app)

from src.app.workspace_routes import router as workspace_router
from src.app.standalone_routes import router as standalone_router

app.include_router(workspace_router)
app.include_router(standalone_router)
from src.app.futures_research_routes import router as futures_research_router
app.include_router(futures_research_router)
from src.app.strategy_evidence import router as strategy_evidence_router
app.include_router(strategy_evidence_router)
from src.app.terminal_routes import router as terminal_router
app.include_router(terminal_router)
from src.app.replay_routes import router as replay_router
app.include_router(replay_router)

# In-memory alert log (simple queue, max 100 entries)
_alert_log: List[Dict] = []
_MAX_ALERTS = 100


def _now_et() -> datetime:
    """Return timezone-aware datetime in US/Eastern."""
    return datetime.now(ET)


def _log_alert(source: str, message: str, level: str = "info"):
    """Append an alert to the in-memory log."""
    entry = {
        "timestamp": _now_et().isoformat(),
        "source": source,
        "message": message,
        "level": level,
    }
    _alert_log.insert(0, entry)
    if len(_alert_log) > _MAX_ALERTS:
        _alert_log.pop()
    logger.info(f"[{source}] {message}")


# ═══════════════════════════════════════════════════════════════════
# Existing endpoints (preserved)
# ═══════════════════════════════════════════════════════════════════

@app.post("/webhook/tradingview")
async def tradingview_webhook(request: Request) -> JSONResponse:
    """Receive TradingView alerts."""
    try:
        data = await request.json()
        from src.research.tradingview_alert_store import store_tradingview_alert

        store_tradingview_alert(data, raw=json.dumps(data)[:500])
        _log_alert("TradingView", f"Alert received: {json.dumps(data)[:200]}")
        return JSONResponse({"status": "received", "alert": data})
    except Exception as e:
        logger.error(f"TradingView webhook error: {e}")
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)


@app.get("/health")
async def health() -> Dict:
    return {"status": "ok", "system": ENGINE_NAME, "version": ENGINE_VERSION}


@app.get("/", include_in_schema=False)
async def standalone_home() -> RedirectResponse:
    return RedirectResponse(url="/terminal", status_code=302)


@app.get("/healthz")
async def healthz() -> Dict:
    """Liveness probe — app process alive."""
    return {"status": "ok", "probe": "healthz", "system": ENGINE_NAME}


@app.get("/ready")
async def ready() -> JSONResponse:
    """Readiness probe — routes, storage, dependencies."""
    from src.app.storage import check_storage_writable
    from src.app.deployment_config import get_app_env
    import importlib.util

    storage = check_storage_writable()
    deps = {
        "fastapi": importlib.util.find_spec("fastapi") is not None,
        "uvicorn": importlib.util.find_spec("uvicorn") is not None,
        "pandas": importlib.util.find_spec("pandas") is not None,
    }
    missing_deps = [k for k, v in deps.items() if not v]

    import_ok = True
    try:
        from src.app.server_check import verify_app_imports

        import_ok = verify_app_imports().get("status") == "PASS"
    except Exception:
        import_ok = False

    optional_providers: Dict[str, str] = {}
    for var, label in (
        ("FINNHUB_API_KEY", "finnhub"),
        ("POLYGON_API_KEY", "polygon"),
        ("MASSIVE_API_KEY", "massive"),
        ("ALPHA_VANTAGE_API_KEY", "alpha_vantage"),
    ):
        optional_providers[label] = "configured" if os.getenv(var, "").strip() else "missing_optional"

    ready = storage.get("status") != "FAIL" and not missing_deps and import_ok
    payload = {
        "ready": ready,
        "app_env": get_app_env(),
        "storage": storage.get("status"),
        "routes_load": import_ok,
        "required_dependencies": deps,
        "missing_required": missing_deps,
        "optional_providers": optional_providers,
        "research_only": True,
    }
    return JSONResponse(payload, status_code=200 if ready else 503)


@app.get("/macro")
async def macro() -> Dict:
    try:
        from src.processors.macro_analyzer import MacroAnalyzer

        ctx = MacroAnalyzer().get_full_context()
        return ctx
    except Exception as e:
        logger.error(f"Macro endpoint error: {e}")
        return {"error": str(e)}


@app.get("/active-setups")
async def active_setups() -> Dict:
    return {"setups": [], "message": "Run scan to populate"}


# ═══════════════════════════════════════════════════════════════════
# Dashboard endpoints
# ═══════════════════════════════════════════════════════════════════

@app.get("/dashboard")
async def dashboard() -> JSONResponse:
    """Legacy SOXL dashboard — deactivated for QQQ-v1-core."""
    return JSONResponse(
        {
            **LEGACY_DEACTIVATED,
            "message": "Legacy SOXL dashboard retired. Use /research/ticker/QQQ.",
            "primary_url": "/research/ticker/QQQ",
        }
    )


@app.get("/dashboard/charts/backtest")
async def backtest_chart() -> JSONResponse:
    return JSONResponse({**LEGACY_DEACTIVATED, "endpoint": "backtest_chart"})


@app.get("/dashboard/charts/features")
async def feature_importance_chart() -> JSONResponse:
    return JSONResponse({**LEGACY_DEACTIVATED, "endpoint": "feature_importance_chart"})


# ═══════════════════════════════════════════════════════════════════
# Swing research dashboard
# ═══════════════════════════════════════════════════════════════════

@app.get("/research", response_class=HTMLResponse)
def research_dashboard(
    tab: Optional[str] = None,
    q: Optional[str] = None,
    ticker: Optional[str] = None,
    filter: Optional[str] = None,
) -> str:
    """Connected workspace by default; existing desks remain available by tab."""
    if not tab and not q and not filter:
        from src.app.workspace_routes import workspace_page

        return workspace_page()
    from src.ui.unified_dashboard_page import build_unified_dashboard_payload, render_unified_dashboard_page

    active_tab = tab or ("assistant" if q else "journal" if filter else "markets")
    if active_tab not in {"markets", "pulse", "assistant", "journal", "supervisor"}:
        active_tab = "markets"
    payload = build_unified_dashboard_payload(
        active_tab=active_tab,
        question=q or "",
        ticker=ticker or "",
        journal_filter=filter,
        journal_ticker=ticker if active_tab == "journal" and ticker else None,
    )
    return render_unified_dashboard_page(
        payload,
        active_tab=active_tab,
        journal_filter=filter,
        journal_ticker=ticker if active_tab == "journal" and ticker else None,
    )


@app.get("/research/supervisor", response_class=HTMLResponse)
async def research_supervisor_page() -> RedirectResponse:
    return RedirectResponse(url="/research?tab=supervisor", status_code=302)


@app.post("/api/research/supervisor/review")
def api_supervisor_review(request: Request):
    from fastapi import HTTPException
    from src.app.workspace_routes import mutation_guard
    from src.supervisor.workspace_service import run_review
    mutation_guard(request)
    try:
        return run_review()
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/research/supervisor")
def api_research_supervisor() -> Dict:
    from src.app.research_dashboard import build_supervisor_page_payload

    return build_supervisor_page_payload(cached_only=True)


@app.get("/research/assistant", response_class=HTMLResponse)
async def research_assistant_page(q: Optional[str] = None, ticker: Optional[str] = None) -> RedirectResponse:
    url = "/research?tab=assistant"
    if q:
        from urllib.parse import quote_plus

        url += f"&q={quote_plus(q)}"
    if ticker:
        from urllib.parse import quote_plus

        url += f"&ticker={quote_plus(ticker)}"
    return RedirectResponse(url=url, status_code=302)


@app.get("/research/market-pulse", response_class=HTMLResponse)
async def research_market_pulse_page() -> RedirectResponse:
    return RedirectResponse(url="/research?tab=pulse", status_code=302)


@app.get("/api/research/market-pulse")
async def api_research_market_pulse(refresh: bool = False) -> Dict:
    from src.ui.market_pulse_page import build_market_pulse_payload

    return build_market_pulse_payload(refresh=refresh)


@app.get("/research/journal", response_class=HTMLResponse)
async def research_journal_page(
    filter: Optional[str] = None,
    ticker: Optional[str] = None,
) -> RedirectResponse:
    from urllib.parse import quote_plus, urlencode

    params: Dict[str, str] = {"tab": "journal"}
    if filter:
        params["filter"] = filter
    if ticker:
        params["ticker"] = ticker
    return RedirectResponse(url=f"/research?{urlencode(params)}", status_code=302)


@app.get("/api/research/journal")
async def api_research_journal(
    filter: Optional[str] = None,
    ticker: Optional[str] = None,
) -> Dict:
    from src.research.outcome_journal import build_journal_dashboard_payload

    return build_journal_dashboard_payload(status_filter=filter, ticker=ticker)


@app.get("/research/ticker/{ticker}", response_class=HTMLResponse, response_model=None)
async def research_ticker_terminal(
    ticker: str,
    tab: Optional[str] = None,
    tf: Optional[str] = None,
):
    """Per-ticker research page — static cache from unified_state + analyst_evaluations JSON."""
    from src.ui.ticker_manifest_page import render_ticker_static_page

    sym = _normalize_route_ticker(ticker)
    active_tab = "manifesto" if (tab or "").lower() == "manifesto" else "overview"
    return render_ticker_static_page(sym, active_tab=active_tab)


@app.get("/api/research/ticker-page/{ticker}")
async def api_research_ticker_page(
    ticker: str,
    tab: Optional[str] = None,
    tf: Optional[str] = None,
):
    from src.ui.ticker_manifest_page import build_ticker_page_payload

    sym = _normalize_route_ticker(ticker)
    return {"focus": "ticker-manifest", **build_ticker_page_payload(sym)}


@app.get("/research/{ticker}", response_class=HTMLResponse, response_model=None)
async def research_ticker_detail(ticker: str):
    """Legacy ticker route — redirect to canonical /research/ticker/{TICKER}."""
    sym = _normalize_route_ticker(ticker)
    reserved = {
        "SUPERVISOR", "ASSISTANT", "JOURNAL", "MARKET-PULSE", "COMPANY",
    }
    if sym in reserved or sym.startswith("COMPANY"):
        return RedirectResponse(url="/research", status_code=302)
    return RedirectResponse(url=f"/research/ticker/{sym}", status_code=302)


def _run_ticker_pipeline(ticker: str) -> Dict:
    """Fail-safe wrapper for orchestrator + analyst network."""
    sym = _normalize_route_ticker(ticker)
    try:
        from src.research.ticker_orchestrator import run_ticker_research

        result = run_ticker_research(sym)
        return {
            "status": "ok",
            "ticker": sym,
            "path": result.get("path"),
            "analyst_evaluations_path": result.get("analyst_evaluations_path"),
            "trend": result.get("trend"),
            "missing_data": result.get("missing_data") or [],
        }
    except Exception as exc:
        logger.error(f"Ticker pipeline failed for {sym}: {exc}")
        return {"status": "error", "ticker": sym, "message": str(exc)}


@app.post("/api/research/trigger-{ticker}")
async def api_research_trigger_ticker_dash(ticker: str, request: Request) -> Dict:
    """Initialize or refresh research pipeline for any ticker."""
    from src.app.workspace_routes import mutation_guard

    mutation_guard(request)
    return _run_ticker_pipeline(ticker)


@app.post("/api/research/trigger/{ticker}")
async def api_research_trigger_ticker_slash(ticker: str, request: Request) -> Dict:
    """Alternate trigger URL — same behavior as trigger-{ticker}."""
    from src.app.workspace_routes import mutation_guard

    mutation_guard(request)
    return _run_ticker_pipeline(ticker)


@app.post("/api/research/trigger-qqq")
async def api_research_trigger_qqq(request: Request) -> Dict:
    """Backward-compatible QQQ trigger."""
    from src.app.workspace_routes import mutation_guard

    mutation_guard(request)
    return _run_ticker_pipeline("QQQ")


@app.get("/api/research/pipeline-config/{ticker}")
async def api_research_pipeline_config(ticker: str) -> Dict:
    from src.research.pipeline_config import load_pipeline_config

    sym = _normalize_route_ticker(ticker)
    return {"ticker": sym, "config": load_pipeline_config(sym)}


@app.post("/api/research/update-config/{ticker}")
async def api_research_update_config(ticker: str, request: Request) -> Dict:
    """Merge POST JSON into per-ticker pipeline_config.json."""
    from src.app.workspace_routes import mutation_guard
    from src.research.pipeline_config import load_pipeline_config, pipeline_config_path

    mutation_guard(request)
    sym = _normalize_route_ticker(ticker)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if not isinstance(body, dict):
        return {"status": "error", "message": "JSON object required"}

    merged = load_pipeline_config(sym)
    merged.update(body)
    merged["ticker"] = sym
    path = pipeline_config_path(sym)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(merged, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    return {"status": "ok", "ticker": sym, "path": str(path), "config": merged}


@app.post("/api/research/update-config-qqq")
async def api_research_update_config_qqq(request: Request) -> Dict:
    """Backward-compatible QQQ config update."""
    return await api_research_update_config("QQQ", request)


@app.get("/research/company/{ticker}", response_class=HTMLResponse)
def research_company_detail(ticker: str) -> str:
    """Alias for company research workspace detail (AI-RESEARCH1)."""
    from src.app.research_dashboard import build_ticker_detail_payload, render_ticker_detail_page

    return render_ticker_detail_page(build_ticker_detail_payload(ticker, cached_only=True))


@app.get("/api/ticker-logo/{ticker}")
async def api_ticker_logo(ticker: str) -> Dict:
    from src.app.research_dashboard import load_latest_research_records
    from src.ui.ticker_logo import ticker_logo_api_payload

    sym = _normalize_route_ticker(ticker)
    records, _, _ = load_latest_research_records()
    record = next((r for r in records if str(r.get("ticker") or "").upper() == sym), None)
    return ticker_logo_api_payload(sym, record)


@app.get("/api/ticker-sparkline/{ticker}")
async def api_ticker_sparkline(ticker: str) -> Dict:
    from src.ui.sparkline import sparkline_api_payload

    return sparkline_api_payload(_normalize_route_ticker(ticker))


@app.get("/api/research/market-movers")
def api_research_market_movers(refresh: bool = False) -> Dict:
    from src.research.market_movers import fetch_market_movers, cached_market_movers

    return fetch_market_movers(force_refresh=True) if refresh else cached_market_movers()


@app.get("/api/research/edge-workflow")
def api_research_edge_workflow() -> Dict:
    from src.research.edge_dashboard import build_edge_workflow_ui_payload

    return build_edge_workflow_ui_payload(cached_only=True)


@app.get("/api/research/live-readiness")
def api_research_live_readiness(ticker: Optional[str] = None) -> Dict:
    from src.research.live_readiness import build_live_readiness_ui_payload

    return build_live_readiness_ui_payload(ticker=ticker)


@app.get("/api/research/paper-status/{ticker}")
def api_research_paper_status(ticker: str) -> Dict:
    """Read cached human-paper evidence; never registers or appends work."""
    from fastapi import HTTPException
    from src.research.paper_status import build_paper_status

    try:
        return build_paper_status(
            _normalize_route_ticker(ticker),
            paper_root=_Path(__file__).resolve().parents[1] / "data" / "research" / "paper",
        )
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/research/widget-summary")
async def api_research_widget_summary() -> Dict:
    """Fast widget payload — disk cache only, no live market fetch."""
    from src.ui.widget_summary import build_widget_summary_payload

    return build_widget_summary_payload()


@app.get("/api/research/scheduler-status")
async def api_research_scheduler_status() -> Dict:
    from src.research.research_scheduler import get_background_scheduler_status

    return get_background_scheduler_status()


@app.get("/api/research/improvement-status")
def api_research_improvement_status() -> Dict:
    """Read local maintenance telemetry; never starts a job or a model call."""
    from src.supervisor.continuous_improvement import improvement_status

    return improvement_status()


@app.get("/api/research/improvement-steward")
def api_research_improvement_steward() -> Dict:
    """Read NEXUS telemetry; never starts maintenance, a provider call, or a model call."""
    from src.supervisor.improvement_steward import improvement_steward_status

    return improvement_steward_status()


@app.get("/api/research/board")
def api_research_board() -> Dict:
    from src.app.research_dashboard import build_research_board_payload

    return build_research_board_payload()


@app.get("/api/research/ticker/{ticker}")
def api_research_ticker(ticker: str) -> Dict:
    from src.app.research_dashboard import build_ticker_detail_payload

    return build_ticker_detail_payload(ticker, cached_only=True)


# ═══════════════════════════════════════════════════════════════════
# API endpoints
# ═══════════════════════════════════════════════════════════════════

@app.get("/api/status")
async def api_status() -> Dict:
    """System health, last backtest time, and production model version."""
    # Check API keys
    api_keys = {
        "POLYGON_API_KEY": bool(os.getenv("POLYGON_API_KEY")),
        "FINNHUB_API_KEY": bool(os.getenv("FINNHUB_API_KEY")),
        "NEWS_API_KEY": bool(os.getenv("NEWS_API_KEY")),
    }

    # QQQ-v1 server: skip live Yahoo probe (disk-only research routes)
    yahoo_ok = True

    # Last backtest
    last_backtest = None
    try:
        pattern = os.path.join(os.path.dirname(__file__), "..", "reports", "backtest_summary_*.json")
        files = sorted(glob.glob(pattern), reverse=True)
        if files:
            with open(files[0], "r") as f:
                bt = json.load(f)
            last_backtest = bt.get("run_at")
    except Exception as e:
        logger.warning(f"Backtest read error: {e}")

    # Model version (legacy ML archived)
    prod_model = None

    return {
        "system": f"{ENGINE_NAME} v{ENGINE_VERSION}",
        "timestamp": _now_et().isoformat(),
        "health": {
            "yahoo_finance": yahoo_ok,
            "api_keys_configured": api_keys,
            "overall": yahoo_ok and any(api_keys.values()),
        },
        "last_backtest": last_backtest,
        "production_model": prod_model,
        "alert_count": len(_alert_log),
    }


@app.get("/api/backtest/latest")
async def api_backtest_latest() -> JSONResponse:
    """Return the most recent backtest summary JSON."""
    try:
        pattern = os.path.join(os.path.dirname(__file__), "..", "reports", "backtest_summary_*.json")
        files = sorted(glob.glob(pattern), reverse=True)
        if not files:
            return JSONResponse(
                {
                    **LEGACY_DEACTIVATED,
                    "error": "No backtest results found",
                    "message": "Legacy backtest export archived for QQQ-v1-core.",
                }
            )
        with open(files[0], "r") as f:
            data = json.load(f)
        return JSONResponse(data)
    except Exception as e:
        logger.error(f"Latest backtest API error: {e}")
        return JSONResponse({"error": str(e)}, status_code=500)


@app.post("/api/alert/test")
async def api_alert_test(request: Request) -> JSONResponse:
    """Trigger a test alert to the configured Discord webhook."""
    from src.app.workspace_routes import mutation_guard

    mutation_guard(request)
    webhook_url = os.getenv("DISCORD_WEBHOOK_URL", "")
    if not webhook_url:
        return JSONResponse({"status": "error", "message": "DISCORD_WEBHOOK_URL not set"}, status_code=400)

    payload = {
        "content": None,
        "embeds": [
            {
                "title": f"🧪 {ENGINE_NAME} Test Alert",
                "description": f"Test alert from {ENGINE_NAME} at {_now_et().strftime('%Y-%m-%d %H:%M:%S %Z')}.",
                "color": 3447003,
                "fields": [
                    {"name": "System", "value": ENGINE_NAME, "inline": True},
                    {"name": "Version", "value": ENGINE_VERSION, "inline": True},
                ],
                "footer": {"text": "Auto-generated by webhook_server.py"},
            }
        ],
    }

    try:
        resp = requests.post(webhook_url, json=payload, timeout=10)
        resp.raise_for_status()
        _log_alert("Discord", "Test alert sent successfully", level="info")
        return JSONResponse({"status": "sent", "discord_status": resp.status_code})
    except Exception as e:
        logger.error(f"Discord test alert failed: {e}")
        _log_alert("Discord", f"Test alert failed: {e}", level="error")
        return JSONResponse({"status": "error", "message": str(e)}, status_code=502)
