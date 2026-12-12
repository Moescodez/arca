"""Resumable Massive ES/NQ one-minute acquisition and immutable evidence build."""

from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import os
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, Optional
from urllib.parse import urlparse

import pandas as pd
import requests

from src.backtest.futures_data_audit import MASSIVE_BASE_URL, validate_futures_bars


ROOT = Path(__file__).resolve().parents[2]
DATASET_ROOT = ROOT / "data" / "futures" / "massive"
RAW_ROOT = DATASET_ROOT / "raw"
NORMALIZED_ROOT = DATASET_ROOT / "normalized"
MANIFEST_ROOT = DATASET_ROOT / "manifests"
REPORT_ROOT = ROOT / "reports" / "futures"
MONTH_CODES = {3: "H", 6: "M", 9: "U", 12: "Z"}
DEFAULT_START = date(2025, 3, 17)  # Massive schedule history floor.
DEFAULT_END = date(2026, 10, 23)  # Last complete session at implementation time.


@dataclass(frozen=True)
class ContractWindow:
    ticker: str
    product: str
    expiry: date
    start: date
    end: date


class MassiveClient:
    """Small requests client with explicit rate limiting and no fallback source."""

    def __init__(self, api_key: str, *, min_interval_seconds: float = 13.0):
        if not api_key:
            raise ValueError("Massive/Polygon API key is required")
        self.api_key = api_key
        self.min_interval_seconds = min_interval_seconds
        self.session = requests.Session()
        self.last_request = 0.0

    def get(self, url: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        parsed = urlparse(url)
        if parsed.hostname not in {"api.massive.com", "api.polygon.io"}:
            raise ValueError("Refusing non-Massive pagination URL")
        elapsed = time.monotonic() - self.last_request
        if elapsed < self.min_interval_seconds:
            time.sleep(self.min_interval_seconds - elapsed)
        request_params = dict(params or {})
        request_params["apiKey"] = self.api_key
        response = self.session.get(url, params=request_params, timeout=60)
        self.last_request = time.monotonic()
        if response.status_code == 429:
            raise RuntimeError("Massive rate limit reached; rerun to resume from preserved pages")
        response.raise_for_status()
        payload = response.json()
        if payload.get("status") != "OK":
            raise RuntimeError(str(payload.get("error") or payload.get("message") or "Massive API error"))
        return payload


def third_friday(year: int, month: int) -> date:
    first = date(year, month, 1)
    first_friday = first + timedelta(days=(4 - first.weekday()) % 7)
    return first_friday + timedelta(days=14)


def contract_windows(product: str, start: date, end: date) -> list[ContractWindow]:
    """Relevant quarterly contracts with overlap for prior-session volume rolls."""
    product = product.upper()
    if product not in {"ES", "NQ", "RTY", "M2K"} or start >= end:
        raise ValueError("invalid product or date range")
    windows: list[ContractWindow] = []
    for year in range(start.year - 1, end.year + 2):
        for month, code in MONTH_CODES.items():
            expiry = third_friday(year, month)
            relevant_start = expiry - timedelta(days=126)
            relevant_end = min(expiry, end)
            window_start = max(relevant_start, start)
            if end < expiry <= end + timedelta(days=180) and window_start > end:
                # Deferred contracts already trade before their normal lead window.
                window_start = max(start, end - timedelta(days=42))
            if window_start <= relevant_end and expiry >= start:
                windows.append(ContractWindow(
                    ticker=f"{product}{code}{year % 10}", product=product,
                    expiry=expiry, start=window_start, end=relevant_end,
                ))
    # Include the current front and one deferred contract through the study end.
    windows.sort(key=lambda row: row.expiry)
    after = [row for row in windows if row.expiry > end]
    before_or_at = [row for row in windows if row.expiry <= end]
    keep = before_or_at + after[:2]
    return [row for row in keep if row.end >= start]


def _canonical_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _safe_next_url(payload: dict[str, Any]) -> Optional[str]:
    value = payload.get("next_url")
    if not value:
        return None
    parsed = urlparse(str(value))
    if parsed.hostname not in {"api.massive.com", "api.polygon.io"}:
        raise ValueError("Unsafe provider next_url")
    return str(value)


def _write_raw_page(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".partial")
    with gzip.open(tmp, "wt", encoding="utf-8") as handle:
        json.dump(payload, handle, separators=(",", ":"))
    tmp.replace(path)


def _read_raw_page(path: Path) -> dict[str, Any]:
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return json.load(handle)


def download_contract(client: MassiveClient, window: ContractWindow) -> Dict[str, Any]:
    raw_dir = RAW_ROOT / window.ticker
    raw_dir.mkdir(parents=True, exist_ok=True)
    complete_path = raw_dir / "complete.json"
    if complete_path.exists():
        return json.loads(complete_path.read_text(encoding="utf-8"))

    existing = sorted(raw_dir.glob("page_*.json.gz"))
    page_number = len(existing) + 1
    if existing:
        previous = _read_raw_page(existing[-1])
        next_url = _safe_next_url(previous)
        if not next_url:
            page_number = len(existing)
    else:
        next_url = f"{MASSIVE_BASE_URL}/futures/v1/aggs/{window.ticker}"

    while next_url:
        params = None
        if page_number == 1:
            params = {
                "resolution": "1min",
                "window_start.gte": window.start.isoformat(),
                "window_start.lt": (window.end + timedelta(days=1)).isoformat(),
                "limit": 50000,
                "sort": "window_start.asc",
            }
        payload = client.get(next_url, params=params)
        page_path = raw_dir / f"page_{page_number:04d}.json.gz"
        _write_raw_page(page_path, payload)
        print(f"📥 {window.ticker}: page {page_number} · {len(payload.get('results') or [])} bars", flush=True)
        next_url = _safe_next_url(payload)
        page_number += 1

    pages = sorted(raw_dir.glob("page_*.json.gz"))
    receipt = {
        "ticker": window.ticker,
        "product": window.product,
        "expiry": window.expiry.isoformat(),
        "requested_start": window.start.isoformat(),
        "requested_end": window.end.isoformat(),
        "pages": len(pages),
        "raw_sha256": {path.name: _canonical_hash(path) for path in pages},
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }
    complete_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return receipt


def normalize_contract(window: ContractWindow) -> Dict[str, Any]:
    pages = sorted((RAW_ROOT / window.ticker).glob("page_*.json.gz"))
    if not pages:
        raise FileNotFoundError(f"No raw pages for {window.ticker}")
    frames = []
    for path in pages:
        rows = _read_raw_page(path).get("results") or []
        if rows:
            frames.append(pd.DataFrame(rows))
    if not frames:
        raise ValueError(f"No provider bars for {window.ticker}")
    frame = pd.concat(frames, ignore_index=True)
    frame = frame.sort_values("window_start", kind="stable").reset_index(drop=True)
    validation = validate_futures_bars(frame, window.ticker)
    if not validation["admitted"]:
        raise ValueError(f"{window.ticker} failed validation: {validation['errors']}")
    frame.insert(0, "timestamp_utc", pd.to_datetime(frame.window_start, unit="ns", utc=True).astype(str))
    output = NORMALIZED_ROOT / f"{window.ticker}_1min.csv.gz"
    output.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(output, index=False, compression="gzip", float_format="%.10g")
    return {
        **validation,
        "path": str(output.relative_to(ROOT)),
        "sha256": _canonical_hash(output),
        "volume_nulls": int(frame.volume.isna().sum()),
        "session_count": int(frame.session_end_date.nunique()),
    }


def download_schedules(client: MassiveClient, product: str, start: date, end: date) -> Dict[str, Any]:
    url = f"{MASSIVE_BASE_URL}/futures/v1/schedules"
    params: Optional[dict[str, Any]] = {
        "product_code": product,
        "session_end_date.gte": start.isoformat(),
        "session_end_date.lte": end.isoformat(),
        "limit": 1000,
        "sort": "session_end_date.asc",
    }
    pages, rows = [], []
    while url:
        payload = client.get(url, params=params)
        pages.append(payload)
        rows.extend(payload.get("results") or [])
        url, params = _safe_next_url(payload), None
    path = RAW_ROOT / "schedules" / f"{product}_{start}_{end}.json.gz"
    _write_raw_page(path, {"status": "OK", "results": rows, "pages": len(pages)})
    return {"product": product, "events": len(rows), "path": str(path.relative_to(ROOT)), "sha256": _canonical_hash(path)}


def _load_contract(ticker: str) -> pd.DataFrame:
    path = NORMALIZED_ROOT / f"{ticker}_1min.csv.gz"
    frame = pd.read_csv(path)
    frame["timestamp_utc"] = pd.to_datetime(frame.timestamp_utc, utc=True)
    return frame


def build_continuous_series(product: str, windows: list[ContractWindow]) -> Dict[str, Any]:
    frames = {window.ticker: _load_contract(window.ticker) for window in windows}
    expiry = {window.ticker: window.expiry for window in windows}
    rth_volume: Dict[str, pd.Series] = {}
    sessions = set()
    for ticker, frame in frames.items():
        local = frame.timestamp_utc.dt.tz_convert("America/New_York")
        clock = local.dt.time
        mask = (clock >= datetime.strptime("09:30", "%H:%M").time()) & (clock < datetime.strptime("16:00", "%H:%M").time())
        subset = frame.loc[mask]
        series = subset.groupby("session_end_date").volume.sum()
        rth_volume[ticker] = series
        sessions.update(series.index.astype(str))

    selected: Optional[str] = None
    ledger = []
    previous_session: Optional[str] = None
    for session in sorted(sessions):
        session_date = date.fromisoformat(session)
        candidates = sorted(
            (ticker for ticker in frames if expiry[ticker] >= session_date and session in rth_volume[ticker].index),
            key=lambda ticker: expiry[ticker],
        )[:2]
        if not candidates:
            continue
        rolled = False
        decision = "initial_nearest_expiry"
        if selected not in candidates:
            selected, rolled, decision = candidates[0], selected is not None, "expiry_or_data_transition"
        if previous_session and len(candidates) == 2:
            front, deferred = candidates
            front_volume = float(rth_volume[front].get(previous_session, math.nan))
            deferred_volume = float(rth_volume[deferred].get(previous_session, math.nan))
            if math.isfinite(front_volume) and math.isfinite(deferred_volume) and deferred_volume > front_volume:
                if selected != deferred:
                    rolled = True
                selected, decision = deferred, "prior_completed_rth_volume_crossover"
        ledger.append({
            "session_end_date": session,
            "selected_contract": selected,
            "rolled": rolled,
            "decision": decision,
            "prior_session": previous_session,
            "candidate_contracts": "|".join(candidates),
            "prior_volumes": "|".join(
                f"{ticker}:{rth_volume[ticker].get(previous_session, '')}" for ticker in candidates
            ) if previous_session else "",
        })
        previous_session = session

    ledger_frame = pd.DataFrame(ledger)
    ledger_path = NORMALIZED_ROOT / f"{product}_roll_calendar.csv"
    ledger_frame.to_csv(ledger_path, index=False)
    pieces = []
    for row in ledger:
        frame = frames[row["selected_contract"]]
        piece = frame[frame.session_end_date.astype(str) == row["session_end_date"]].copy()
        piece["selected_contract"] = row["selected_contract"]
        piece["roll_event"] = row["rolled"]
        pieces.append(piece)
    continuous = pd.concat(pieces, ignore_index=True).sort_values("timestamp_utc", kind="stable")
    continuous_path = NORMALIZED_ROOT / f"{product}_continuous_unadjusted_1min.csv.gz"
    continuous.to_csv(continuous_path, index=False, compression="gzip", float_format="%.10g")
    return {
        "product": product,
        "rows": len(continuous),
        "sessions": len(ledger_frame),
        "rolls": int(ledger_frame.rolled.sum()),
        "continuous_path": str(continuous_path.relative_to(ROOT)),
        "continuous_sha256": _canonical_hash(continuous_path),
        "roll_calendar_path": str(ledger_path.relative_to(ROOT)),
        "roll_calendar_sha256": _canonical_hash(ledger_path),
    }


def acquire_dataset(api_key: str, *, start: date = DEFAULT_START, end: date = DEFAULT_END,
                    products: tuple[str, ...] = ("ES", "NQ")) -> Dict[str, Any]:
    """Acquire, normalize, and assemble selected futures without running a strategy."""
    normalized_products = tuple(str(product).upper() for product in products)
    if not normalized_products or len(set(normalized_products)) != len(normalized_products):
        raise ValueError("products must be a non-empty unique sequence")
    if any(product not in {"ES", "NQ", "RTY", "M2K"} for product in normalized_products):
        raise ValueError("unsupported futures product")
    client = MassiveClient(api_key)
    all_windows = {
        product: contract_windows(product, start, end) for product in normalized_products
    }
    schedules, contracts, normalized, continuous = [], [], [], []
    for product in normalized_products:
        schedules.append(download_schedules(client, product, start, end))
        for window in all_windows[product]:
            contracts.append(download_contract(client, window))
            normalized.append(normalize_contract(window))
        continuous.append(build_continuous_series(product, all_windows[product]))
    manifest = {
        "schema_version": "massive_futures_dataset_v1",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "provider": "Massive futures REST API",
        "estimated_incremental_cost_usd": 0,
        "cost_basis": "existing credential; no purchase or metered-cost API invoked",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "resolution": "1min",
        "products": list(normalized_products),
        "prices": "original_unadjusted_exact_contract",
        "schedules": schedules,
        "contracts": contracts,
        "normalized": normalized,
        "continuous": continuous,
        "broker_execution_enabled": False,
    }
    MANIFEST_ROOT.mkdir(parents=True, exist_ok=True)
    product_suffix = "" if normalized_products == ("ES", "NQ") else "_" + "_".join(normalized_products)
    manifest_path = MANIFEST_ROOT / f"dataset_{start}_{end}{product_suffix}.json"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path.relative_to(ROOT))
    manifest["manifest_sha256"] = _canonical_hash(manifest_path)
    return manifest
