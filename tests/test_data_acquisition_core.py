"""Shared acquisition layer (src/data_acquisition): gates, resume, receipts and failure handling. Synthetic only:
a fake adapter and a fake HTTP function, so nothing reaches the network."""
import json
from collections import namedtuple
from dataclasses import replace
from datetime import date

import pytest

from src.data_acquisition import core, protected

Usage = namedtuple("Usage", "total used free")
GB = 1024 ** 3


class Fake:
    NAME, VERSION, min_interval_s = "fake", "1", 0.0
    TERMS = core.Terms("fake", "PERMITTED", "2026-11-10", ("https://example.invalid/terms",), "synthetic")

    def __init__(self, days=3):
        self.days = days

    def plan(self, instrument, start, end):
        return [core.Chunk(f"{instrument}_{d}", f"https://example.invalid/{d}", instrument, date(2020, 1, d), date(2020, 1, d),
                           est_bytes=10, suffix=".csv") for d in range(1, self.days + 1)]

    def check(self, raw, chunk):
        text = raw.decode()
        if not text.endswith("END\n"):
            raise ValueError("truncated")
        if f"instrument={chunk.instrument}" not in text:
            raise ValueError("wrong instrument")
        return {"rows": text.count("\n") - 1}


def body(chunk_key, instrument="XAUUSD"):
    return f"instrument={instrument}\nrow {chunk_key}\nEND\n".encode()


def server(responses=None, log=None):
    def get(url, params):
        if log is not None:
            log.append(url)
        if responses and url in responses and responses[url]:
            return responses[url].pop(0)
        return core.Response(200, body(url.rsplit("/", 1)[1]), {"etag": "x"})
    return get


def run(tmp, adapter=None, get=None, free=50 * GB, **kw):
    return core.acquire(adapter or Fake(), "XAUUSD", date(2020, 1, 1), date(2020, 1, 3), out=tmp, get=get or server(),
                        sleep=lambda s: None, usage=lambda p: Usage(0, 0, free), **kw)


def test_receipted_immutable_files_and_idempotent_resume(tmp_path):
    first = run(tmp_path)
    assert first["fetched"] == ["XAUUSD_1", "XAUUSD_2", "XAUUSD_3"]
    rec = json.loads((tmp_path / "raw/XAUUSD_1.receipt.json").read_text())
    raw = tmp_path / "raw/XAUUSD_1.csv"
    assert rec["sha256"] == core.sha256(raw.read_bytes()) and rec["rows"] == 2 and rec["etag"] == "x"
    assert oct(raw.stat().st_mode)[-3:] == "444"
    calls = []
    again = run(tmp_path, get=server(log=calls))                       # duplicate run: nothing re-fetched
    assert again["fetched"] == [] and again["already_done"] == 3 and calls == []


def test_an_interrupted_run_resumes_only_the_missing_chunks(tmp_path):
    def broken(url, params):
        if url.endswith("/3"):
            raise ConnectionError("network down")
        return server()(url, params)
    with pytest.raises(core.Refused, match="request failed \\(ConnectionError\\) after 5 retries"):
        run(tmp_path, get=broken)
    assert sorted(p.name for p in (tmp_path / "raw").glob("*.csv")) == ["XAUUSD_1.csv", "XAUUSD_2.csv"]
    calls = []
    assert run(tmp_path, get=server(log=calls))["fetched"] == ["XAUUSD_3"] and len(calls) == 1


def test_truncated_or_wrong_instrument_files_are_never_stored(tmp_path):
    trunc = {"https://example.invalid/2": [core.Response(200, b"instrument=XAUUSD\nrow\n", {})]}
    with pytest.raises(core.Refused, match="truncated"):
        run(tmp_path, get=server(trunc))
    assert not (tmp_path / "raw/XAUUSD_2.csv").exists() and not list((tmp_path / "raw").glob("*.part"))
    wrong = {"https://example.invalid/2": [core.Response(200, body("2", "EURUSD"), {})]}
    with pytest.raises(core.Refused, match="wrong instrument"):
        run(tmp_path, get=server(wrong))


def test_a_corrupted_receipted_file_stops_the_run(tmp_path):
    run(tmp_path)
    raw = tmp_path / "raw/XAUUSD_2.csv"
    raw.chmod(0o644)
    raw.write_bytes(body("2") + b"tampered")
    with pytest.raises(core.Refused, match="missing or altered"):
        run(tmp_path)


def test_rate_limits_are_retried_with_backoff_and_errors_are_not(tmp_path):
    waits = []
    limited = {"https://example.invalid/1": [core.Response(429, b"", {"retry-after": "7"}), core.Response(503, b"", {})]}
    core.acquire(Fake(), "XAUUSD", date(2020, 1, 1), date(2020, 1, 3), out=tmp_path, get=server(limited),
                 sleep=waits.append, usage=lambda p: Usage(0, 0, 50 * GB))
    assert waits[:2] == [7.0, 2.0]                                     # Retry-After honoured, then backoff
    denied = {"https://example.invalid/1": [core.Response(403, b"", {})]}
    with pytest.raises(core.Refused, match="HTTP 403"):
        run(tmp_path / "b", get=server(denied))


def test_unpermitted_terms_protected_windows_and_disk_refuse_before_any_request(tmp_path):
    calls = []
    for adapter in (Fake(),):
        unresolved = type("U", (Fake,), {"TERMS": replace(Fake.TERMS, status="UNRESOLVED")})()
        with pytest.raises(core.Refused, match="UNRESOLVED"):
            run(tmp_path, adapter=unresolved, get=server(log=calls))
    for inst, a, b in (("MNQ", date(2023, 1, 1), date(2023, 1, 5)), ("NQ", date(2024, 10, 1), date(2024, 11, 5)),
                       ("XAUUSD", date(2026, 8, 1), date(2026, 8, 2)), ("DGS10", date(2026, 6, 1), date(2026, 7, 1))):
        with pytest.raises(core.Refused, match="protected window"):
            core.acquire(Fake(), inst, a, b, out=tmp_path, get=server(log=calls), sleep=lambda s: None,
                         usage=lambda p: Usage(0, 0, 50 * GB))
    with pytest.raises(core.Refused, match="reserve"):
        run(tmp_path, free=6 * GB)                                     # 6 GiB free, 6 GiB reserve
    with pytest.raises(core.Refused, match="budget"):
        run(tmp_path, max_bytes=5)
    assert calls == []


def test_protected_spans_and_families():
    assert protected.family("mnq") == "index" and protected.family("XAUUSD") == "gold" and protected.family("DGS10") == "context"
    assert protected.permitted_spans("NQ", date(2020, 1, 1), date(2026, 12, 31)) == [
        (date(2020, 1, 1), date(2022, 10, 31)), (date(2024, 11, 1), date(2026, 1, 2))]   # index sealed 2026-01-03..06-30 (2026-11-18)
    assert protected.permitted_spans("XAUUSD", date(2003, 5, 5), date(2026, 12, 31)) == [(date(2003, 5, 5), date(2026, 6, 30))]
    protected.assert_permitted("GC", date(2019, 1, 1), date(2024, 10, 31))


def test_request_secrets_are_sent_but_never_stored_or_echoed(tmp_path):
    seen = []

    class Secret(Fake):
        def request_secrets(self):
            return {"params": {"apiKey": "SECRET-123"}, "headers": {"X-Test": "h"}}

    def get(url, params, headers=None):
        seen.append((params, headers))
        if url.endswith("/3"):
            raise ConnectionError(f"failed {url}?apiKey={params['apiKey']}")       # what requests would print
        return core.Response(200, body(url.rsplit("/", 1)[1]), {})
    with pytest.raises(core.Refused) as err:
        run(tmp_path, adapter=Secret(), get=get)
    assert "SECRET" not in str(err.value) and err.value.__cause__ is None and err.value.__suppress_context__
    assert seen[0][0]["apiKey"] == "SECRET-123" and seen[0][1] == {"X-Test": "h"}
    stored = "".join(p.read_text() for p in (tmp_path / "raw").glob("*.json"))
    assert "SECRET" not in stored and stored                                     # receipts never hold the key


def test_quarantined_paths_are_refused_without_being_touched(tmp_path):
    q = tmp_path / "_quarantine" / "x"
    with pytest.raises(core.Refused, match="quarantine"):
        run(q)
    assert not q.exists()
    with pytest.raises(core.Refused, match="quarantine"):
        core.receipts(q)


def test_a_transient_network_error_is_retried_with_backoff(tmp_path):
    calls, waits = {"n": 0}, []

    def flaky(url, params):
        calls["n"] += 1
        if url.endswith("/2") and calls["n"] < 4:
            raise ConnectionError("blip")
        return core.Response(200, body(url.rsplit("/", 1)[1]), {})
    lines = []
    out = core.acquire(Fake(), "XAUUSD", date(2020, 1, 1), date(2020, 1, 3), out=tmp_path, get=flaky, sleep=waits.append,
                       usage=lambda p: Usage(0, 0, 50 * GB), progress=lines.append)
    assert out["fetched"] == ["XAUUSD_1", "XAUUSD_2", "XAUUSD_3"] and waits[1:3] == [1.0, 2.0]
    assert lines[-1].startswith("3/3 XAUUSD_3")
