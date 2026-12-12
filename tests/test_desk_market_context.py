import ast
import socket
from datetime import datetime, timezone
from pathlib import Path

from src.desk import market_context as M

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 24, 16, 0, tzinfo=timezone.utc)


def test_context_without_c1_or_history_is_pure():
    out = M.context(now=NOW, include_c1=False, include_history=False,
                    observations={"qqq_last": {"value": 510.0, "observed_at": "2026-11-24T15:20:00Z", "source": "MANUAL_OBSERVATION"}})
    assert out["session"] == {"regular_hours": True, "options_hours": True, "desk_window": True, "holidays_modelled": False}
    assert out["observations"]["qqq_last"]["status"] == "STALE" and out["stale_or_invalid"] == ["qqq_last"]
    assert any("no licensed real-time feed" in s for s in out["not_available"]) and "Not a signal" in out["label"]


def test_c1_view_is_read_only_summary_or_unavailable(monkeypatch):
    out = M.context(now=NOW, include_history=False)["c1_forward"]
    assert "live intraday signal" in out["note"]
    assert set(out) <= set(M.C1_FIELDS) | {"health", "note", "error"}
    import src.arca_intelligence.paper as paper
    monkeypatch.setattr(paper, "forward_state", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    assert M.context(now=NOW, include_history=False)["c1_forward"]["status"] == "UNAVAILABLE"


def test_admitted_history_listed_with_classification():
    hist = M.context(now=NOW, include_c1=False)["admitted_history"]
    assert hist["markets"] and "nothing seen here is independent evidence" in hist["classification"]


def test_no_network(monkeypatch):
    monkeypatch.setattr(socket, "socket", lambda *a, **k: (_ for _ in ()).throw(AssertionError("network")))
    M.context(now=NOW)


def test_desk_modules_reach_c1_only_through_the_approved_view():
    for name in ("market_context.py", "setup_checklist.py"):
        tree = ast.parse((ROOT / "src/desk" / name).read_text())
        mods = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module] + \
               [a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names]
        assert not any(b in m for m in mods for b in ("paper_execution", "c1_", "tradingview_workflow", "experiment_registry"))
