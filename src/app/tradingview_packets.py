"""Routes for TradingView research packets: prepare, register, record the owner's native summary, compare."""
from __future__ import annotations

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import PlainTextResponse

from src.research import tradingview_packet as packets

router = APIRouter()


def _guard(call, *args):
    try:
        return call(*args)
    except packets.PacketError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None


@router.get("/api/tradingview-packets")
def list_packets() -> dict:
    return {"packets": packets.list_packets(), "provenance": packets.PROVENANCE}


@router.get("/api/tradingview-packets/{packet_id}")
def packet(packet_id: str) -> dict:
    built = _guard(packets.packet, packet_id)
    built.pop("_rows", None)
    return {**built, "results": _guard(packets.results, packet_id)}


@router.get("/api/tradingview-packets/{packet_id}/pine", response_class=PlainTextResponse)
def pine(packet_id: str) -> str:
    return _guard(packets.pine_source, packet_id)


@router.post("/api/tradingview-packets/{packet_id}/register")
def register(packet_id: str, payload: dict = Body(default={})) -> dict:
    return {"registered": _guard(packets.register, packet_id, bool(payload.get("results_seen")))}


@router.post("/api/tradingview-packets/{packet_id}/results")
def record(packet_id: str, payload: dict = Body(...)) -> dict:
    return {"recorded": _guard(packets.record, packet_id, payload)}


@router.post("/api/tradingview-packets/{packet_id}/import-latest")
def import_latest(packet_id: str) -> dict:
    try:
        return {"imported": packets.import_trade_list(packet_id)}
    except PermissionError:
        raise HTTPException(status_code=400, detail="Arca's server may not read Downloads on this Mac. Use Choose CSV instead") from None
    except packets.PacketError as error:
        raise HTTPException(status_code=400, detail=str(error)) from None


@router.post("/api/tradingview-packets/{packet_id}/import")
def import_file(packet_id: str, payload: dict = Body(...)) -> dict:
    text, name = payload.get("text"), payload.get("filename")
    if not isinstance(text, str) or len(text) > 5_000_000 or not isinstance(name, str):
        raise HTTPException(status_code=400, detail="Send the CSV text and its file name")
    return {"imported": _guard(packets.import_trade_list, packet_id, text, name, payload.get("scenario"))}
