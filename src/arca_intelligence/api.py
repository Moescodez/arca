"""HTTP contract `/api/arca/v1`. Documented in docs/arca_intelligence/API_CONTRACTS.md.

Read only, apart from the in-memory chart of an ask. No route registers, runs, writes or trades.
"""
from __future__ import annotations

import re
from typing import Any, Literal, Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

from src.arca_intelligence import API_VERSION, data, decisions, experiments, history, intelligence, overview, paper, research, system

router = APIRouter(prefix="/api/arca/v1")
SYMBOL = r"^[A-Z0-9]{1,6}$"


def _fail(exc: Exception, status: int = 409) -> HTTPException:
    return HTTPException(status, {"code": type(exc).__name__, "message": str(exc) or type(exc).__name__})


@router.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "api_version": API_VERSION, "read_only": True}


@router.get("/system")
def system_status() -> dict[str, Any]:
    return system.status()


@router.get("/markets")
def markets() -> dict[str, Any]:
    return {"markets": data.sources(), "timeframes": list(data.TIMEFRAMES), "classification": data.CLASSIFICATION}


@router.get("/bars/{symbol}")
def bars(symbol: str, timeframe: str = Query("5", pattern=r"^(1|5|15|30|60|D)$"),
         sessions: Optional[int] = Query(None, ge=1, le=data.MAX_SESSIONS),
         end_session: Optional[str] = Query(None, pattern=r"^\d{4}-\d{2}-\d{2}$")) -> dict[str, Any]:
    if not re.match(SYMBOL, symbol):
        raise HTTPException(422, {"code": "INVALID_SYMBOL", "message": "Symbol must be 1-6 capital letters or digits"})
    try:
        return data.bars(symbol, timeframe, sessions, end_session)
    except data.DataRefused as exc:
        raise _fail(exc, 404 if "not an admitted" in str(exc) else 409) from exc


@router.get("/strategies")
def strategies(market: Optional[str] = None, family: Optional[str] = None, model: Optional[str] = None) -> dict[str, Any]:
    try:
        return research.strategy_rows(market, family, model)
    except FileNotFoundError as exc:
        raise _fail(exc, 404) from exc


@router.get("/runs")
def runs() -> dict[str, Any]:
    return {"runs": research.saved_runs()}


@router.get("/runs/{study}/{run_id}/trades")
def run_trades(study: str, run_id: str) -> dict[str, Any]:
    try:
        return research.markers(f"{study}/{run_id}")
    except KeyError as exc:
        raise _fail(exc, 404) from exc
    except Exception as exc:
        raise _fail(exc) from exc


@router.get("/registry")
def registry(strategy: Optional[str] = Query(None, max_length=160), event_type: Optional[str] = Query(None, max_length=60),
             offset: int = Query(0, ge=0), limit: int = Query(100, ge=1, le=200)) -> dict[str, Any]:
    return research.registry_events(strategy, event_type, offset, limit)


@router.get("/vault/search")
def vault_search(q: str = Query(..., min_length=1, max_length=200),
                 kinds: str = Query("record,registry,document", pattern=r"^(record|registry|document)(,(record|registry|document))*$"),
                 limit: int = Query(40, ge=1, le=100)) -> dict[str, Any]:
    return research.search(q, tuple(kinds.split(",")), limit)


@router.get("/vault/documents")
def vault_documents() -> dict[str, Any]:
    docs = research.documents()
    return {"documents": [{k: v for k, v in d.items() if k != "_text"} for d in sorted(docs, key=lambda d: -d["modified"])]}


@router.get("/vault/document")
def vault_document(path: str = Query(..., max_length=300)) -> dict[str, Any]:
    try:
        return research.read_document(path)
    except PermissionError as exc:
        raise _fail(exc, 403) from exc


class Ask(BaseModel):
    model_config = {"extra": "forbid"}
    question: str = Field(min_length=1, max_length=500)
    provider: Literal["retrieval", "local"] = "retrieval"
    market: Optional[str] = Field(None, max_length=12)
    strategy: Optional[str] = Field(None, max_length=160)
    experiment_id: Optional[str] = Field(None, max_length=160)


@router.get("/intelligence/providers")
def intelligence_providers() -> dict[str, Any]:
    return {"providers": intelligence.providers()}


@router.post("/intelligence/ask")
def intelligence_ask(body: Ask) -> dict[str, Any]:
    try:
        return intelligence.ask(body.question, {"market": body.market, "strategy": body.strategy, "experiment_id": body.experiment_id}, body.provider)
    except ValueError as exc:
        raise _fail(exc, 422) from exc


# ---- historical replay: admitted bar datasets, causal frames, context (src/arca_intelligence/history.py) ----
@router.get("/history/datasets")
def history_datasets() -> dict[str, Any]:
    return history.datasets()


@router.get("/history/sessions")
def history_sessions(dataset: str = Query(..., max_length=60, pattern=r"^[A-Z0-9-]+$")) -> dict[str, Any]:
    try:
        return history.sessions(dataset)
    except history.HistoryRefused as exc:
        raise _fail(exc, 404) from exc


@router.get("/history/frame")
def history_frame(dataset: str = Query(..., max_length=60, pattern=r"^[A-Z0-9-]+$"),
                  session: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
                  cursor_ms: Optional[int] = Query(None, ge=0)) -> dict[str, Any]:
    try:
        return history.frame(dataset, session, cursor_ms)
    except history.HistoryRefused as exc:
        raise _fail(exc, 404) from exc


# ---- paper-trading workstation: read-only views of the engine's journals (src/arca_intelligence/paper.py) ----
@router.get("/paper/catalog")
def paper_catalog() -> dict[str, Any]:
    return paper.catalog()


@router.get("/paper/frame")
def paper_frame(run: str = Query(..., max_length=120, pattern=r"^[a-z]+(:[A-Za-z0-9_]+)+$"),
                session: str = Query(..., pattern=r"^\d{4}-\d{2}-\d{2}$"),
                cursor_ms: Optional[int] = Query(None, ge=0), until: Optional[str] = Query(None, pattern=r"^event$")) -> dict[str, Any]:
    try:
        return paper.frame(run, session, cursor_ms, until)
    except paper.PaperRefused as exc:
        raise _fail(exc, 404) from exc


@router.get("/paper/performance")
def paper_performance(run: str = Query(..., max_length=120, pattern=r"^[a-z]+(:[A-Za-z0-9_]+)+$")) -> dict[str, Any]:
    try:
        return paper.performance(run)
    except paper.PaperRefused as exc:
        raise _fail(exc, 404) from exc


@router.get("/paper/forward")
def paper_forward() -> dict[str, Any]:
    return paper.forward_state()


@router.get("/paper/health")
def paper_health() -> dict[str, Any]:
    return paper.health_view()


@router.get("/paper/forward/latest-bars")
def paper_forward_bars() -> dict[str, Any]:
    try:
        return paper.latest_forward_bars()
    except paper.PaperRefused as exc:
        raise _fail(exc, 404) from exc


@router.get("/paper/accounts")
def paper_accounts() -> dict[str, Any]:
    return paper.accounts()


# ---- decision intelligence: decision memory, research notes, daily reports (src/arca_intelligence/decisions.py) ----
_SOURCE = Query(..., pattern=r"^(forward|synthetic)$")


@router.get("/decisions/sources")
def decision_sources() -> dict[str, Any]:
    return decisions.sources()


@router.get("/decisions/list")
def decision_list(source: str = _SOURCE) -> dict[str, Any]:
    try:
        return decisions.decisions(source)
    except decisions.DecisionsRefused as exc:
        raise _fail(exc, 404) from exc


@router.get("/decisions/record")
def decision_record(source: str = _SOURCE, id: str = Query(..., max_length=200)) -> dict[str, Any]:  # noqa: A002
    try:
        return decisions.record(source, id)
    except decisions.DecisionsRefused as exc:
        raise _fail(exc, 404) from exc


@router.get("/decisions/notes")
def decision_notes(source: str = _SOURCE) -> dict[str, Any]:
    try:
        return decisions.notes(source)
    except decisions.DecisionsRefused as exc:
        raise _fail(exc, 404) from exc


@router.get("/decisions/report")
def decision_report(source: str = _SOURCE) -> dict[str, Any]:
    try:
        return decisions.report(source)
    except decisions.DecisionsRefused as exc:
        raise _fail(exc, 404) from exc


# ---- completed registered experiments: saved, bound evidence only (src/arca_intelligence/experiments.py) ----
_EXPERIMENT = Query(..., max_length=60, pattern=r"^[a-z0-9_]+$")
_TRIAL = Query(..., max_length=80, pattern=r"^[A-Za-z0-9_-]+$")


@router.get("/experiments/list")
def experiment_list() -> dict[str, Any]:
    return experiments.experiments()


@router.get("/experiments/summary")
def experiment_summary(key: str = _EXPERIMENT) -> dict[str, Any]:
    try:
        return experiments.summary(key)
    except (experiments.ExperimentsRefused, paper.PaperRefused) as exc:
        raise _fail(exc, 404) from exc


@router.get("/experiments/trades")
def experiment_trades(key: str = _EXPERIMENT, trial: str = _TRIAL) -> dict[str, Any]:
    try:
        return experiments.trades(key, trial)
    except (experiments.ExperimentsRefused, paper.PaperRefused) as exc:
        raise _fail(exc, 404) from exc


@router.get("/experiments/trace")
def experiment_trace(key: str = _EXPERIMENT, trial: str = _TRIAL, id: str = Query(..., max_length=200)) -> dict[str, Any]:  # noqa: A002
    try:
        return experiments.trace(key, trial, id)
    except (experiments.ExperimentsRefused, paper.PaperRefused) as exc:
        raise _fail(exc, 404) from exc


# ---- Arca Brief and Results: plain-language views over the records above (src/arca_intelligence/overview.py) ----
@router.get("/brief")
def brief() -> dict[str, Any]:
    return overview.brief()


@router.get("/results")
def results() -> dict[str, Any]:
    return overview.results()


@router.get("/options/brief")
def saved_options_brief() -> dict[str, Any]:
    from src.arca_intelligence.portable import options_brief
    try:
        return options_brief()
    except (ValueError, OSError) as exc:
        raise _fail(exc) from exc


@router.get("/options/brief/view", response_class=HTMLResponse)
def saved_options_view():
    import html
    saved = saved_options_brief()
    # Escape stored Markdown as text: it cannot inject active HTML into the private app.
    body = '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ARCA Options saved brief</title><h1>ARCA Options</h1><p>Saved research, not live quotes. No recommendation is upgraded by this view.</p><pre style="white-space:pre-wrap;overflow-wrap:anywhere;font:16px system-ui">' + html.escape(saved['text']) + '</pre></html>'
    return HTMLResponse(body, headers={"Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'"})


@router.get("/portable-report")
def portable_report():
    from src.arca_intelligence.portable import report
    try:
        body = report(overview.brief(), overview.results())
    except (ValueError, OSError) as exc:
        raise _fail(exc) from exc
    return Response(body, media_type="text/html", headers={
        "Content-Disposition": 'attachment; filename="ARCA-saved-research.html"',
        "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'",
    })
