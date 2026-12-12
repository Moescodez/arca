"""Historical replay API. Future bars stay on the server until the clock reaches them."""
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field

from src.app.standalone_routes import _same_origin
from src.backtest import replay_engine, replay_service as service

router = APIRouter()
PREFIX = "/api/futures-research/replay"
FAILURES = (ValueError, OSError, KeyError, AssertionError, replay_engine.ReplayInvariantError)


class CreateReplay(BaseModel):
    model_config = {"extra": "forbid"}
    preset: str = Field(max_length=80)
    session: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    slip: Literal[1, 3] = 1


class StepReplay(BaseModel):
    model_config = {"extra": "forbid"}
    ticks: int = Field(default=1, ge=1, le=390)
    until: Optional[Literal["event", "bar"]] = None


class VerifySaved(BaseModel):
    model_config = {"extra": "forbid"}
    preset: str = Field(max_length=80)
    slip: Literal[1, 3] = 1


def _session(identity):
    try:
        return service.get(identity)
    except KeyError as exc:
        raise HTTPException(404, "Replay session expired. Load it again.") from exc


@router.get("/research/futures/replay", response_class=HTMLResponse)
def page():
    return (service.ROOT / "src/ui/replay.html").read_text()


RECORD = service.ROOT / "reports/futures/claude_research/strategy_market_record_v1/record.json"
ANALYSIS = service.ROOT / "reports/futures/claude_research/c1_trade_analysis_v1/analysis.json"
INTELLIGENCE = service.ROOT / "reports/futures/claude_research/market_intelligence_v1"


@router.get("/research/futures/record", response_class=HTMLResponse)
def record_page():
    return (service.ROOT / "src/ui/record.html").read_text()


@router.get("/api/futures-research/record")
def record():
    """The saved strategy-by-market record, as built by scripts/build_strategy_market_record.py. Read only."""
    import json
    if not RECORD.exists():
        raise HTTPException(404, "Record not built. Run scripts/build_strategy_market_record.py.")
    body = json.loads(RECORD.read_text())
    if ANALYSIS.exists():
        analysis = json.loads(ANALYSIS.read_text())
        body["c1_trade_analysis"] = {"by_window": analysis["by_window"], "splits": analysis["splits"], "classification": analysis["classification"]}
    if (INTELLIGENCE / "matrix.json").exists():
        matrix = json.loads((INTELLIGENCE / "matrix.json").read_text())
        body["market_intelligence"] = {"summary": matrix["summary"], "by_market": matrix["by_market"]}
    return body


@router.get("/research/futures/intelligence/report", response_class=PlainTextResponse)
def intelligence_report():
    """The market intelligence report, as written by scripts/build_market_intelligence.py and its analysis. Read only."""
    path = INTELLIGENCE / "REPORT.md"
    if not path.exists():
        raise HTTPException(404, "Report not built.")
    return path.read_text()


@router.get(PREFIX + "/catalog")
def catalog():
    try:
        return service.catalog()
    except FAILURES as exc:
        raise HTTPException(409, str(exc) or type(exc).__name__) from exc


@router.post(PREFIX + "/sessions")
def create(body: CreateReplay, request: Request):
    _same_origin(request)
    try:
        return service.create(body.preset, body.session, body.slip).initial()
    except FAILURES as exc:
        raise HTTPException(409, str(exc) or type(exc).__name__) from exc


@router.get(PREFIX + "/sessions/{identity}")
def state(identity: str):
    return _session(identity).full_state()


@router.post(PREFIX + "/sessions/{identity}/step")
def step(identity: str, body: StepReplay, request: Request):
    _same_origin(request)
    return _session(identity).step(body.ticks, body.until)


@router.post(PREFIX + "/sessions/{identity}/reset")
def reset(identity: str, request: Request):
    _same_origin(request)
    return _session(identity).reset()


@router.post(PREFIX + "/sessions/{identity}/verify")
def verify_playback(identity: str, request: Request):
    _same_origin(request)
    try:
        return _session(identity).verify()
    except FAILURES as exc:
        raise HTTPException(409, str(exc) or type(exc).__name__) from exc


@router.get(PREFIX + "/sessions/{identity}/report.json")
def report(identity: str):
    session = _session(identity)
    return Response(service.report_as_json(session.report()), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="arca-replay-{session.day}-{identity[:8]}.json"'})


@router.get(PREFIX + "/sessions/{identity}/trades.csv", response_class=PlainTextResponse)
def trades(identity: str):
    session = _session(identity)
    return Response(session.trades_csv(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="arca-replay-trades-{session.day}-{identity[:8]}.csv"'})


@router.post(PREFIX + "/verify")
def verify_saved(body: VerifySaved, request: Request):
    _same_origin(request)
    try:
        return service.verify_preset(body.preset, body.slip)
    except FAILURES as exc:
        raise HTTPException(409, str(exc) or type(exc).__name__) from exc
