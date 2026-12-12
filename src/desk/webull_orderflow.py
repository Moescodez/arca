"""Order-flow summaries from Webull replies (Arca .venv, pure functions; display only, nothing stored).

Webull's response layouts for footprint, ticks, capital flow and NOII are not documented in the SDK. Parsing accepts the
common key names, reports `fields_available`, and leaves a figure out rather than guess it. No figure here is a signal:
it describes what traded, as reported by Webull, for the owner to read.

- footprint / futures_footprint: per bar, buy volume (trades at the ask) and sell volume (trades at the bid) when the
  reply gives them, delta = buy - sell, cumulative delta across the bars returned, and the price level with the most
  volume (point of control) when price levels are present.
- trade_ticks / futures_ticks: buy and sell volume by the reported trade side, using the SDK's Direction codes (B, G buy;
  S, L sell; N neutral). Neutral trades are reported separately; any other code is unclassified, never assigned.
- capital_flow, auction_imbalance, futures_depth: compact rows with their fields (no derived figure).
"""
from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Tuple

ORDER_FLOW_ACTIONS = {"footprint", "futures_footprint", "trade_ticks", "futures_ticks", "capital_flow",
                      "auction_imbalance", "futures_depth"}
BUY_KEYS = ("buy_volume", "ask_volume", "active_buy_volume", "buy_vol", "ask_vol", "buy")
SELL_KEYS = ("sell_volume", "bid_volume", "active_sell_volume", "sell_vol", "bid_vol", "sell")
LEVEL_KEYS = ("price_levels", "levels", "details", "footprints", "footprint", "items")
TIME_KEYS = ("timestamp", "time", "trade_time", "start_time", "bar_time")
SIDE_KEYS = ("side", "direction", "trade_side", "bs", "trade_direction")
VOLUME_KEYS = ("volume", "size", "qty", "quantity", "trade_volume")
# Side codes as the SDK defines them (webull.data.common.direction.Direction): B and G are buys, S and L are sells,
# N is neutral. Nothing else is assigned a side.
BUY_SIDES = {"B", "G", "BUY"}
SELL_SIDES = {"S", "L", "SELL"}
NEUTRAL_SIDES = {"N"}


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool) or v is None:
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _first(row: Dict[str, Any], keys: Iterable[str]) -> Tuple[Optional[str], Any]:
    for k in keys:
        if k in row and row[k] is not None:
            return k, row[k]
    return None, None


def rows(data: Any) -> List[Dict[str, Any]]:
    """Flatten the common reply shapes ({data: [...]}, {items: [...]}, [{symbol, items/bars: [...]}]) to row dicts."""
    if isinstance(data, dict):
        for k in ("data", "items", "bars", "ticks", "result"):
            if isinstance(data.get(k), (list, dict)):
                return rows(data[k])
        return [data]
    if not isinstance(data, list):
        return []
    out: List[Dict[str, Any]] = []
    for r in data:
        if not isinstance(r, dict):
            continue
        nested = next((r[k] for k in ("bars", "items", "ticks", "result") if isinstance(r.get(k), list)), None)
        if nested is not None:
            out.extend({**x, "symbol": x.get("symbol", r.get("symbol"))} for x in nested if isinstance(x, dict))
        else:
            out.append(r)
    return out


def _levels(row: Dict[str, Any]) -> List[Dict[str, Any]]:
    _, lv = _first(row, LEVEL_KEYS)
    return [x for x in lv if isinstance(x, dict)] if isinstance(lv, list) else []


def _bar_volumes(row: Dict[str, Any]) -> Tuple[Optional[float], Optional[float], Optional[Tuple[float, float]]]:
    """(buy, sell, point of control) for one footprint bar, from bar totals or summed price levels."""
    buy, sell = _num(_first(row, BUY_KEYS)[1]), _num(_first(row, SELL_KEYS)[1])
    levels = _levels(row)
    poc = None
    if levels:
        per_level = []
        lb = ls = 0.0
        any_side = False
        for lv in levels:
            b, s = _num(_first(lv, BUY_KEYS)[1]), _num(_first(lv, SELL_KEYS)[1])
            price = _num(lv.get("price"))
            if b is not None or s is not None:
                any_side = True
                lb, ls = lb + (b or 0.0), ls + (s or 0.0)
            total = (b or 0.0) + (s or 0.0) if (b is not None or s is not None) else _num(_first(lv, VOLUME_KEYS)[1])
            if price is not None and total is not None:
                per_level.append((total, price))
        if any_side and buy is None and sell is None:
            buy, sell = lb, ls
        if per_level:
            vol, price = max(per_level)
            poc = (price, vol)
    return buy, sell, poc


def summarize_footprint(data: Any) -> Dict[str, Any]:
    bars, cum = [], 0.0
    parsed = 0
    rs = rows(data)
    for r in rs:
        buy, sell, poc = _bar_volumes(r)
        _, t = _first(r, TIME_KEYS)
        bar: Dict[str, Any] = {"symbol": r.get("symbol"), "time": t}
        if buy is not None and sell is not None:
            parsed += 1
            cum += buy - sell
            bar.update(buy_volume=buy, sell_volume=sell, delta=buy - sell, cumulative_delta=cum,
                       buy_share=round(buy / (buy + sell), 4) if buy + sell else None)
        if poc:
            bar.update(point_of_control=poc[0], point_of_control_volume=poc[1])
        bars.append(bar)
    out = {"kind": "footprint", "bars_returned": len(rs), "bars_with_buy_sell": parsed,
           "fields_available": sorted({k for r in rs[:3] for k in r}),
           "level_fields": sorted({k for r in rs[:3] for lv in _levels(r)[:3] for k in lv}), "bars": bars[-30:]}
    if parsed:
        b = sum(x.get("buy_volume", 0.0) for x in bars)
        s = sum(x.get("sell_volume", 0.0) for x in bars)
        out["totals"] = {"buy_volume": b, "sell_volume": s, "delta": b - s, "buy_share": round(b / (b + s), 4) if b + s else None}
    else:
        out["note"] = "no buy/sell volume field recognised; see fields_available"
    return out


def summarize_ticks(data: Any) -> Dict[str, Any]:
    rs = rows(data)
    buy = sell = neutral = unclassified = 0.0
    side_values: Dict[str, float] = {}
    for r in rs:
        vol = _num(_first(r, VOLUME_KEYS)[1]) or 0.0
        side = str(_first(r, SIDE_KEYS)[1] or "").upper()
        side_values[side or "(none)"] = side_values.get(side or "(none)", 0.0) + vol
        if side in BUY_SIDES:
            buy += vol
        elif side in SELL_SIDES:
            sell += vol
        elif side in NEUTRAL_SIDES:
            neutral += vol
        else:
            unclassified += vol
    classified = buy + sell
    return {"kind": "ticks", "trades_returned": len(rs), "buy_volume": buy, "sell_volume": sell,
            "neutral_volume": neutral, "unclassified_volume": unclassified, "delta": buy - sell,
            "buy_share": round(buy / classified, 4) if classified else None, "volume_by_side_value": side_values,
            "fields_available": sorted({k for r in rs[:3] for k in r}), "latest": rs[:10]}


def summarize_capital_flow(data: Any) -> Dict[str, Any]:
    """Webull capital flow rows (date, large/medium/small _in/_out): net flow per order size per day, and in total."""
    rs = rows(data)
    days = []
    for r in rs:
        day: Dict[str, Any] = {"date": r.get("date")}
        total_in = total_out = 0.0
        for size in ("large", "medium", "small"):
            i, o = _num(r.get(f"{size}_in")), _num(r.get(f"{size}_out"))
            if i is not None and o is not None:
                day[f"{size}_net"] = i - o
                total_in, total_out = total_in + i, total_out + o
        if total_in or total_out:
            day.update(net=total_in - total_out, large_share_of_gross=round(((_num(r.get("large_in")) or 0) + (_num(r.get("large_out")) or 0))
                                                                            / (total_in + total_out), 4))
        days.append(day)
    out = {"kind": "capital_flow", "row_count": len(rs), "days": days, "fields_available": sorted({k for r in rs[:3] for k in r})}
    nets = [d for d in days if "net" in d]
    if nets:
        out["totals"] = {k: sum(d.get(k, 0.0) for d in nets) for k in ("large_net", "medium_net", "small_net", "net")}
    out["definition"] = "Webull's own split of traded value into large, medium and small orders; its thresholds are not published"
    return out


def summarize(result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Order-flow summary for a fetch result, or None for other actions. Never raises on odd layouts."""
    action = result.get("action")
    if action not in ORDER_FLOW_ACTIONS or "data" not in result:
        return None
    try:
        if action in ("footprint", "futures_footprint"):
            out = summarize_footprint(result["data"])
        elif action in ("trade_ticks", "futures_ticks"):
            out = summarize_ticks(result["data"])
        elif action == "capital_flow":
            out = summarize_capital_flow(result["data"])
        else:
            rs = rows(result["data"])
            out = {"kind": action, "rows": rs[:20], "row_count": len(rs), "fields_available": sorted({k for r in rs[:3] for k in r})}
    except Exception as exc:  # odd layout: report, never guess
        out = {"kind": action, "note": f"could not parse the reply ({type(exc).__name__}); raw data is shown above"}
    out["storage"] = "DISPLAY_ONLY: not stored"
    out["reading"] = "Describes what traded, as Webull reports it. Not a signal and not evidence of an edge."
    return out
