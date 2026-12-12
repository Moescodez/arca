"""Arca Command Portal: read guard, registry verification, ledger parsing, no absolute prices, no denied reads or writes,
no network, and the loopback-only GET server."""
import ast
import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.portal import collect as C  # noqa: E402
from src.portal import server as S  # noqa: E402

CFG = C.load_config()
UI = ROOT / "src/portal/ui"
EXT = ROOT / "tools/vscode-arca-portal"
PRICE_KEYS = {"close", "open", "high", "low", "bars", "spy_closes", "closes", "sma20", "sma50", "sma60", "sma200", "price",
              "last", "prev_close", "entry", "entry_price", "stop", "stop_price", "target", "or5_high", "or5_close", "vwap",
              "level", "levels", "bid", "ask", "mid"}


# ---------------------------------------------------------------- guard
@pytest.mark.parametrize("rel", [".env", ".env.save", ".env.local", "data/historical/x.csv", "data/futures/massive/es/a.parquet",
                                 "data/cyborg/leader_v1/bars/x.json", "logs/x.log", "reports/futures/prospective/status.json",
                                 "data/desk/live_cache/2026-12-11/raw/massive_NVDA.json",
                                 "data/desk/live_cache/2026-12-11/swing_inputs.json", "../outside.txt"])
def test_guard_refuses_denied_paths(rel):
    with pytest.raises(C.Refused):
        C.Reader().path(rel)


def test_guard_allows_ordinary_repo_files():
    rd = C.Reader()
    assert rd.path("docs/research/DEAD_ENDS.md").name == "DEAD_ENDS.md"
    assert rd.path("data/desk/live_cache/2026-12-11/swing_2026-12-11.json").name.startswith("swing_")


def test_config_denies_the_required_stores():
    for pre in (".env", "data/historical", "data/futures/massive", "logs", "reports/futures/prospective"):
        assert pre in CFG["deny_read_prefixes"]
    assert CFG["host"] == "127.0.0.1"


# ---------------------------------------------------------------- registry
def test_local_hash_is_pinned_to_the_registry_hash():
    from src.research import experiment_registry as R
    for v in ({"a": 1, "b": [1, 2]}, {"z": "x", "n": None, "d": {"k": 1.5}}, [1, "two", {"three": 3}]):
        assert C._hash(v) == R._hash(v)


def _chain(n):
    rows, prev = [], "0" * 64
    for i in range(n):
        r = {"event_id": f"{i:032x}", "event_type": "research_decision", "name": f"TEST-{i}", "recorded_at": "2026-12-01T00:00:00",
             "previous_checksum": prev, "payload": {"status": "X"}}
        r["event_checksum"] = C._hash(r)
        prev = r["event_checksum"]
        rows.append(r)
    return rows


def _tmp_reader(tmp_path):
    return C.Reader(root=tmp_path, cfg=CFG)


def _write_registry(tmp_path, rows):
    p = tmp_path / "data/research/experiment_registry.jsonl"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


def test_registry_chain_verified_and_tamper_detected(tmp_path):
    rows = _chain(3)
    _write_registry(tmp_path, rows)
    reg = C.registry(_tmp_reader(tmp_path))
    assert reg["chain"] == "VERIFIED" and reg["rows"] == 3 and reg["last_name"] == "TEST-2"
    rows[1]["payload"]["status"] = "EDITED"
    _write_registry(tmp_path, rows)
    assert C.registry(_tmp_reader(tmp_path))["chain"] == "BROKEN: checksum at row 2"
    rows = _chain(3)
    rows[2]["previous_checksum"] = "f" * 64
    _write_registry(tmp_path, rows)
    assert C.registry(_tmp_reader(tmp_path))["chain"].startswith("BROKEN: link at row 3")


def test_registry_missing_is_reported_not_zeroed(tmp_path):
    assert C.registry(_tmp_reader(tmp_path))["chain"] == "MISSING"


# ---------------------------------------------------------------- DEAD_ENDS and spend
def test_dead_ends_parse_verdicts_sleeves_rows_and_spend(tmp_path):
    rows = _chain(1005)                   # DEAD_ENDS cites four-digit registry rows
    _write_registry(tmp_path, rows)
    md = tmp_path / "docs/research/DEAD_ENDS.md"
    md.parent.mkdir(parents=True)
    md.write_text("# Dead ends\nSeeded 2026-11-20.\n\n## Sleeve A: things\n\n| Family | Status | Figures | Source | Reopen |\n|---|---|---|---|---|\n"
                  "| **ODDLOT-TENDER-v1** | DEAD: starved (row 1002) | 16/93 pass | [x](y) | forward only |\n"
                  "| WIDGET | PARKED by the owner | n/a | `TEST-7` | rows 1001–1003 |\n"
                  "| GIZMO | DEAD (killed before registration). Long text after | — | q | never |\n"
                  "| OLD-STUDY | DEAD | −0.1R | z | never |\n\n"
                  "## Sleeve B: screen\n\nKilled in a read-only screen at $0.\n\n| Family | Status | Figures | Source | Reopen |\n|---|---|---|---|---|\n"
                  "| FUT-IDEA (Sleeve A stocks) | DEAD | x | y | z |\n\n"
                  "## Blocked (untested, not failed)\n\n| Family | Why | Unblock |\n|---|---|---|\n| OPTS | No chains | buy data |\n")
    led = tmp_path / "data/research/x/spend_ledger.json"
    led.parent.mkdir(parents=True)
    led.write_text(json.dumps([{"quoted_usd": 1.25, "at": "2026-12-10"}, {"quoted_usd": 0.5, "at": "2026-12-11"}]))
    cfg = {**CFG, "spend_sources": [{"study": "ODD", "kind": "ledger", "path": "data/research/x/spend_ledger.json", "cap_usd": 5,
                                      "registry_rows": [1002], "match": ["ODDLOT-TENDER"]}]}
    rd = C.Reader(root=tmp_path, cfg=cfg)
    sp = C.spend(rd, rows)
    assert sp["total_usd"] == 1.75 and sp["sources"][0]["status"] == "UNDER_CAP" and sp["sources"][0]["entries"] == 2
    de = C.dead_ends(rd, rows, sp)
    fam = {r["family"]: r for r in de["rows"]}
    assert de["seeded"] == "2026-11-20"
    odd = fam["ODDLOT-TENDER-v1"]
    assert odd["kind"] == "starved" and [g["row"] for g in odd["registry"]] == [1002]
    assert odd["spend_usd"] == 1.75 and odd["spend_kind"] == "receipt" and odd["sleeve"] == "A"
    w = fam["WIDGET"]
    assert w["kind"] == "parked" and [g["row"] for g in w["registry"]] == [8, 1001, 1002, 1003]       # `TEST-7` is row 8
    assert w["spend_usd"] is None and w["spend_label"] == "no receipt"
    g = fam["GIZMO"]
    assert g["kind"] == "killed" and g["verdict"] == "DEAD (killed before registration)"            # whole phrase, not cut
    assert g["spend_usd"] == 0.0 and g["spend_label"] == "$0 (paper)" and g["registry_note"] == "not registered: killed on paper"
    assert fam["OLD-STUDY"]["spend_label"] == "no receipt" and fam["OLD-STUDY"]["registry_note"] == "no registry row cited"
    f = fam["FUT-IDEA (Sleeve A stocks)"]
    assert f["spend_label"] == "$0 (paper)" and f["sleeve"] == "A" and f["section"] == "Sleeve B: screen"   # the row's own sleeve wins
    assert fam["OPTS"]["kind"] == "blocked"
    assert de["counts"]["killed"] == 3 and de["counts"]["starved"] == 1 and de["counts"]["blocked"] == 1


def test_quote_is_counted_only_with_registry_delivery_receipts(tmp_path):
    rows = _chain(3)
    q = tmp_path / "reports/q/cost.json"
    q.parent.mkdir(parents=True)
    q.write_text(json.dumps({"total_usd": 10.5, "limit_usd": 12, "queried_at": "2026-11-05T00:00:00"}))
    src = {"study": "PKG", "kind": "quote", "path": "reports/q/cost.json", "field": ["total_usd"], "cap_field": ["limit_usd"],
           "acquisition_prefixes": ["DATA-PKG"], "match": ["PKG"]}
    rd = C.Reader(root=tmp_path, cfg={**CFG, "spend_sources": [src]})
    sp = C.spend(rd, rows)
    assert sp["sources"][0]["status"] == "QUOTE_ONLY" and sp["total_usd"] == 0
    rows += [{"event_type": "dataset_acquisition_registration", "name": "DATA-PKG"},
             {"event_type": "dataset_acquisition_receipt", "name": "DATA-PKG-2019"}]
    sp = C.spend(rd, rows)
    assert sp["sources"][0]["status"] == "DELIVERED" and sp["total_usd"] == 10.5
    assert sp["sources"][0]["entries"] == 1 and sp["sources"][0]["registry_rows"] == [4, 5]


def test_real_spend_total_is_the_sum_of_counted_sources():
    rd = C.Reader()
    rows = C.registry(rd)["_rows"]
    sp = C.spend(rd, rows)
    counted = [x for x in sp["sources"] if x["counted"]]
    assert abs(sp["total_usd"] - sum(x["spent_usd"] for x in counted)) < 1e-6
    assert all(x["status"] != "QUOTE_ONLY" for x in counted)


def test_sip_orb5_is_filed_under_sleeve_a():
    rd = C.Reader()
    rows = C.registry(rd)["_rows"]
    de = C.dead_ends(rd, rows, C.spend(rd, rows))
    sip = next(r for r in de["rows"] if r["family"].startswith("SIP-ORB5-LONG-v1"))
    assert sip["sleeve"] == "A" and "Sleeve A" in sip["section"] and "Tradeify" not in sip["section"]
    assert sip["spend_kind"] == "receipt" and sip["registry"]


def test_swing_pills_name_the_failed_gate():
    sw = {"pullback_atr_band": [1.0, 3.0], "contraction_atr_ratio_max": 0.85}
    checks = {"sma50_over_sma200": True, "sma60_over_sma200": True, "close_above_sma200": True, "close_above_sma50": True,
              "rs_vs_spy_positive": True, "pullback_in_atr_band": True, "range_contracting": False}
    m = {"pullback_atr": 1.6, "atr5_to_atr14": 0.869, "rs_vs_spy_pct": 40.8, "sma50_vs_sma200_pct": 12.0, "close_vs_sma50_pct": 2.0}
    ps = C.swing_pills(checks, {"status": "OK"}, m, sw)
    assert [p["label"] for p in ps] == ["SMA50>200", "SMA60>200", "Close>50", "RS>SPY", "Pullback", "Contract", "Earnings"]
    assert [p["label"] for p in ps if p["ok"] is False] == ["Contract"]
    assert "0.869" in ps[5]["tip"] and "0.85" in ps[5]["tip"]
    blocked = C.swing_pills(checks, {"status": "BLOCK", "reason": "earnings inside the hold"}, m, sw)[-1]
    assert blocked["ok"] is False and blocked["tip"] == "earnings inside the hold"


def test_decision_status_falls_back_to_recorded_fields():
    assert C._decision_status({"payload": {"conclusion": "SUPPORTED_EXPLORATORY on native data"}}) == "SUPPORTED_EXPLORATORY"
    assert C._decision_status({"payload": {"verdict": "KILL"}}) == "KILL"
    assert C._decision_status({"name": "INDEX-2026H2-VIX-EXPOSURE-1", "payload": {}}) == "EXPOSURE_RECORDED"
    assert C._decision_status({"event_type": "experiment_registration"}) == "REGISTERED"


def test_tlt_evidence_is_copied_from_the_registry_outcome_rows():
    rd = C.Reader()
    s = C.sleeves(rd, C.registry(rd)["_rows"], C.now_et().date())
    ev = {e["strategy_id"]: e for e in s["tlt"]["evidence"]}
    d, o = ev["TLT-MONTHEND-FLOW-v1"], ev["TLT-MONTHEND-FLOW-v1-OOS"]
    if not d["present"]:
        pytest.skip("TLT outcome rows not in this registry")
    assert d["verdict"] == "SUPPORTED_EXPLORATORY" and d["trades"] == 144 and d["net_bps"] == 41.89 and d["positive_years"] == "12/12"
    assert o["verdict"] == "OOS_CONSISTENT_UNDERPOWERED" and o["trades"] == 54 and o["net_bps"] == 22.43


def test_missing_spend_source_is_missing_not_zero(tmp_path):
    cfg = {**CFG, "spend_sources": [{"study": "Q", "kind": "ledger", "path": "data/research/none.json", "cap_usd": 1,
                                      "registry_rows": [], "match": ["Q"]}]}
    s = C.spend(C.Reader(root=tmp_path, cfg=cfg))["sources"][0]
    assert s["status"] == "MISSING" and s["spent_usd"] is None


# ---------------------------------------------------------------- real repo: every endpoint, audited
def _keys(obj, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.add(k)
            _keys(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _keys(v, out)
    return out


_AUDIT = {"on": False, "opens": [], "connects": []}


def _hook(event, args):
    if not _AUDIT["on"]:
        return
    if event == "open":
        _AUDIT["opens"].append((args[0], args[1], args[2]))
    elif event == "socket.connect":
        _AUDIT["connects"].append(args[1])


sys.addaudithook(_hook)


def test_every_endpoint_reads_no_denied_path_writes_nothing_and_calls_no_network():
    rd = C.Reader()
    _AUDIT.update(on=True, opens=[], connects=[])
    try:
        bodies = {ep: json.loads(json.dumps(fn(rd), default=str)) for ep, fn in C.ENDPOINTS.items()}
    finally:
        _AUDIT["on"] = False
    assert not _AUDIT["connects"], "the portal made a network connection"
    root = ROOT.resolve()
    denied = [p.rstrip("/") for p in CFG["deny_read_prefixes"]] + ["data/historical"]
    writes = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC
    for path, mode, flags in _AUDIT["opens"]:
        if not isinstance(path, (str, bytes, os.PathLike)):
            continue
        p = Path(os.fsdecode(path)).resolve()
        if "__pycache__" in p.parts:
            continue
        wrote = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (mode is None and isinstance(flags, int) and flags & writes)
        assert not wrote, f"the portal opened a file for writing: {p}"
        try:
            rel = p.relative_to(root).as_posix()
        except ValueError:
            continue
        for pre in denied:
            assert not (rel == pre or rel.startswith(pre + "/") or (pre == ".env" and rel.startswith(".env"))), f"denied read: {rel}"
        assert not re.match(r"data/desk/live_cache/[^/]+/(raw/|.*_inputs\.json$)", rel), f"denied read: {rel}"
    assert bodies["/api/health"]["get_endpoints_read_only"] is True and bodies["/api/health"]["read_only"] is False
    assert bodies["/api/overview"]["registry"]["chain"] in ("VERIFIED", "MISSING")
    for ep in ("/api/desk", "/api/sleeves", "/api/overview"):
        leaked = _keys(bodies[ep], set()) & PRICE_KEYS
        assert not leaked, f"{ep} returns absolute price fields: {sorted(leaked)}"


def test_desk_rows_carry_relative_metrics_only():
    d = C.desk(C.Reader())
    for mode in ("swing", "day"):
        if d[mode] is None:
            continue
        for r in d[mode]["rows"]:
            assert not (_keys(r, set()) & PRICE_KEYS), r["ticker"]


# ---------------------------------------------------------------- static analysis
def test_portal_imports_no_network_or_fetch_module():
    banned = {"requests", "urllib", "urllib3", "httpx", "aiohttp", "socket", "src.desk.live_fetch", "databento"}
    for f in ("src/portal/collect.py", "src/portal/server.py", "scripts/arca_portal.py"):
        tree = ast.parse((ROOT / f).read_text())
        for node in ast.walk(tree):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            for n in names:
                assert not any(n == b or n.startswith(b + ".") for b in banned), f"{f} imports {n}"
    assert "protected" not in (ROOT / "src/portal/server.py").read_text()


def test_ui_meets_its_content_security_policy():
    html = (UI / "index.html").read_text()
    assert not re.search(r"<script(?![^>]*\bsrc=)[^>]*>", html), "inline script"
    assert " style=" not in html and "onclick" not in html.lower()
    js = (UI / "app.js").read_text()
    assert "style=" not in js and "eval(" not in js and "new Function" not in js
    for f in ("index.html", "app.js", "app.css"):
        assert not re.search(r"https?://", (UI / f).read_text()), f"{f} references an external URL"
    assert all((UI / name).is_file() for name, _ in S.STATIC.values())


def test_vscode_extension_is_complete_and_dependency_free():
    pkg = json.loads((EXT / "package.json").read_text())
    assert "dependencies" not in pkg and "devDependencies" not in pkg
    assert (EXT / pkg["main"]).exists()
    icon = pkg["contributes"]["viewsContainers"]["activitybar"][0]["icon"]
    assert (EXT / icon).exists()
    assert pkg["contributes"]["configuration"]["properties"]["arcaPortal.port"]["default"] == CFG["port"]
    js = (EXT / "extension.js").read_text()
    for mod in re.findall(r"require\(\"([^\"]+)\"\)", js):
        assert mod in {"vscode", "http", "child_process", "fs", "os", "path"}, mod
    assert "127.0.0.1" in js and "/api/health" in js
    json.loads((EXT / "tasks.json").read_text())
    node = shutil.which("node")
    if node:
        subprocess.run([node, "--check", str(EXT / "extension.js")], check=True)
        subprocess.run([node, "--check", str(UI / "app.js")], check=True)


# ---------------------------------------------------------------- server
def _free_port():
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", 0))
    except OSError as exc:
        pytest.skip(f"local port binding unavailable here: {exc}")
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def portal():
    port = _free_port()
    srv, t = S.serve_in_thread(port)
    yield port
    srv.shutdown()
    srv.server_close()
    t.join(timeout=5)


def _req(port, path, method="GET", host=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    h = {"Host": host or f"127.0.0.1:{port}", **(headers or {})}
    c.request(method, path, headers=h)
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, r.getheader("Content-Type") or "", r.getheader("Content-Security-Policy") or "", body


def test_server_serves_static_and_every_endpoint(portal):
    for path in S.STATIC:
        code, ctype, csp, body = _req(portal, path)
        assert code == 200 and body and "default-src 'self'" in csp, path
    for ep in C.ENDPOINTS:
        code, ctype, _, body = _req(portal, ep)
        assert code == 200 and ctype.startswith("application/json"), ep
        assert isinstance(json.loads(body), dict)


def test_server_refuses_everything_else(portal):
    assert _req(portal, "/nope")[0] == 404
    assert _req(portal, "/../../.env")[0] == 404
    assert _req(portal, "/static/../../../.env")[0] == 404
    assert _req(portal, "/api/health", method="POST")[0] == 405
    assert _req(portal, "/api/health", method="DELETE")[0] == 405
    assert _req(portal, "/api/health", host="evil.example:80")[0] == 403
    assert _req(portal, "/api/health", headers={"X-Forwarded-For": "1.2.3.4"})[0] == 403
    assert _req(portal, "/api/health", host=f"localhost:{portal}")[0] == 200


def test_server_binds_loopback_only():
    with pytest.raises(ValueError):
        S.serve(0, host="0.0.0.0")


# ---------------------------------------------------------------- server, in process (no socket bind needed)
class _FakeConn:
    """Stands in for an accepted socket: the request comes from a buffer and the response is collected."""

    def __init__(self, raw: bytes):
        self.raw, self.out = raw, bytearray()

    def makefile(self, mode, *a, **k):
        import io
        return io.BytesIO(self.raw)

    def sendall(self, data):
        self.out += data

    def settimeout(self, *_):
        pass

    def setsockopt(self, *_):
        pass


def _inproc(path, method="GET", host="127.0.0.1:8740", headers=None, peer="127.0.0.1"):
    h = {"Host": host, **(headers or {})}
    raw = (f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in h.items() if v is not None) + "\r\n").encode()
    conn = _FakeConn(raw)
    S.make_handler(C.Reader(), 8740)(conn, (peer, 50000), object())
    head, _, body = bytes(conn.out).partition(b"\r\n\r\n")
    status = int(head.split(b" ", 2)[1])
    hdrs = dict(line.split(": ", 1) for line in head.decode().split("\r\n")[1:])
    return status, hdrs, body


def test_inprocess_server_serves_ui_and_every_endpoint_with_real_json():
    for path, (name, ctype) in S.STATIC.items():
        code, h, body = _inproc(path)
        assert code == 200 and h["Content-Type"] == ctype and body == (UI / name).read_bytes(), path
        assert "frame-ancestors 'self' vscode-webview:" in h["Content-Security-Policy"] and h["Cache-Control"] == "no-store"
    for ep in C.ENDPOINTS:
        code, h, body = _inproc(ep)
        assert code == 200 and h["Content-Type"].startswith("application/json"), ep
        assert isinstance(json.loads(body), dict) and len(body) > 40, ep
    assert json.loads(_inproc("/api/health")[2])["service"] == "arca-portal"


def test_inprocess_server_refusals():
    assert _inproc("/nope")[0] == 404
    assert _inproc("/static/../../../.env")[0] == 404
    assert _inproc("/api/health", method="POST")[0] == 405
    assert _inproc("/api/health", method="PUT")[0] == 405
    assert _inproc("/api/health", host="evil.example")[0] == 403
    assert _inproc("/api/health", host="127.0.0.1:9999")[0] == 403
    assert _inproc("/api/health", headers={"Forwarded": "for=1.2.3.4"})[0] == 403
    assert _inproc("/api/health", peer="10.0.0.5")[0] == 403
    assert _inproc("/api/health", host="localhost:8740")[0] == 200
