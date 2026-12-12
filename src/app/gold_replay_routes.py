"""Gold (MGC) historical replay API. Future bars stay on the server until the clock reaches them."""
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from src.app.standalone_routes import _same_origin
from src.backtest import replay_engine
from src.backtest.gold import replay_service_gold as service

router = APIRouter()
PREFIX = "/api/gold-research/replay"
FAILURES = (ValueError, OSError, KeyError, AssertionError, replay_engine.ReplayInvariantError)


class CreateGoldReplay(BaseModel):
    model_config = {"extra": "forbid"}
    preset: str = Field(max_length=80)
    session: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


class StepGoldReplay(BaseModel):
    model_config = {"extra": "forbid"}
    ticks: int = Field(default=1, ge=1, le=1440)
    until: Optional[Literal["event", "bar"]] = None


def _session(identity):
    try:
        return service.get(identity)
    except service.GoldReplayRefused as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get(PREFIX + "/catalog")
def catalog():
    try:
        return service.catalog()
    except FAILURES as exc:
        raise HTTPException(409, str(exc) or type(exc).__name__) from exc


@router.post(PREFIX + "/sessions")
def create(body: CreateGoldReplay, request: Request):
    _same_origin(request)
    try:
        return service.create(body.preset, body.session).initial()
    except FAILURES as exc:
        raise HTTPException(409, str(exc) or type(exc).__name__) from exc


@router.post(PREFIX + "/sessions/{identity}/step")
def step(identity: str, body: StepGoldReplay, request: Request):
    _same_origin(request)
    return _session(identity).step(body.ticks, body.until)


@router.post(PREFIX + "/sessions/{identity}/reset")
def reset(identity: str, request: Request):
    _same_origin(request)
    return _session(identity).reset()


@router.post(PREFIX + "/sessions/{identity}/verify")
def verify(identity: str, request: Request):
    _same_origin(request)
    try:
        return _session(identity).verify()
    except FAILURES as exc:
        raise HTTPException(409, str(exc) or type(exc).__name__) from exc
