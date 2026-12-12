"""Desk server: the Discretionary Trading Terminal's own local page and API (Stage E, owner-approved 2026-11-23).

Separate from Arca Intelligence on purpose: that app is a reader by durable rule (apps/arca-intelligence/AGENTS.md,
rule 1), and the Desk must write its journal. This server:
- listens on 127.0.0.1:8712 only. There is no remote port, and any request from a non-loopback peer or carrying proxy
  headers is refused, so it is Mac-only even if a proxy is pointed at it;
- accepts writes only as JSON with the X-Desk-Request header and a local (or absent) Origin, which a cross-site page
  cannot send without a CORS preflight this server never approves;
- places no orders, stores no credentials and never stores TradingView values. Its only outbound call is the Stage W1
  read-only Webull fetch, made in a separate process when the owner explicitly asks (POST /webull/fetch), shown only.

    .venv/bin/python -m src.desk.server      # then open http://127.0.0.1:8712 ; stop with Ctrl-C
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import Body, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from src.desk import journal as J, market_context, options_math, performance, risk, setup_checklist

PORT = 8712
UI = Path(__file__).resolve().parent / "ui"
LOOPBACK = {"127.0.0.1", "::1", "testclient"}
PROXY_HEADERS = ("tailscale-user-login", "tailscale-funnel-request", "x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip")
LOCAL_ORIGINS = {f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}", "http://testserver"}
CSP = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
API = "/api/desk/v1"


def is_local(client_host: Optional[str], headers) -> bool:
    return (client_host or "") in LOOPBACK and not any(h in headers for h in PROXY_HEADERS)


def write_refusal(method: str, headers) -> Optional[str]:
    if method in ("GET", "HEAD"):
        return None
    if headers.get("x-desk-request") != "1":
        return "writes need the X-Desk-Request header"
    if not (headers.get("content-type") or "").startswith("application/json"):
        return "writes must be JSON"
    origin = headers.get("origin")
    if origin is not None and origin not in LOCAL_ORIGINS:
        return "cross-origin write refused"
    return None


def _journal() -> Path:
    return J.PATH          # read at call time so tests can point it at a temporary file


def create_app() -> FastAPI:
    app = FastAPI(title="Arca Desk", docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if not is_local(request.client.host if request.client else None, request.headers):
            return JSONResponse({"detail": "The Desk is available on this Mac only."}, status_code=403, headers={"Cache-Control": "no-store"})
        refused = write_refusal(request.method, request.headers)
        if refused:
            return JSONResponse({"detail": refused}, status_code=403, headers={"Cache-Control": "no-store"})
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = CSP
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    def refuse(exc: Exception) -> HTTPException:
        return HTTPException(status_code=422, detail=str(exc))

    @app.get("/", include_in_schema=False)
    def page():
        return FileResponse(UI / "index.html")

    @app.get("/ui/{name}", include_in_schema=False)
    def asset(name: str):
        if name not in ("desk.js", "desk.css"):
            raise HTTPException(status_code=404, detail="not found")
        return FileResponse(UI / name, media_type="text/javascript" if name.endswith(".js") else "text/css")

    def _daily(mode: str = "live") -> Dict[str, Any]:
        today = performance.live_today(J.read(_journal()))
        return {**risk.daily_check(today["realised_loss_usd"], today["trades_today"], mode=mode), "today": today}

    @app.get(f"{API}/context")
    def context() -> Dict[str, Any]:
        out = market_context.context(observations=J.latest_observations(_journal()))
        out["daily_live"] = _daily("live")
        return out

    @app.get(f"{API}/daily")
    def daily(mode: str = "live") -> Dict[str, Any]:
        return _daily(mode)

    @app.get(f"{API}/checklist")
    def checklist(underlying: str, structure: str, premium: Optional[float] = None, quantity: Optional[int] = None,
                  days_to_expiry: Optional[float] = None, mode: str = "live") -> Dict[str, Any]:
        check = None
        if premium is not None:
            check = risk.risk_check(structure, premium=premium, proposed_contracts=quantity, days_to_expiry=days_to_expiry, mode=mode)
        return setup_checklist.evaluate(underlying=underlying, structure=structure, observations=J.latest_observations(_journal()),
                                        risk_result=check, daily_result=_daily(mode))

    @app.get(f"{API}/risk-check")
    def risk_check(structure: str, premium: float, quantity: Optional[int] = None, days_to_expiry: Optional[float] = None,
                   stop_premium: Optional[float] = None, mode: str = "live") -> Dict[str, Any]:
        return risk.risk_check(structure, premium=premium, proposed_contracts=quantity, days_to_expiry=days_to_expiry,
                               stop_premium=stop_premium, mode=mode)

    @app.get(f"{API}/option-profile")
    def option_profile(spot: float, strike: float, premium: float, right: str, days: Optional[float] = None,
                       iv: Optional[float] = None, rate: float = Query(0.04)) -> Dict[str, Any]:
        out: Dict[str, Any] = {"profile": options_math.long_option_profile(spot, strike, premium, right)}
        if days is not None and iv is not None:
            out["greeks"] = options_math.greeks(spot, strike, days, iv, right, rate)
            out["probability"] = options_math.risk_neutral_itm_probability(spot, strike, days, iv, right, rate)
        return out

    @app.get(f"{API}/journal")
    def journal_events(mode: Optional[str] = None, limit: int = Query(200, ge=1, le=2000)) -> Dict[str, Any]:
        rows = J.read(_journal())
        if mode:
            rows = [r for r in rows if r["mode"] == mode]
        return {"events": rows[-limit:], "verify": J.verify(_journal())}

    @app.get(f"{API}/performance")
    def perf(mode: str) -> Dict[str, Any]:
        if mode not in J.MODES:
            raise HTTPException(status_code=422, detail="mode must be LIVE or PAPER")
        return performance.report(J.read(_journal()), mode)

    @app.get(f"{API}/observations")
    def observations() -> Dict[str, Any]:
        return {"latest": J.latest_observations(_journal()), "keys": setup_checklist.load_config()["observations"]}

    def write(fn, *args, **kwargs) -> Dict[str, Any]:
        try:
            return fn(*args, path=_journal(), **kwargs)
        except (J.JournalError, ValueError, TypeError) as exc:
            raise refuse(exc)

    @app.post(f"{API}/observations")
    def add_observation(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        return write(J.observe, key=body.get("key"), value=body.get("value"),
                     observed_at=body.get("observed_at") or datetime.now(timezone.utc).isoformat(), source=body.get("source", "MANUAL_OBSERVATION"))

    @app.post(f"{API}/journal/plan")
    def add_plan(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        allowed = {"mode", "underlying", "structure", "contract", "quantity", "limit_price", "quote", "exits", "setup_tags", "thesis",
                   "conviction", "conviction_reason"}
        extra = set(body) - allowed
        if extra:
            raise refuse(ValueError(f"unknown fields refused: {sorted(extra)}"))
        return write(J.plan, **body)

    def _fields(body: Dict[str, Any], allowed: set) -> Dict[str, Any]:
        extra = set(body) - allowed
        if extra:
            raise refuse(ValueError(f"unknown fields refused: {sorted(extra)}"))
        return body

    @app.post(f"{API}/journal/entry")
    def add_entry(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        b = _fields(body, {"trade_id", "quantity", "avg_price", "fill_time", "source", "fees_usd", "fill_rule"})
        return write(J.entry, b.pop("trade_id", None), **b)

    @app.post(f"{API}/journal/exit")
    def add_exit(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        b = _fields(body, {"trade_id", "quantity", "avg_price", "fill_time", "source", "reason", "fees_usd"})
        return write(J.exit, b.pop("trade_id", None), **b)

    @app.post(f"{API}/journal/cancel")
    def add_cancel(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        b = _fields(body, {"trade_id", "reason"})
        return write(J.cancel, b.pop("trade_id", None), **b)

    @app.post(f"{API}/journal/correction")
    def add_correction(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        b = _fields(body, {"trade_id", "target_event_id", "field", "new_value", "reason"})
        return write(J.correction, b.pop("trade_id", None), **b)

    @app.post(f"{API}/journal/review")
    def add_review(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        b = _fields(body, {"trade_id", "mfe_premium", "mae_premium", "mistake_tags", "notes"})
        return write(J.review, b.pop("trade_id", None), **b)

    @app.get(f"{API}/journal/vocabulary")
    def vocabulary() -> Dict[str, Any]:
        cfg = J._journal_config()
        return {"conviction_levels": cfg["conviction_levels"], "mistake_tags": cfg["mistake_tags"]}

    @app.post(f"{API}/journal/note")
    def add_note(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        return write(J.note, **_fields(body, {"mode", "text", "trade_id"}))

    # Stage W1: read-only Webull quotes, fetched only on an explicit POST (a cross-site page cannot trigger it),
    # shown and never stored. Keys stay in .env and in the fetcher's child process.
    @app.get(f"{API}/webull/status")
    def webull_status() -> Dict[str, Any]:
        from src.desk import webull_bridge
        return webull_bridge.status()

    @app.post(f"{API}/webull/fetch")
    def webull_fetch(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        from src.desk import webull_bridge
        _fields(body, {"action", "symbols", "underlying", "expiry", "option_type", "strike_gte", "strike_lte",
                       "symbol", "timespan", "count", "session", "auction", "kind", "depth"})
        out = webull_bridge.fetch(body)
        if body.get("action") == "option_snapshot" and "data" in out:
            out["assessment"] = webull_bridge.assess_options(out)   # quote gate + LIVE risk check per contract
        from src.desk import webull_orderflow
        flow = webull_orderflow.summarize(out)                      # order flow: described, shown only, never stored
        if flow is not None:
            out["order_flow"] = flow
        return out

    @app.post(f"{API}/webull/checklist")
    def webull_checklist(body: Dict[str, Any] = Body(...)) -> Dict[str, Any]:
        """The setup checklist with Webull levels and event risk filled in (manual-only items, like trend, still come
        from the owner's saved observations). Nothing is stored."""
        from src.desk import webull_bridge
        b = _fields(body, {"underlying", "structure", "premium", "quantity", "days_to_expiry", "mode", "with_sec"})
        auto = webull_bridge.auto_observations()
        merged = {**J.latest_observations(_journal()), **auto["observations"]}
        mode = b.get("mode", "live")
        check = None
        if b.get("premium") is not None:
            check = risk.risk_check(b.get("structure"), premium=b["premium"], proposed_contracts=b.get("quantity"),
                                    days_to_expiry=b.get("days_to_expiry"), mode=mode)
        sec = None
        if b.get("with_sec"):
            from src.desk import sec_events
            sec = sec_events.fetch()
        result = setup_checklist.evaluate(underlying=b.get("underlying"), structure=b.get("structure"), observations=merged,
                                          risk_result=check, daily_result=_daily(mode), sec_result=sec)
        out = {**result, "webull": {k: auto[k] for k in ("levels_meta", "event_risk", "diagnostics", "storage")}}
        if sec is not None:
            out["sec"] = sec
        return out

    # SEC 8-K event-risk context: fetched only on an explicit POST, shown and never stored (only SEC's public
    # ticker-to-CIK map is cached). The SEC User-Agent stays in .env and is never returned.
    @app.post(f"{API}/sec/events")
    def sec_events_route(body: Dict[str, Any] = Body(default={})) -> Dict[str, Any]:
        from src.desk import sec_events
        b = _fields(body, {"tickers"})
        tickers = b.get("tickers")
        if tickers is not None and (not isinstance(tickers, list) or len(tickers) > 25
                                    or not all(isinstance(t, str) and t.replace(".", "").replace("-", "").isalnum() and len(t) <= 6 for t in tickers)):
            raise HTTPException(status_code=422, detail="tickers must be a list of up to 25 symbols")
        return sec_events.fetch(tickers)

    return app


app = create_app()


def serve() -> None:
    import uvicorn
    os.environ.setdefault("OMP_NUM_THREADS", "1")
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="info")


if __name__ == "__main__":
    serve()
