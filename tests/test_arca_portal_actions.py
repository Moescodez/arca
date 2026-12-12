"""Arca Command Portal v2.1 actions: CSRF refusals, the PAPER journal append through the desk validator, the sizing math,
the one-at-a-time fetch runner, and the write / read scope (journal only; never data/historical or protected.py)."""
import ast
import io
import json
import math
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.desk import five_agent as A  # noqa: E402
from src.desk.risk import max_loss  # noqa: E402
from src.portal import actions as P  # noqa: E402
from src.portal import collect as C  # noqa: E402
from src.portal import server as S  # noqa: E402

PORT = 8740
ORIGIN = f"http://127.0.0.1:{PORT}"
DESK = A.load(A.CONFIG)
FEES = A.load(A.RISK_CONFIG)["fees"]
GOOD_LOG = {"mode": "swing", "ticker": "nvda", "decision": "TAKEN", "rules": "followed", "grade": "A", "book": "PAPER",
            "bear_case": ["earnings in 3 weeks", "extended from the 50-DMA", "semis risk-off"], "setup": "swing desk test"}


class _FakeConn:
    def __init__(self, raw: bytes):
        self.raw, self.out = raw, bytearray()

    def makefile(self, mode, *a, **k):
        return io.BytesIO(self.raw)

    def sendall(self, data):
        self.out += data

    def settimeout(self, *_):
        pass

    def setsockopt(self, *_):
        pass


def _call(actions, path, method="GET", body=None, headers=None, host=f"127.0.0.1:{PORT}", peer="127.0.0.1", raw_body=None):
    data = raw_body if raw_body is not None else (json.dumps(body).encode() if body is not None else b"")
    h = {"Host": host}
    if method == "POST":
        h.update({"Origin": ORIGIN, "Content-Type": "application/json", "X-Arca-Token": actions.token,
                  "Sec-Fetch-Site": "same-origin", "Content-Length": str(len(data))})
    h.update(headers or {})
    raw = (f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items() if v is not None) + "\r\n").encode() + data
    conn = _FakeConn(raw)
    S.make_handler(C.Reader(), PORT, actions=actions)(conn, (peer, 50000), object())
    head, _, out = bytes(conn.out).partition(b"\r\n\r\n")
    return int(head.split(b" ", 2)[1]), json.loads(out) if out else None


class _SlowRunner(P.FetchRunner):
    def __init__(self, seconds=0.6, code=0, stderr=""):
        script = (f"import sys,time; time.sleep({seconds}); "
                  "print('candidates for the subagents: data/desk/live_cache/2026-12-11/candidates_swing.json (2 passing) "
                  "key=ABCDEFGHIJKLMNOPQRSTUVWXYZ012345'); "
                  f"sys.stderr.write({stderr!r}); sys.exit({code})")
        super().__init__(30, command=lambda mode: [sys.executable, "-c", script])


@pytest.fixture
def act(tmp_path):
    return P.Actions(journal=tmp_path / "arca_desk_v1.jsonl", runner=_SlowRunner())


# ---------------------------------------------------------------- CSRF and request refusals
def test_post_refuses_cross_origin_wrong_token_and_non_json(act):
    assert _call(act, "/api/desk/size", "POST", {"mode": "day", "entry": 50, "atr14": 2})[0] == 200
    refusals = [{"Origin": None}, {"Origin": "http://evil.example"}, {"Origin": "http://127.0.0.1:9999"}, {"Origin": "null"},
                {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}, {"X-Arca-Token": None},
                {"X-Arca-Token": "wrong"}, {"Content-Type": "text/plain"}, {"Content-Type": "application/x-www-form-urlencoded"}]
    for h in refusals:
        code, body = _call(act, "/api/desk/log", "POST", GOOD_LOG, headers=h)
        assert code == 403 and body["error"] == "refused", h
    assert _call(act, "/api/desk/log", "POST", GOOD_LOG, host="evil.example")[0] == 403          # DNS rebinding
    assert _call(act, "/api/desk/log", "POST", GOOD_LOG, peer="10.0.0.5")[0] == 403              # non-loopback peer
    assert _call(act, "/api/desk/log", "POST", GOOD_LOG, headers={"X-Forwarded-For": "1.2.3.4"})[0] == 403
    assert not act.journal.exists(), "a refused request wrote the journal"
    assert _call(act, "/api/health", "POST", {})[0] == 405
    assert _call(act, "/api/desk/log", "PUT")[0] == 405
    assert _call(act, "/api/desk/log", "POST", raw_body=b"x" * 20000)[0] == 413
    assert _call(act, "/api/desk/log", "POST", raw_body=b"not json")[0] == 400
    assert _call(act, "/api/desk/log", "POST", raw_body=b"[1,2]")[0] == 400


def test_session_token_is_random_per_start_and_compared_safely(tmp_path):
    a, b = (P.Actions(journal=tmp_path / "j.jsonl") for _ in range(2))
    assert a.token != b.token and len(a.token) >= 40
    assert a.valid_token(a.token) and not a.valid_token(b.token) and not a.valid_token("") and not a.valid_token(None)
    code, s = _call(a, "/api/session")
    assert code == 200 and s["token"] == a.token and s["book"] == "PAPER" and s["broker_execution_enabled"] is False


# ---------------------------------------------------------------- journal
def test_log_appends_one_verified_paper_entry_through_the_desk_validator(act):
    code, out = _call(act, "/api/desk/log", "POST", GOOD_LOG)
    assert code == 200 and out["logged"] == 1 and out["ticker"] == "NVDA" and out["chain"] == "VERIFIED"
    rows = A.journal_read(act.journal)                         # re-verifies the hash chain
    assert len(rows) == 1 and rows[0]["book"] == "PAPER" and rows[0]["schema"] == A.SCHEMA
    assert rows[0]["bear_case"] == GOOD_LOG["bear_case"] and rows[0]["process"]["rules_followed"] is True
    closed = {**GOOD_LOG, "decision": "CLOSED", "pnl_usd": -120.5, "r_multiple": -0.3}
    code, out = _call(act, "/api/desk/log", "POST", closed)
    assert code == 200 and out["logged"] == 2 and out["summary"]["closed"] == 1 and out["summary"]["pnl_usd_total"] == -120.5
    assert A.journal_read(act.journal)[1]["prev_sha256"] == rows[0]["sha256"]


@pytest.mark.parametrize("patch,status,needle", [
    ({"book": "LIVE"}, 403, "PAPER"),
    ({"bear_case": ["a", "b"]}, 400, "three"),
    ({"bear_case": ["a", "b", " "]}, 400, "three"),
    ({"rules": "broken"}, 400, "name the broken rule"),
    ({"rules": "broken", "broken_rules": ["chased the open"]}, 200, ""),
    ({"pnl_usd": 10}, 400, "CLOSED"),
    ({"decision": "MAYBE"}, 400, "decision"),
    ({"grade": "A+"}, 400, "grade"),
    ({"ticker": "../../etc"}, 400, "ticker"),
    ({"mode": "futures"}, 400, "mode"),
    ({"decision": "CLOSED", "pnl_usd": "abc"}, 400, "number"),
])
def test_log_validation(act, patch, status, needle):
    code, out = _call(act, "/api/desk/log", "POST", {**GOOD_LOG, **patch})
    assert code == status, out
    if status != 200:
        assert needle in out["reason"] and not act.journal.exists()


def test_portal_journal_scope_is_the_desk_journal_and_broker_stays_off():
    a = P.Actions()
    assert a.journal == (ROOT / "data/journal/arca_desk_v1.jsonl").resolve() == (ROOT / DESK["journal"]).resolve()
    assert DESK["broker_execution_enabled"] is False and A.load(ROOT / "configs/arca_desk_fetch_v1_1.json")["broker_execution_enabled"] is False
    assert C.load_config()["actions"]["journal_book"] == "PAPER"


@pytest.mark.parametrize("rel", ["data/historical/j.jsonl", "src/data_acquisition/protected.py", "data/futures/massive/j.jsonl",
                                 "logs/j.jsonl", "reports/futures/prospective/j.jsonl", ".env.jsonl", "data/journal/j.json"])
def test_write_target_refuses_forbidden_paths(rel):
    with pytest.raises(P.ActionError):
        P.write_target(ROOT / rel)


# ---------------------------------------------------------------- sizing math
@pytest.mark.parametrize("entry,atr,acct", [(50.0, 2.0, 25000), (12.34, 0.57, 25000), (230.0, 6.1, 60000), (800.0, 0.4, 25000)])
def test_day_size_is_the_sosnoff_rule(act, entry, atr, acct):
    out = act.size({"mode": "day", "entry": entry, "atr14": atr, "account": acct})["day"]
    d = DESK["day"]
    risk = min(d["fixed_dollar_risk_usd"], d["risk_pct_max"] * acct)
    stop = d["stop_atr_mult"] * atr
    shares = math.floor(risk / stop + 1e-9)
    cushion = 1 - (shares * entry / d["intraday_leverage"]) / acct
    if cushion < d["iml_min_cushion_pct"] / 100:               # the IML cap is the only reduction
        shares = math.floor((1 - d["iml_min_cushion_pct"] / 100) * acct * d["intraday_leverage"] / entry)
        assert out["size_capped_by_iml"]
    assert out["shares"] == shares and out["risk_usd"] == round(risk, 2)
    assert out["stop_bps"] == round(stop / entry * 1e4, 1) and out["notional_usd"] == round(shares * entry, 2)
    assert out["iml_cushion_pct"] >= d["iml_min_cushion_pct"] - 1e-9 and out["iml_ok"] == (shares > 0)


def test_day_custom_stop_replaces_the_atr_stop(act):
    out = act.size({"mode": "day", "entry": 40, "stop": 39.2, "account": 25000})["day"]
    assert out["stop_distance"] == pytest.approx(0.8) and out["shares"] == math.floor(250 / 0.8) and "custom" in out["stop_basis"]
    with pytest.raises(P.ActionError):
        act.size({"mode": "day", "entry": 40, "stop": 41, "account": 25000})
    with pytest.raises(P.ActionError):
        act.size({"mode": "day", "entry": 40})                  # neither ATR14 nor a stop


def test_swing_share_fallback_and_call_affordability(act):
    out = act.size({"mode": "swing", "entry": 100, "atr14": 3, "sma50": 95, "account": 25000, "call_ask": 4.2})
    z, o = out["shares"], out["option"]
    budget = DESK["swing"]["sleeve_risk_pct_max"] * 25000
    assert budget == 500 and o["budget_usd"] == 500
    stop = max(100 - 95, 1.0 * 3)
    assert z["stop_distance"] == stop and z["shares"] == min(math.floor(budget / stop), math.floor(0.20 * 25000 / 100))
    assert z["capped_by_notional"] is True and z["notional_usd"] <= 0.20 * 25000
    tight = act.size({"mode": "swing", "entry": 100, "atr14": 3, "sma50": 99.5, "account": 25000})["shares"]
    assert tight["stop_distance"] == 3 and "ATR14" in tight["stop_basis"]                     # never closer than 1 x ATR14
    m = o["max_ask_per_share"]
    assert max_loss("long_call", 1, premium=m, fees=FEES)["max_loss_usd"] <= budget
    assert max_loss("long_call", 1, premium=round(m + 0.01, 2), fees=FEES)["max_loss_usd"] > budget
    assert o["contracts"] == 1 and o["status"] == "SIZED" and o["r_per_contract_usd"] == max_loss("long_call", 1, premium=4.2, fees=FEES)["max_loss_usd"]
    assert o["rules"]["dte"] == [30, 60] and o["rules"]["delta_target"] == 0.7
    over = act.size({"mode": "swing", "entry": 100, "atr14": 3, "sma50": 95, "account": 25000, "call_ask": 7.5})["option"]
    assert over["contracts"] == 0 and over["status"] == "REJECTED_OVER_BUDGET"
    below = act.size({"mode": "swing", "entry": 90, "atr14": 3, "sma50": 95, "account": 25000})["shares"]
    assert below["status"] == "REJECTED_BELOW_50DMA" and below["shares"] == 0


# ---------------------------------------------------------------- fetch runner
def test_fetch_command_is_the_desk_script_with_fetch_only():
    r = P.FetchRunner(10)
    for mode in ("swing", "day"):
        assert r.command(mode) == [sys.executable, str(ROOT / "scripts/arca_desk.py"), "--mode", mode, "--fetch"]
    with pytest.raises(P.ActionError) as e:
        r.start("swing; rm -rf /")
    assert e.value.status == 400 and r.status()["state"] == "idle"


def test_fetch_runs_one_at_a_time_and_reports_a_masked_summary():
    r = _SlowRunner(0.6)
    st = r.start("swing")
    assert st["state"] == "running" and st["mode"] == "swing"
    with pytest.raises(P.ActionError) as e:
        r.start("day")
    assert e.value.status == 409
    r.wait(20)
    st = r.status()
    assert st["state"] == "done" and st["exit_code"] == 0 and st["last_done"]["swing"] and st["last_done"]["day"] is None
    assert "(2 passing)" in st["summary"] and "ABCDEFGHIJKLMNOPQRSTUVWXYZ012345" not in st["summary"]
    assert r.start("day")["state"] == "running"                # free again once finished
    r.wait(20)


def test_fetch_error_reports_the_exception_name_only():
    r = _SlowRunner(0.05, code=1, stderr="Traceback ...\n  File \"/Users/x/secret/path.py\"\nsrc.desk.live_fetch.SourceError: massive 403 NOT_AUTHORIZED\n")
    r.start("day")
    r.wait(20)
    st = r.status()
    assert st["state"] == "error" and st["exit_code"] == 1 and st["error"] == "SourceError"
    assert "/Users" not in json.dumps(st)


def test_fetch_over_http_is_locked_while_running(act):
    code, st = _call(act, "/api/desk/fetch", "POST", {"mode": "swing"})
    assert code == 202 and st["state"] == "running"
    code, out = _call(act, "/api/desk/fetch", "POST", {"mode": "day"})
    assert code == 409 and "already running" in out["reason"]
    assert _call(act, "/api/desk/fetch-status")[1]["state"] == "running"
    assert _call(act, "/api/desk/fetch", "POST", {"mode": "swing"}, headers={"Origin": "http://evil.example"})[0] == 403
    act.runner.wait(20)
    assert _call(act, "/api/desk/fetch-status")[1]["state"] == "done"


# ---------------------------------------------------------------- scope audit
_AUD = {"on": False, "opens": [], "connects": [], "spawns": []}


def _hook(event, args):
    if not _AUD["on"]:
        return
    if event == "open":
        _AUD["opens"].append((args[0], args[1], args[2]))
    elif event == "socket.connect":
        _AUD["connects"].append(args[1])
    elif event in ("subprocess.Popen", "os.posix_spawn", "os.exec", "os.system"):
        _AUD["spawns"].append(event)


sys.addaudithook(_hook)


def test_actions_write_only_the_journal_never_read_historical_never_touch_protected(act):
    _AUD.update(on=True, opens=[], connects=[], spawns=[])
    try:
        assert _call(act, "/api/session")[0] == 200
        assert _call(act, "/api/desk/log", "POST", GOOD_LOG)[0] == 200
        assert _call(act, "/api/desk/log", "POST", {**GOOD_LOG, "decision": "SKIPPED"})[0] == 200
        assert _call(act, "/api/desk/size", "POST", {"mode": "day", "entry": 50, "atr14": 2})[0] == 200
        assert _call(act, "/api/desk/size", "POST", {"mode": "swing", "entry": 100, "atr14": 3, "sma50": 95, "call_ask": 4})[0] == 200
        assert _call(act, "/api/desk/fetch-status")[0] == 200
        assert _call(act, "/api/desk", "GET")[0] == 200
    finally:
        _AUD["on"] = False
    assert not _AUD["connects"], "an action made a network connection"
    assert not _AUD["spawns"], "log / size / status started a process"
    writes = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
    root, journal = ROOT.resolve(), act.journal.resolve()
    protected = (ROOT / "src/data_acquisition/protected.py").resolve()
    written = set()
    for path, mode, flags in _AUD["opens"]:
        if not isinstance(path, (str, bytes, os.PathLike)):
            continue
        p = Path(os.fsdecode(path)).resolve()
        if "__pycache__" in p.parts:
            continue
        wrote = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (mode is None and isinstance(flags, int) and flags & writes)
        if wrote:
            written.add(p)
        assert not (wrote and p == protected), "protected.py opened for writing"
        if p.is_relative_to(root):
            rel = p.relative_to(root).as_posix()
            assert not rel.startswith("data/historical"), f"read data/historical: {rel}"
            assert not rel.startswith(".env"), rel
    assert written == {journal}, f"unexpected writes: {sorted(map(str, written - {journal}))}"
    assert len(A.journal_read(act.journal)) == 2


def test_actions_module_imports_no_network_library():
    banned = {"requests", "urllib", "urllib3", "httpx", "aiohttp", "socket", "src.desk.live_fetch", "databento", "http.client"}
    tree = ast.parse((ROOT / "src/portal/actions.py").read_text())
    for node in ast.walk(tree):
        names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
        for n in names:
            assert not any(n == b or n.startswith(b + ".") for b in banned), n
    src = (ROOT / "src/portal/actions.py").read_text()
    assert "shell=True" not in src and "os.system" not in src


def test_status_poll_is_cheap():
    r = P.FetchRunner(10)
    t = time.time()
    for _ in range(200):
        r.status()
    assert time.time() - t < 0.5
