"""Connected local research workflow; no provider calls on GET."""
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from src.app.trading_workspace import ROOT, WorkspaceStore, load_bars, research, symbol, market_board, market_today
from src.research.workspace_analysis import daily_breakout_experiment, parse_form4

router = APIRouter()
store = WorkspaceStore(ROOT / "data/workspace/local.sqlite")


class Watch(BaseModel):
    ticker: str = Field(max_length=10)


class Plan(Watch):
    id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    thesis: str = Field(min_length=1, max_length=4000)
    direction: Literal["long", "short"] = "long"
    entry: float = Field(gt=0, allow_inf_nan=False)
    stop: float = Field(gt=0, allow_inf_nan=False)
    target: float = Field(gt=0, allow_inf_nan=False)
    risk_budget: float = Field(gt=0, le=10000000, allow_inf_nan=False)
    status: Literal["idea", "watching", "paper_open", "closed", "invalidated"] = "idea"
    review_date: str = Field(default="", max_length=10)
    outcome: str = Field(default="", max_length=4000)
    exit_price: float | None = Field(default=None, gt=0, allow_inf_nan=False)


class Alert(Watch):
    field: Literal["close", "rvol"]
    operator: Literal["above", "below"]
    threshold: float = Field(gt=0, allow_inf_nan=False)


class Filing(BaseModel):
    xml: str = Field(min_length=1, max_length=500000)
    source_url: str = Field(max_length=1000)


class Experiment(Watch):
    stop_pct: float = Field(default=.05, ge=.001, le=.5, allow_inf_nan=False)
    reward_risk: float = Field(default=2, ge=.1, le=20, allow_inf_nan=False)
    cost_bps: float = Field(default=10, ge=0, le=500, allow_inf_nan=False)


class VPQuestion(Watch):
    question: str = Field(min_length=1, max_length=1000)
    mode: Literal["rules_only"] = "rules_only"


def mutation_guard(request: Request):
    from src.app.auth import verify_basic_authorization
    from src.app.deployment_config import auth_password_configured

    if not auth_password_configured():
        raise HTTPException(503, "Operator mutation authentication is not configured")
    if not verify_basic_authorization(request.headers.get("Authorization", "")):
        raise HTTPException(
            401,
            "Valid operator credentials are required",
            headers={"WWW-Authenticate": 'Basic realm="ThesisIQ operator mutation"'},
        )
    # HTML forms cannot supply this header; do not enable permissive CORS.
    if request.headers.get("X-Workspace-Request") != "1" or request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Use the same-origin workspace to save changes")
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise HTTPException(403, "Cross-origin workspace writes are not allowed")


def clean_symbol(value):
    try:
        return symbol(value)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/research/workspace", response_class=HTMLResponse)
def workspace_page():
    return (ROOT / "src/ui/workspace.html").read_text()


@router.get("/api/workspace/state")
def workspace_state():
    return {"scope": "single local operator; not isolated customer accounts", "watchlist": store.list("watch"),
            "plans": store.list("plan"), "alerts": store.list("alert"), "filings": store.list("filing"),
            "available_tickers": sorted(p.name for p in (ROOT / "data/research/companies").glob("*")
                                        if p.is_dir() and ((p / "technicals.json").exists() or (p / "unified_state.json").exists())
                                        and p.name.replace("-", "").replace(".", "").isalnum())}


@router.get("/api/workspace/export")
def export_workspace():
    return JSONResponse(
        {"exported_at": datetime.now(timezone.utc).isoformat(), "schema_version": 1, **workspace_state()},
        headers={"Content-Disposition": 'attachment; filename="thesisiq-workspace.json"',
                 "Cache-Control": "no-store"},
    )


@router.get("/api/workspace/markets")
def workspace_markets():
    return market_board(ROOT)


@router.get("/api/workspace/research/{ticker}")
def workspace_research(ticker: str):
    return research(clean_symbol(ticker), ROOT)


@router.post("/api/workspace/watchlist")
def add_watch(body: Watch, request: Request):
    mutation_guard(request)
    sym = clean_symbol(body.ticker)
    return store.save("watch", {"ticker": sym}, sym)


@router.delete("/api/workspace/{kind}/{identity}")
def remove_item(kind: Literal["watch", "alert"], identity: str, request: Request):
    mutation_guard(request)
    store.remove(kind, identity)
    return {"removed": True}


@router.post("/api/workspace/plans")
def save_plan(body: Plan, request: Request):
    mutation_guard(request)
    sym = clean_symbol(body.ticker)
    body.thesis = body.thesis.strip()
    if not body.thesis:
        raise HTTPException(422, "Write a thesis before saving the scenario")
    if body.review_date:
        try:
            datetime.strptime(body.review_date, "%Y-%m-%d")
        except ValueError as exc:
            raise HTTPException(422, "Invalid review date") from exc
    valid = body.stop < body.entry < body.target if body.direction == "long" else body.target < body.entry < body.stop
    if not valid:
        raise HTTPException(422, "Long plans require stop < entry < target; short plans require target < entry < stop")
    if body.status == "closed" and body.exit_price is None:
        raise HTTPException(422, "A closed plan needs an exit price")
    if body.status != "closed" and body.exit_price is not None:
        raise HTTPException(422, "Set the status to Closed to record an exit price")
    old = next((p for p in store.list("plan") if p["id"] == body.id), None)
    if body.id and not old:
        raise HTTPException(404, "Plan not found")
    if old and old["ticker"] != sym:
        raise HTTPException(422, "Create a new scenario when changing ticker; the original evidence belongs to the saved ticker")
    risk = abs(body.entry-body.stop)
    shares = int(body.risk_budget/risk)
    data = body.model_dump(exclude={"id"})
    data.update(ticker=sym, reward_risk=abs(body.target-body.entry)/risk, hypothetical_shares=shares,
                notional=shares*body.entry,
                evidence=old["evidence"] if old else research(sym, ROOT)["source"],
                initial_scenario=old.get("initial_scenario", {k: old.get(k) for k in ("ticker", "direction", "entry", "stop", "target", "thesis")}) if old else body.model_dump(exclude={"id"}),
                created_at=old["created_at"] if old else datetime.now(timezone.utc).isoformat(),
                realized_r=((body.exit_price-body.entry)*(1 if body.direction == "long" else -1)/risk) if body.exit_price is not None else None)
    return store.save("plan", data, body.id)


@router.post("/api/workspace/alerts")
def save_alert(body: Alert, request: Request):
    mutation_guard(request)
    return store.save("alert", {**body.model_dump(), "ticker": clean_symbol(body.ticker)})


@router.post("/api/workspace/alerts/evaluate")
def evaluate_alerts(request: Request):
    mutation_guard(request)
    rows = []
    snapshots = {}
    for item in store.list("alert"):
        sym = item["ticker"]
        if sym not in snapshots:
            snapshots[sym] = research(sym, ROOT)
        packet = snapshots[sym]
        value = packet["technicals"].get(item["field"])
        ready = packet["source"]["status"] == "recent" and value is not None
        matched = (value > item["threshold"] if item["operator"] == "above" else value < item["threshold"]) if ready else None
        rows.append({**item, "value": value, "matched": matched, "data_status": packet["source"]["status"], "as_of": packet["source"].get("as_of")})
    return {"mode": "Manual cached daily-bar check; no background monitoring or notifications", "results": rows}


@router.post("/api/workspace/filings")
def import_filing(body: Filing, request: Request):
    mutation_guard(request)
    try:
        result = parse_form4(body.xml, body.source_url)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    return store.save("filing", result, result["sha256"])


@router.post("/api/workspace/backtest")
def experiment(body: Experiment, request: Request):
    mutation_guard(request)
    bars, evidence = load_bars(ROOT, clean_symbol(body.ticker), market_today())
    result = daily_breakout_experiment(bars, stop_pct=body.stop_pct, reward_risk=body.reward_risk, cost_bps=body.cost_bps)
    return {**result, "ticker": clean_symbol(body.ticker), "source": evidence}


@router.get("/api/workspace/backtest-evidence/{ticker}")
def backtest_evidence(ticker: str):
    """Saved fixed-policy validation; this endpoint performs no live refresh."""
    from src.app.trading_workspace import read_object

    sym = clean_symbol(ticker)
    report = read_object(ROOT / "data/research/companies" / sym / "strategy_backtests.json")
    validation = report.get("validation") or {}
    return {"ticker": sym, "status": report.get("validation_status", "not_evaluated"),
            "sample_size": report.get("sample_size"), "generated_at": report.get("fetched_at"),
            "methodology_version": report.get("methodology_version"), "validation": validation,
            "promotion_eligible": validation.get("promotion_eligible", False),
            "asset_scope": report.get("asset_scope", "unknown"), "cached_only": True}


@router.get("/api/workspace/improvement-steward")
def nexus_improvement_steward():
    """Read NEXUS's saved, goal-aware maintenance report; never starts work."""
    from src.supervisor.improvement_steward import improvement_steward_status

    return improvement_steward_status()


@router.get("/api/workspace/paper-status/{ticker}")
def paper_research_status(ticker: str):
    """Read cached paper-research evidence; never registers or appends work."""
    from src.research.paper_status import build_paper_status

    return build_paper_status(
        clean_symbol(ticker),
        paper_root=ROOT / "data" / "research" / "paper",
    )


@router.get("/api/workspace/vp/context/{ticker}")
def forge_vp_context(ticker: str):
    """Read FORGE's complete charter and verified local evidence context."""
    from src.assistant.forge_vp import build_vp_context

    return build_vp_context(clean_symbol(ticker), root=ROOT, as_of=market_today())


@router.post("/api/workspace/vp/query")
def forge_vp_query(body: VPQuestion, request: Request):
    """Ask FORGE through deterministic read-only routes; no LLM or broker tools."""
    from src.assistant.forge_vp import ask_forge

    mutation_guard(request)
    return ask_forge(
        body.question,
        ticker=clean_symbol(body.ticker),
        root=ROOT,
        as_of=market_today(),
    )
