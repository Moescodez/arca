"""Synthetic tests for the EDGAR point-in-time pack and the event-timing audit helpers."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / "fiscal_ai" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pack = _load("edgar_fundamentals_pack")


def f(start, end, val, filed, accn="a", form="10-Q"):
    r = {"end": end, "val": val, "filed": filed, "accn": accn, "form": form}
    if start:
        r["start"] = start
    return r


def test_direct_quarter_uses_first_and_latest_filing():
    rows = [f("2025-01-01", "2025-03-31", 100, "2025-05-01", "a1"),
            f("2025-01-01", "2025-03-31", 90, "2026-05-01", "a2")]
    method, first, latest, mf, ml = pack.quarter_value(rows, "revenue", "2025-03-31")
    assert method == "direct_3m" and first == 100 and latest == 90
    assert mf["filed"] == "2025-05-01" and ml["accn"] == "a2"


def test_ytd_difference_for_cash_flow_quarter():
    rows = [f("2025-01-01", "2025-03-31", 40, "2025-05-01"),
            f("2025-01-01", "2025-06-30", 100, "2025-08-01")]
    method, first, latest, mf, _ = pack.quarter_value(rows, "cfo", "2025-06-30")
    assert method == "ytd_difference" and first == 60 and latest == 60
    assert mf["filed"] == "2025-08-01"  # knowable only when the later YTD figure was filed


def test_q4_from_annual_minus_nine_months():
    rows = [f("2025-01-01", "2025-09-30", 300, "2025-11-01"),
            f("2025-01-01", "2025-12-31", 420, "2026-02-01", form="10-K")]
    assert pack.quarter_value(rows, "revenue", "2025-12-31")[1] == 120


def test_eps_is_never_derived_by_subtraction():
    rows = [f("2025-01-01", "2025-09-30", 3.0, "2025-11-01"),
            f("2025-01-01", "2025-12-31", 4.0, "2026-02-01", form="10-K")]
    assert pack.quarter_value(rows, "eps_diluted", "2025-12-31") is None


def test_instant_balance_sheet_value():
    rows = [f(None, "2025-12-31", 500, "2026-02-01", form="10-K")]
    assert pack.quarter_value(rows, "assets", "2025-12-31")[0] == "instant"
