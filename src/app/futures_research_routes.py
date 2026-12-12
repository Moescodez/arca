"""Thin operator interface to the development research engine."""
from typing import Literal
import re
from fastapi import APIRouter, HTTPException, Request, Query
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel
from src.app.standalone_routes import _same_origin
from src.backtest import research_workbench as engine

router=APIRouter()

class ResearchRequest(BaseModel):
    instrument: Literal['MNQ','MES','M2K','NQ','ES','RTY']='MNQ'
    timeframe: Literal[5,15,30,60]=5
    htf: Literal[60]=60
    family: Literal['OR_RETEST','TREND_PULLBACK','STRUCTURE_RECLAIM']='OR_RETEST'
    exit: Literal['2R','3R']='2R'
    dataset: str=engine.DATASET
    mode: Literal['reuse_verified','local_replay']='reuse_verified'

@router.get('/research/futures',response_class=HTMLResponse)
def page():
    return (engine.ROOT/'src/ui/futures_research.html').read_text()

@router.get('/api/futures-research/catalog')
def catalog():
    try:return engine.catalog()
    except (ValueError, OSError, KeyError) as exc:raise HTTPException(409,str(exc)) from exc

@router.get('/api/futures-research/runs')
def runs():return engine.saved()

@router.post('/api/futures-research/run')
def run(body:ResearchRequest,request:Request):
    _same_origin(request)
    try:return engine.run(body.model_dump())
    except (ValueError,OSError,KeyError,RuntimeError,AssertionError) as exc:
        raise HTTPException(409,str(exc) or type(exc).__name__) from exc

@router.get('/api/futures-research/runs/{identity}')
def result(identity:str):
    if not re.fullmatch(r'[a-f0-9]{24}',identity):raise HTTPException(404,'Unknown run')
    path=engine.OUTPUT/identity/'result.json'
    if not path.exists():raise HTTPException(404,'Run not complete')
    try:
        report=engine.load_saved(path)
    except (ValueError,OSError) as exc:raise HTTPException(409,str(exc)) from exc
    return JSONResponse(report,headers={'Content-Disposition':f'attachment; filename="thesisforge-{identity}.json"'})

@router.get('/api/futures-research/specification',response_class=PlainTextResponse)
def specification():return (engine.STUDY/'STRATEGY_SPECIFICATIONS.md').read_text()

@router.get('/api/futures-research/native-rankings')
def native_rankings():
    """Existing completed evidence only; no outcome execution or provider calls."""
    rows=[]
    try:
        engine.binding()
        for tf in (5,15):
            for family in engine.FAMILIES:
                for exit_name in ('2R','3R'):
                    body=ResearchRequest(timeframe=tf,family=family,exit=exit_name).model_dump()
                    config=engine.config_for(body)
                    result=engine.native_result(config)
                    rows.append({'request':body,'net_profit':result['net_profit'],
                                 'stress_net':result['runs']['3']['verified_net_usd'],
                                 'trades':len(result['trades']),'funded_status':result['funded_status']})
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc
    return sorted(rows,key=lambda r:r['net_profit'],reverse=True)


@router.get('/api/futures-research/parity')
def parity():
    from src.backtest.research_evidence import PARITY, digest
    if not PARITY.exists():raise HTTPException(404,'Comparison not available')
    if digest(PARITY)!=PARITY.with_suffix('.sha256').read_text().strip():raise HTTPException(409,'Parity receipt integrity check failed')
    return engine.read(PARITY)

from pydantic import Field
from src.research import futures_controller as controller

class ObjectiveRequest(BaseModel):
    objective: str=Field(min_length=10,max_length=2000)
    approved: bool=False
    mode: Literal['reuse_verified','local_replay']='reuse_verified'
    max_experiments: int=Field(default=1,ge=1,le=12)
    max_seconds: int=Field(default=120,ge=10,le=600)
    max_memory_mb: int=Field(default=512,ge=256,le=768)
    max_data_mb: int=Field(default=32,ge=1,le=64)
    delay_minutes: int=Field(default=0,ge=0,le=10080)
    api_budget_usd: Literal[0]=0
    timeframes: list[Literal[5,15]]=Field(default=[5,15],min_length=1)
    families: list[Literal['OR_RETEST','TREND_PULLBACK','STRUCTURE_RECLAIM']]=Field(default=['OR_RETEST','TREND_PULLBACK','STRUCTURE_RECLAIM'],min_length=1)
    exits: list[Literal['2R','3R']]=Field(default=['2R','3R'],min_length=1)
    adverse_cost_scenario: bool=False

@router.get('/api/futures-research/controller')
def controller_status():
    return {'jobs':controller.jobs(),'worker_alive':controller.worker_alive(),'batch_filters':True,
            'backend':'deterministic_local_rules','api_spend_usd':0,'broker_execution_enabled':False}

@router.post('/api/futures-research/controller')
def create_objective(body:ObjectiveRequest,request:Request):
    _same_origin(request)
    try:return controller.submit(body.model_dump())
    except (ValueError,OSError) as exc:raise HTTPException(409,str(exc)) from exc

@router.post('/api/futures-research/controller/{identity}/{action}')
def control_objective(identity:str,action:Literal['pause','resume','cancel'],request:Request):
    _same_origin(request)
    try:return controller.control(identity,action)
    except ValueError as exc:raise HTTPException(409,str(exc)) from exc

@router.get('/api/futures-research/controller/{identity}/report')
def controller_report(identity:str):
    if not re.fullmatch(r'[a-f0-9]{32}',identity):raise HTTPException(404,'Unknown job')
    path=controller.HOME/identity/'report.json'
    if not path.exists():raise HTTPException(404,'No saved checkpoint report yet')
    if engine.sha(path)!=path.with_suffix('.sha256').read_text():raise HTTPException(409,'Report integrity mismatch')
    return JSONResponse(engine.read(path),headers={'Content-Disposition':f'attachment; filename="research-{identity}.json"'})

class LocalAIRequest(ObjectiveRequest):
    model_config={'extra':'forbid'}
    adverse_cost_scenario:bool=False
    review_result_id:str|None=Field(default=None,pattern=r'^[a-f0-9]{24}$')
    max_model_calls:int=Field(default=8,ge=6,le=12)
    max_output_tokens:int=Field(default=384,ge=128,le=512)
    max_seconds:int=Field(default=240,ge=30,le=600)
    mode:Literal['reuse_verified','local_replay','native_development']='local_replay'

@router.get('/api/futures-research/local-ai')
def local_ai_status():
    from src.ai import local_provider
    result=local_provider.status()
    resource=engine.ROOT/'reports/futures/local_ai/runtime_status.json'
    if resource.exists():result['resources']=engine.read(resource)
    benchmark=engine.ROOT/'reports/futures/local_ai/benchmark.json'
    if benchmark.exists():result['benchmark']=engine.read(benchmark)
    return result

@router.post('/api/futures-research/local-ai')
def local_ai_start(body:LocalAIRequest,request:Request):
    _same_origin(request)
    from src.research import local_brain
    try:return local_brain.submit(body.model_dump())
    except (ValueError,OSError,KeyError) as exc:raise HTTPException(409,str(exc)) from exc

@router.get('/api/futures-research/memory')
def local_memory(q:str=Query(default='MNQ',max_length=200)):
    from src.research.local_brain import memory_search
    try:return memory_search(q)
    except (ValueError,OSError) as exc:raise HTTPException(409,str(exc)) from exc

# Independent macOS connector: only observed capabilities are enabled.
from src.research import tradingview_desktop

@router.get('/api/futures-research/tradingview-desktop')
def desktop_status():
    return tradingview_desktop.status()

@router.post('/api/futures-research/tradingview-desktop')
def desktop_action(body: tradingview_desktop.DesktopAction, request: Request):
    _same_origin(request)
    try: return tradingview_desktop.execute(body)
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc

@router.post('/api/futures-research/tradingview-desktop/ai-observe')
def desktop_ai_observe(request: Request):
    _same_origin(request)
    try: return tradingview_desktop.ai_observe()
    except (ValueError, OSError, RuntimeError) as exc: raise HTTPException(409, str(exc)) from exc

@router.get('/api/futures-research/tradingview-desktop/captures/{identity}/{index}')
def desktop_capture(identity: str, index: int):
    from fastapi.responses import FileResponse
    try: return FileResponse(tradingview_desktop.capture_path(identity,index),media_type='image/png')
    except (ValueError, OSError, KeyError, IndexError) as exc:
        raise HTTPException(404,'Capture unavailable or failed integrity verification') from exc


@router.get('/api/futures-research/native-capability')
def native_capability():
    from src.research import tradingview_workflow
    return tradingview_workflow.preflight()


@router.get('/api/futures-research/autonomy')
def autonomy():
    from src.research.autonomy_scorecard import scorecard
    return scorecard()
