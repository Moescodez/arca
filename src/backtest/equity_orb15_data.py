"""Resumable Massive data build for the ORB15 equity development batch.

The broad U0 liquidity control can be reconstructed from daily grouped bars
plus minute history for a deterministic high-turnover shortlist.  U1 needs
opening-minute data for every base-eligible stock before ranking by RVOL; that
branch fails closed unless a full-market minute source is present.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import quote, urlparse

import pandas as pd
import requests
from dotenv import load_dotenv

from src.backtest.equity_orb15_spec import DATA, EXPLICIT_TICKER_EXCLUSIONS, OUT, development_sessions


BASE_URL = "https://api.massive.com"
RAW_DAILY = DATA / "raw" / "grouped_daily"
RAW_REFERENCE = DATA / "raw" / "reference"
RAW_MINUTE = DATA / "raw" / "minute"
NORMALIZED_DAILY = DATA / "normalized" / "daily"
NORMALIZED_MINUTE = DATA / "normalized" / "minute"
MANIFESTS = DATA / "manifests"
SHORTLIST_SIZE = 100
WARMUP_START = "2025-02-14"
DEVELOPMENT_END = "2026-01-02"
EARLY_CLOSES = {"2025-07-03", "2025-11-28", "2025-12-24"}
EXPECTED_EXCHANGES = {"XNAS", "XNYS"}


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _json_gzip_write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".partial")
    with gzip.open(temporary, "wt", encoding="utf-8") as handle:
        json.dump(payload, handle, separators=(",", ":"))
    temporary.replace(path)


def _json_gzip_read(path: Path) -> dict[str, Any]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


class MassiveStocksClient:
    def __init__(self, api_key: str | None = None) -> None:
        load_dotenv(Path(__file__).resolve().parents[2] / ".env")
        self.api_key = (api_key or os.getenv("MASSIVE_API_KEY") or os.getenv("POLYGON_API_KEY") or "").strip()
        if not self.api_key:
            raise ValueError("MASSIVE_API_KEY or POLYGON_API_KEY is required")

    def get(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        parsed = urlparse(url)
        if parsed.hostname not in {"api.massive.com", "api.polygon.io"}:
            raise ValueError("refusing untrusted provider pagination URL")
        query = dict(params or {})
        query["apiKey"] = self.api_key
        last: Exception | None = None
        for attempt in range(6):
            try:
                response = requests.get(url, params=query, timeout=90)
                if response.status_code == 429:
                    last = RuntimeError("Massive per-minute request limit reached")
                    time.sleep(min(2 ** attempt, 30))
                    continue
                response.raise_for_status()
                payload = response.json()
                if payload.get("status") not in {"OK", "DELAYED"}:
                    raise RuntimeError(str(payload.get("error") or payload.get("message") or payload.get("status")))
                return payload
            except (requests.RequestException, ValueError, RuntimeError) as exc:
                last = exc
                if attempt == 5:
                    break
                time.sleep(min(2 ** attempt, 30))
        raise RuntimeError(f"Massive request failed: {last}")


def _warmup_sessions() -> list[str]:
    # Exactly the twenty full weekday cash sessions immediately before the
    # frozen development start. Presidents Day is the only closure here.
    values = [stamp.date().isoformat() for stamp in pd.bdate_range(WARMUP_START, "2025-03-14")]
    values = [value for value in values if value != "2025-02-17" and value not in EARLY_CLOSES]
    if len(values) != 20:
        raise ValueError("warm-up session list must contain exactly 20 sessions")
    return values


def all_sessions() -> list[str]:
    return _warmup_sessions() + development_sessions()


def _download_daily_one(client: MassiveStocksClient, session_date: str) -> Path:
    path = RAW_DAILY / f"{session_date}.json.gz"
    if path.exists():
        return path
    payload = client.get(
        f"{BASE_URL}/v2/aggs/grouped/locale/us/market/stocks/{session_date}",
        {"adjusted": "false", "include_otc": "false"},
    )
    payload["requested_session"] = session_date
    _json_gzip_write(path, payload)
    return path


def download_grouped_daily(client: MassiveStocksClient, *, workers: int = 4) -> list[Path]:
    sessions = all_sessions()
    RAW_DAILY.mkdir(parents=True, exist_ok=True)
    pending = [value for value in sessions if not (RAW_DAILY / f"{value}.json.gz").exists()]
    if pending:
        with ThreadPoolExecutor(max_workers=max(1, min(workers, 4))) as pool:
            futures = {pool.submit(_download_daily_one, client, value): value for value in pending}
            done = 0
            for future in as_completed(futures):
                future.result()
                done += 1
                if done % 20 == 0 or done == len(pending):
                    print(f"📥 Massive grouped daily: {done}/{len(pending)} new sessions", flush=True)
    return [RAW_DAILY / f"{value}.json.gz" for value in sessions]


def normalize_grouped_daily(paths: Iterable[Path]) -> dict[str, Any]:
    NORMALIZED_DAILY.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {"sessions": 0, "rows": 0, "empty_sessions": [], "invalid_rows": 0}
    for raw_path in paths:
        session_date = raw_path.name.removesuffix(".json.gz")
        output = NORMALIZED_DAILY / f"{session_date}.csv.gz"
        if output.exists():
            frame = pd.read_csv(output)
        else:
            rows = _json_gzip_read(raw_path).get("results") or []
            frame = pd.DataFrame(rows).rename(columns={
                "T": "ticker", "o": "open", "h": "high", "l": "low", "c": "close",
                "v": "volume", "t": "window_start_ms", "n": "transactions", "vw": "vwap",
            })
            required = ["ticker", "open", "high", "low", "close", "volume", "window_start_ms"]
            if frame.empty:
                frame = pd.DataFrame(columns=["session"] + required + ["turnover_proxy"])
            else:
                frame = frame[[column for column in required + ["transactions", "vwap"] if column in frame]].copy()
                numeric = ["open", "high", "low", "close", "volume", "window_start_ms"]
                frame[numeric] = frame[numeric].apply(pd.to_numeric, errors="coerce")
                valid = (
                    frame[required].notna().all(axis=1)
                    & (frame[["open", "high", "low", "close"]] > 0).all(axis=1)
                    & (frame["volume"] >= 0)
                    & (frame["high"] >= frame[["open", "close", "low"]].max(axis=1))
                    & (frame["low"] <= frame[["open", "close", "high"]].min(axis=1))
                )
                results["invalid_rows"] += int((~valid).sum())
                frame = frame.loc[valid].copy()
                frame.insert(0, "session", session_date)
                frame["turnover_proxy"] = frame["close"] * frame["volume"]
                frame = frame.sort_values("ticker", kind="stable").drop_duplicates("ticker", keep="last")
            frame.to_csv(output, index=False, compression="gzip", float_format="%.10g")
        results["sessions"] += 1
        results["rows"] += len(frame)
        if frame.empty:
            results["empty_sessions"].append(session_date)
    return results


def build_turnover_shortlist(size: int = SHORTLIST_SIZE) -> tuple[pd.DataFrame, dict[str, str]]:
    sessions = all_sessions()
    warmup = set(_warmup_sessions())
    histories: dict[str, deque[tuple[int, float]]] = defaultdict(lambda: deque(maxlen=20))
    rows: list[dict[str, Any]] = []
    first_seen: dict[str, str] = {}
    for index, session_date in enumerate(sessions):
        frame = pd.read_csv(NORMALIZED_DAILY / f"{session_date}.csv.gz")
        current = {str(row.ticker): float(row.turnover_proxy) for row in frame.itertuples()}
        if session_date not in warmup:
            eligible = []
            expected = list(range(index - 20, index))
            for ticker in current:
                history = histories.get(ticker)
                if history is None or len(history) != 20 or [item[0] for item in history] != expected:
                    continue
                median = float(pd.Series([item[1] for item in history]).median())
                if median >= 100_000_000:
                    eligible.append((ticker, median))
            eligible.sort(key=lambda item: (-item[1], item[0]))
            for rank, (ticker, median) in enumerate(eligible[:size], 1):
                rows.append({"session": session_date, "ticker": ticker,
                             "lagged_median_turnover": median, "preclassification_rank": rank})
                first_seen.setdefault(ticker, session_date)
        for ticker, turnover in current.items():
            histories[ticker].append((index, turnover))
    shortlist = pd.DataFrame(rows)
    path = DATA / "normalized" / "turnover_shortlist.csv.gz"
    path.parent.mkdir(parents=True, exist_ok=True)
    shortlist.to_csv(path, index=False, compression="gzip", float_format="%.10g")
    return shortlist, first_seen


def _download_reference_one(client: MassiveStocksClient, ticker: str, session_date: str) -> Path:
    safe = hashlib.sha256(ticker.encode()).hexdigest()[:12]
    path = RAW_REFERENCE / f"{ticker.replace('/', '_')}__{safe}__{session_date}.json.gz"
    if path.exists():
        return path
    payload = client.get(
        f"{BASE_URL}/v3/reference/tickers/{quote(ticker, safe='')}", {"date": session_date}
    )
    payload["requested_ticker"] = ticker
    payload["requested_date"] = session_date
    _json_gzip_write(path, payload)
    return path


def download_reference_details(client: MassiveStocksClient, first_seen: dict[str, str], *, workers: int = 4) -> pd.DataFrame:
    RAW_REFERENCE.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=max(1, min(workers, 4))) as pool:
        futures = {pool.submit(_download_reference_one, client, ticker, day): ticker
                   for ticker, day in sorted(first_seen.items())}
        paths = []
        done = 0
        for future in as_completed(futures):
            paths.append(future.result())
            done += 1
            if done % 25 == 0 or done == len(futures):
                print(f"📥 Massive reference: {done}/{len(futures)} symbols", flush=True)
    rows = []
    for path in paths:
        payload = _json_gzip_read(path)
        result = payload.get("results") or {}
        ticker = str(payload.get("requested_ticker") or result.get("ticker") or "")
        name = str(result.get("name") or "")
        sic = str(result.get("sic_description") or "")
        reasons = []
        if ticker in EXPLICIT_TICKER_EXCLUSIONS:
            reasons.append("EXPLICIT_TICKER_EXCLUSION")
        if result.get("type") != "CS":
            reasons.append(f"SECURITY_TYPE_{result.get('type') or 'UNKNOWN'}")
        if result.get("primary_exchange") not in EXPECTED_EXCHANGES:
            reasons.append(f"EXCHANGE_{result.get('primary_exchange') or 'UNKNOWN'}")
        if "REIT" in name.upper() or "REAL ESTATE INVESTMENT TRUST" in sic.upper():
            reasons.append("REIT_EXCLUDED")
        security_id = result.get("share_class_figi") or (
            f"CIK:{result.get('cik')}|{ticker}" if result.get("cik") else f"TICKER:{ticker}"
        )
        rows.append({
            "ticker": ticker, "security_id": security_id, "name": name,
            "type": result.get("type"), "primary_exchange": result.get("primary_exchange"),
            "cik": result.get("cik"), "share_class_figi": result.get("share_class_figi"),
            "sic_description": sic, "reference_date": payload.get("requested_date"),
            "allowed": not reasons, "rejection_reason": "|".join(reasons),
        })
    frame = pd.DataFrame(rows).sort_values("ticker", kind="stable")
    output = DATA / "normalized" / "reference_details.csv.gz"
    frame.to_csv(output, index=False, compression="gzip")
    return frame


def _minute_dir_name(ticker: str) -> str:
    return ticker.replace("/", "_").replace(".", "_") + "__" + hashlib.sha256(ticker.encode()).hexdigest()[:10]


def _download_minutes_one(client: MassiveStocksClient, ticker: str) -> Path:
    directory = RAW_MINUTE / _minute_dir_name(ticker)
    complete = directory / "complete.json"
    if complete.exists():
        return complete
    directory.mkdir(parents=True, exist_ok=True)
    url = f"{BASE_URL}/v2/aggs/ticker/{quote(ticker, safe='')}/range/1/minute/{WARMUP_START}/{DEVELOPMENT_END}"
    params: dict[str, Any] | None = {"adjusted": "false", "sort": "asc", "limit": 50000}
    page = 1
    while url:
        path = directory / f"page_{page:04d}.json.gz"
        if path.exists():
            payload = _json_gzip_read(path)
        else:
            payload = client.get(url, params)
            payload["requested_ticker"] = ticker
            _json_gzip_write(path, payload)
        next_url = payload.get("next_url")
        if next_url and urlparse(str(next_url)).hostname not in {"api.massive.com", "api.polygon.io"}:
            raise ValueError("unsafe minute pagination URL")
        url, params = (str(next_url), None) if next_url else ("", None)
        page += 1
    receipt = {
        "ticker": ticker, "start": WARMUP_START, "end": DEVELOPMENT_END,
        "pages": page - 1,
        "raw_sha256": {path.name: _sha256(path) for path in sorted(directory.glob("page_*.json.gz"))},
    }
    complete.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return complete


def download_minutes(client: MassiveStocksClient, tickers: Iterable[str], *, workers: int = 3) -> list[Path]:
    unique = sorted(set(tickers))
    RAW_MINUTE.mkdir(parents=True, exist_ok=True)
    paths = []
    with ThreadPoolExecutor(max_workers=max(1, min(workers, 3))) as pool:
        futures = {pool.submit(_download_minutes_one, client, ticker): ticker for ticker in unique}
        done = 0
        for future in as_completed(futures):
            paths.append(future.result())
            done += 1
            if done % 10 == 0 or done == len(futures):
                print(f"📥 Massive minute histories: {done}/{len(futures)} symbols", flush=True)
    return paths


def normalize_minutes(tickers: Iterable[str]) -> tuple[dict[str, Any], pd.DataFrame]:
    NORMALIZED_MINUTE.mkdir(parents=True, exist_ok=True)
    allowed_sessions = set(all_sessions())
    quality_rows = []
    for ticker in sorted(set(tickers)):
        output = NORMALIZED_MINUTE / f"{_minute_dir_name(ticker)}.csv.gz"
        if output.exists():
            frame = pd.read_csv(output)
        else:
            frames = []
            for path in sorted((RAW_MINUTE / _minute_dir_name(ticker)).glob("page_*.json.gz")):
                rows = _json_gzip_read(path).get("results") or []
                if rows:
                    frames.append(pd.DataFrame(rows))
            if not frames:
                frame = pd.DataFrame(columns=["ticker", "timestamp_utc", "session", "open", "high", "low", "close", "volume"])
            else:
                frame = pd.concat(frames, ignore_index=True).rename(columns={
                    "t": "window_start_ms", "o": "open", "h": "high", "l": "low", "c": "close",
                    "v": "volume", "n": "transactions", "vw": "vwap",
                })
                frame["timestamp_utc"] = pd.to_datetime(frame["window_start_ms"], unit="ms", utc=True)
                local = frame["timestamp_utc"].dt.tz_convert("America/New_York")
                frame["session"] = local.dt.date.astype(str)
                clock = local.dt.time
                frame = frame[
                    frame["session"].isin(allowed_sessions)
                    & (clock >= pd.Timestamp("09:30").time())
                    & (clock < pd.Timestamp("16:00").time())
                ].copy()
                frame.insert(0, "ticker", ticker)
                keep = ["ticker", "timestamp_utc", "session", "open", "high", "low", "close", "volume",
                        "transactions", "vwap"]
                frame = frame[[column for column in keep if column in frame]].sort_values("timestamp_utc", kind="stable")
                frame = frame.drop_duplicates("timestamp_utc", keep="last")
            frame.to_csv(output, index=False, compression="gzip", float_format="%.10g")
        numeric = [column for column in ["open", "high", "low", "close", "volume"] if column in frame]
        invalid_geometry = 0
        if not frame.empty:
            values = frame[numeric].apply(pd.to_numeric, errors="coerce")
            invalid_geometry = int((
                values.isna().any(axis=1)
                | (values[["open", "high", "low", "close"]] <= 0).any(axis=1)
                | (values["volume"] < 0)
                | (values["high"] < values[["open", "low", "close"]].max(axis=1))
                | (values["low"] > values[["open", "high", "close"]].min(axis=1))
            ).sum())
        quality_rows.append({
            "ticker": ticker, "bars": len(frame), "sessions": int(frame["session"].nunique()) if len(frame) else 0,
            "first_timestamp_utc": None if frame.empty else str(frame["timestamp_utc"].iloc[0]),
            "last_timestamp_utc": None if frame.empty else str(frame["timestamp_utc"].iloc[-1]),
            "invalid_geometry": invalid_geometry, "sha256": _sha256(output),
            "admitted": bool(len(frame) and invalid_geometry == 0),
        })
    quality = pd.DataFrame(quality_rows)
    quality.to_csv(OUT / "minute_data_quality.csv", index=False)
    return {
        "symbols": len(quality), "admitted_symbols": int(quality["admitted"].sum()),
        "bars": int(quality["bars"].sum()), "invalid_geometry": int(quality["invalid_geometry"].sum()),
    }, quality


def _load_minute(ticker: str) -> pd.DataFrame:
    path = NORMALIZED_MINUTE / f"{_minute_dir_name(ticker)}.csv.gz"
    frame = pd.read_csv(path)
    frame["timestamp_utc"] = pd.to_datetime(frame["timestamp_utc"], utc=True)
    frame["timestamp_et"] = frame["timestamp_utc"].dt.tz_convert("America/New_York")
    return frame


def build_u0_candidates(shortlist: pd.DataFrame, reference: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, dict[str, Any]]:
    reference_map = reference.set_index("ticker").to_dict("index")
    minute_cache = {ticker: _load_minute(ticker) for ticker in sorted(shortlist["ticker"].unique())
                    if (NORMALIZED_MINUTE / f"{_minute_dir_name(ticker)}.csv.gz").exists()}
    selected_rows, rejection_rows = [], []
    incomplete = []
    for session_date, day in shortlist.groupby("session", sort=True):
        accepted_ids: set[str] = set()
        day_selected = 0
        for row in day.sort_values(["lagged_median_turnover", "ticker"], ascending=[False, True]).itertuples():
            ref = reference_map.get(str(row.ticker))
            reason = ""
            opening_price = math.nan
            or_bars = 0
            if not ref:
                reason = "REFERENCE_UNAVAILABLE"
            elif not bool(ref["allowed"]):
                reason = str(ref["rejection_reason"])
            elif str(ref["security_id"]) in accepted_ids:
                reason = "DUPLICATE_SECURITY_ID_ALIAS"
            elif row.ticker not in minute_cache:
                reason = "MINUTE_DATA_UNAVAILABLE"
            else:
                minute = minute_cache[row.ticker]
                opening = minute[
                    minute["session"].astype(str).eq(str(session_date))
                    & (minute["timestamp_et"].dt.time >= pd.Timestamp("09:30").time())
                    & (minute["timestamp_et"].dt.time < pd.Timestamp("09:45").time())
                ]
                or_bars = int(opening["timestamp_et"].nunique())
                if or_bars:
                    opening_price = float(opening.sort_values("timestamp_et").iloc[0]["open"])
                if or_bars != 15:
                    reason = f"OPENING_RANGE_INCOMPLETE_{or_bars}_OF_15"
                elif opening_price < 10:
                    reason = "OPENING_PRICE_BELOW_10"
            if reason:
                rejection_rows.append({
                    "session": session_date, "universe": "U0_LIQUID_CONTROL", "ticker": row.ticker,
                    "preclassification_rank": int(row.preclassification_rank),
                    "lagged_median_turnover": float(row.lagged_median_turnover),
                    "stage": "price_liquidity_ready", "reason": reason,
                    "opening_price": opening_price, "opening_bar_count": or_bars,
                })
                continue
            ref = reference_map[str(row.ticker)]
            accepted_ids.add(str(ref["security_id"]))
            day_selected += 1
            selected_rows.append({
                "session": session_date, "universe": "U0_LIQUID_CONTROL", "rank": day_selected,
                "ticker": row.ticker, "security_id": ref["security_id"],
                "lagged_median_turnover": float(row.lagged_median_turnover),
                "opening_price": opening_price, "rvol15_20": None,
                "market_cap": None, "daily_atr_percent": None,
            })
            if day_selected == 20:
                break
        if day_selected < 20:
            incomplete.append({"session": session_date, "selected": day_selected})
    selected = pd.DataFrame(selected_rows)
    rejections = pd.DataFrame(rejection_rows)
    return selected, rejections, {
        "sessions": len(development_sessions()), "sessions_with_20": int(selected.groupby("session").size().eq(20).sum()),
        "incomplete_sessions": incomplete, "selected_rows": len(selected),
        "shortlist_size": int(shortlist.groupby("session").size().max()),
    }


def build_u0_dataset(*, workers: int = 4, shortlist_size: int = SHORTLIST_SIZE) -> dict[str, Any]:
    OUT.mkdir(parents=True, exist_ok=True)
    MANIFESTS.mkdir(parents=True, exist_ok=True)
    client = MassiveStocksClient()
    raw_daily = download_grouped_daily(client, workers=workers)
    daily_quality = normalize_grouped_daily(raw_daily)
    shortlist, first_seen = build_turnover_shortlist(shortlist_size)
    reference = download_reference_details(client, first_seen, workers=workers)
    allowed = set(reference.loc[reference["allowed"].astype(bool), "ticker"].astype(str))
    needed = sorted(allowed & set(shortlist["ticker"].astype(str)))
    download_minutes(client, needed, workers=min(workers, 3))
    minute_quality, quality_frame = normalize_minutes(needed)
    admitted = set(quality_frame.loc[quality_frame["admitted"].astype(bool), "ticker"].astype(str))
    shortlist = shortlist[shortlist["ticker"].isin(admitted)].copy()
    selected, rejections, candidate_quality = build_u0_candidates(shortlist, reference)
    selected.to_csv(OUT / "daily_candidate_lists.csv", index=False)
    rejections.to_csv(OUT / "decision_rejections.csv", index=False)
    u1_blocker = {
        "status": "BLOCKED_DATA_DEPENDENCY",
        "missing_field": "full-market first-15-minute bars for every base-eligible security and its prior 20 sessions",
        "reason": "REST can retrieve per-ticker bars, but an exact U1 ranking would require large redundant full-day downloads. Massive full-market minute flat-file S3 credentials are not present locally.",
        "supported_free_method": "Massive Stocks minute-aggregate flat files under the existing subscription, if the account's S3 Access Key and Secret Key are supplied.",
        "fabricated_workaround_used": False,
    }
    u2_blocker = {
        "status": "BLOCKED_DATA_DEPENDENCY",
        "missing_field": "point-in-time market capitalization with publication/effective timestamps, plus U1 full-market opening bars",
        "reason": "Massive aggregate/reference responses used here do not supply point-in-time market cap. Current cap is not substituted.",
        "fabricated_workaround_used": False,
    }
    manifest = {
        "schema_version": "equity_orb15_data_manifest_v1",
        "provider": "Massive",
        "incremental_cost_usd": 0,
        "development_sessions": {"count": len(development_sessions()), "first": development_sessions()[0], "last": development_sessions()[-1]},
        "warmup_sessions": _warmup_sessions(),
        "daily_quality": daily_quality,
        "minute_quality": minute_quality,
        "candidate_quality": candidate_quality,
        "u0_status": "ADMITTED" if not candidate_quality["incomplete_sessions"] else "ADMITTED_WITH_INCOMPLETE_SESSIONS",
        "u1_status": u1_blocker,
        "u2_status": u2_blocker,
        "short_scope": "BLOCKED_WITHOUT_POINT_IN_TIME_LOCATE_AND_BORROW_COSTS",
        "artifacts": {},
    }
    for path in [OUT / "daily_candidate_lists.csv", OUT / "decision_rejections.csv",
                 OUT / "minute_data_quality.csv", DATA / "normalized" / "turnover_shortlist.csv.gz",
                 DATA / "normalized" / "reference_details.csv.gz"]:
        if path.exists():
            manifest["artifacts"][str(path.relative_to(Path(__file__).resolve().parents[2]))] = _sha256(path)
    output = MANIFESTS / "development_u0.json"
    output.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest

