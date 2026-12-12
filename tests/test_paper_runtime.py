"""The human paper runtime must be causal, offline, and fail closed."""

from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from src.research.paper_runtime import (
    MODE,
    acknowledge_operator,
    audit_paper_runtime,
    import_paper_fill,
    prepare_research_decision,
    record_abstention,
    record_anchor,
    record_exit,
    record_mark,
    record_review,
    read_verified_paper_snapshot,
    register_paper_runtime,
    status_paper_runtime,
    verify_paper_ledger,
)
from src.research.prospective_validation import (
    _is_market_session,
    _normalise_event,
    _session_close,
    register_shadow_candidate,
)
from src.research.reliability_evidence import canonical_sha256


SHADOW_AT = "2026-10-20T18:00:00+00:00"
PAPER_AT = "2026-10-21T20:00:00+00:00"
POLICY = Path(__file__).resolve().parents[1] / "configs" / "paper_research_policy.json"


def _saved_backtest(root: Path, *, qualified: bool = True) -> Path:
    source = root / "reports" / "backtests" / "QQQ" / "inputs" / "bars.csv"
    source.parent.mkdir(parents=True)
    source.write_text(
        "Date,Open,High,Low,Close,Volume\n"
        "2026-10-16,100,102,99,101,1000\n"
        "2026-10-19,101,103,100,102,1100\n",
        encoding="utf-8",
    )
    implementation_hashes = {}
    for relative, body in (
        ("src/backtest/pattern_backtester.py", "# frozen pattern engine\n"),
        ("src/backtest/execution.py", "# frozen execution contract\n"),
    ):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        implementation_hashes[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    payload = {
        "ticker": "QQQ",
        "asset_scope": "underlying_stock_etf_only",
        "methodology_version": "causal_execution_v2",
        "validation_status": "needs_more_evidence",
        "sample_size": 20,
        "input_snapshot": {
            "path": str(source),
            "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "index_timezone": "UTC",
            "data_hash_scheme": "canonical_v1",
        },
        "validation": {
            "methodology_version": "causal_execution_v2",
            "promotion_eligible": qualified,
            "data_hash": "d" * 64,
            "implementation_hashes": implementation_hashes,
            "implementation_hashes_complete": True,
            "configuration": {
                "tickers": ["QQQ"],
                "timeframes": ["1d"],
                "max_hold_bars": 20,
                "entry_rule": "next_open",
                "cost_bps_per_side": 10.0,
            },
        },
    }
    path = root / "data" / "research" / "companies" / "QQQ" / "strategy_backtests.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _add_closed_shadow_evidence(shadow: dict, count: int = 50) -> None:
    manifest = shadow["manifest"]
    ledger = Path(shadow["ledger_path"])
    rows = [json.loads(line) for line in ledger.read_text(encoding="utf-8").splitlines()]
    previous = rows[-1]["event_sha256"]
    next_day = date(2026, 10, 21)
    completed = 0
    while completed < count:
        if not _is_market_session(next_day):
            next_day += timedelta(days=1)
            continue
        trade_id = f"shadow-{completed + 1}"
        stamp = _session_close(next_day).replace(microsecond=0).isoformat()
        decision = _normalise_event(
            {
                "event_id": f"decision:{trade_id}",
                "event_type": "decision",
                "ticker": "QQQ",
                "observed_at": stamp,
                "session_date": next_day.isoformat(),
                "trade_id": trade_id,
                "direction": "long",
                "entry_assumption": 100.0,
                "invalidation": 95.0,
                "target": 110.0,
            },
            manifest,
            stamp,
        )
        for payload in (
            decision,
            _normalise_event(
                {
                    "event_id": f"entry:{trade_id}",
                    "event_type": "entry",
                    "ticker": "QQQ",
                    "observed_at": stamp,
                    "trade_id": trade_id,
                    "parent_event_id": f"decision:{trade_id}",
                    # Replaced after the decision row is finalized below.
                    "parent_event_sha256": "0" * 64,
                },
                manifest,
                stamp,
            ),
            _normalise_event(
                {
                    "event_id": f"exit:{trade_id}",
                    "event_type": "exit",
                    "ticker": "QQQ",
                    "observed_at": stamp,
                    "trade_id": trade_id,
                    "parent_event_id": f"entry:{trade_id}",
                    "parent_event_sha256": "0" * 64,
                    "realized_r": 0.5,
                },
                manifest,
                stamp,
            ),
        ):
            if payload["event_type"] == "entry":
                payload["parent_event_sha256"] = rows[-1]["event_sha256"]
            elif payload["event_type"] == "exit":
                payload["parent_event_sha256"] = rows[-1]["event_sha256"]
            payload["sequence"] = len(rows) + 1
            payload["previous_event_sha256"] = previous
            payload["event_sha256"] = canonical_sha256(payload)
            previous = payload["event_sha256"]
            rows.append(payload)
        completed += 1
        next_day += timedelta(days=1)
    ledger.write_text(
        "".join(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n" for row in rows),
        encoding="utf-8",
    )


def _register(tmp_path: Path) -> tuple[Path, Path, dict]:
    shadow_root = tmp_path / "shadow"
    shadow = register_shadow_candidate(
        "QQQ",
        _saved_backtest(tmp_path),
        selection_reason="Freeze this candidate for a prospective paper-runtime test.",
        root=tmp_path,
        prospective_root=shadow_root,
        _testing_registration_now=SHADOW_AT,
    )
    _add_closed_shadow_evidence(shadow)
    paper_root = tmp_path / "paper"
    paper = register_paper_runtime(
        Path(shadow["manifest_path"]),
        shadow_ledger_path=Path(shadow["ledger_path"]),
        operator_id="human-operator-1",
        registration_reason="Begin isolated manual paper research after binding the exact shadow tip.",
        paper_root=paper_root,
        policy_path=POLICY,
        _testing_now=PAPER_AT,
    )
    return Path(paper["manifest_path"]), paper_root, paper


def _prepare_and_ack(manifest: Path) -> None:
    prepare_research_decision(
        manifest,
        event_id="decision:trade-1",
        trade_id="trade-1",
        observed_at="2026-10-21T20:01:00+00:00",
        session_date="20261021",
        direction="long",
        regime="neutral",
        thesis="VWAP reclaim with RSI confirmation and expanding volume in the frozen setup.",
        signal_snapshot_sha256="1" * 64,
        planned_entry=100.0,
        invalidation=95.0,
        target=110.0,
        max_risk_r=1.0,
        _testing_now="2026-10-21T20:01:30+00:00",
    )
    acknowledge_operator(
        manifest,
        event_id="ack:trade-1",
        trade_id="trade-1",
        observed_at="2026-10-21T20:02:00+00:00",
        operator_id="human-operator-1",
        accepted=True,
        agrees_with_research=True,
        _testing_now="2026-10-21T20:02:30+00:00",
    )


def _fill(manifest: Path) -> None:
    import_paper_fill(
        manifest,
        event_id="fill:trade-1",
        trade_id="trade-1",
        observed_at="2026-10-21T20:03:00+00:00",
        session_date="2026-10-21",
        direction="long",
        regime="neutral",
        price=100.10,
        expected_price=100.0,
        quantity=10.0,
        multiplier=1.0,
        commission=1.0,
        fees=0.5,
        slippage_bps=10.0,
        source_record_sha256="A" * 64,
        _testing_now="2026-10-21T20:03:30+00:00",
    )


def test_registration_binds_exact_shadow_and_denies_all_authority(tmp_path):
    manifest_path, _, result = _register(tmp_path)
    manifest = result["manifest"]
    assert manifest["mode"] == MODE == "human_manual_paper"
    assert manifest["prior_shadow"]["chain_tip_sha256"]
    assert manifest["prior_shadow"]["ledger_sha256"]
    assert manifest["prior_shadow"]["event_count"] == 151
    assert manifest["upstream_qualification"]["closed_observation_count"] == 50
    assert manifest["configuration_sha256"]
    assert manifest["implementation_identity_sha256"] == manifest["strategy_sha256"]
    assert manifest["policy_sha256"]
    assert manifest["broker_connection"] is False
    assert manifest["credential_storage"] is False
    assert manifest["automated_execution"] is False
    assert manifest["system_order_authority"] is False
    status = status_paper_runtime(manifest_path)
    assert status["status"] == "VALID_RESEARCH_ONLY"
    assert not any(value for key, value in status["authority"].items() if key != "research_only")


def test_manual_lifecycle_is_costed_and_independently_reconciled(tmp_path):
    manifest, _, _ = _register(tmp_path)
    _prepare_and_ack(manifest)
    _fill(manifest)
    record_mark(
        manifest,
        event_id="mark:trade-1",
        trade_id="trade-1",
        observed_at="2026-10-21T20:04:00+00:00",
        session_date="2026-10-21",
        price=103.0,
        source_record_sha256="3" * 64,
        _testing_now="2026-10-21T20:04:30+00:00",
    )
    # Gross = (105-100.10)*10 = 49; costs = 3; actual-fill-to-stop risk = 51.
    record_exit(
        manifest,
        event_id="exit:trade-1",
        trade_id="trade-1",
        observed_at="2026-10-21T20:05:00+00:00",
        session_date="2026-10-21",
        price=105.0,
        quantity=10.0,
        multiplier=1.0,
        commission=1.0,
        fees=0.5,
        realized_r=46.0 / 51.0,
        exit_reason="Frozen target-management rule completed the manual paper observation.",
        source_record_sha256="4" * 64,
        _testing_now="2026-10-21T20:05:30+00:00",
    )
    verification = verify_paper_ledger(manifest)
    assert verification["valid"] is True
    assert verification["trade_states"] == {"trade-1": "closed"}
    assert status_paper_runtime(manifest)["closed_trade_count"] == 1


def test_fill_requires_matching_human_ack_and_no_broker_features(tmp_path):
    manifest, _, _ = _register(tmp_path)
    prepare_research_decision(
        manifest,
        event_id="decision:trade-1",
        trade_id="trade-1",
        observed_at="2026-10-21T20:01:00+00:00",
        session_date="2026-10-21",
        direction="long",
        regime="neutral",
        thesis="Manual paper decision with a frozen thesis and no execution authority.",
        signal_snapshot_sha256="1" * 64,
        planned_entry=100.0,
        invalidation=95.0,
        target=110.0,
        max_risk_r=1.0,
        _testing_now="2026-10-21T20:01:30+00:00",
    )
    with pytest.raises(ValueError, match="operator acknowledgment"):
        _fill(manifest)
    with pytest.raises(ValueError, match="identity"):
        acknowledge_operator(
            manifest,
            event_id="ack:wrong",
            trade_id="trade-1",
            observed_at="2026-10-21T20:02:00+00:00",
            operator_id="someone-else",
            accepted=True,
            agrees_with_research=True,
            _testing_now="2026-10-21T20:02:30+00:00",
        )
    source = Path(__file__).resolve().parents[1] / "src" / "research" / "paper_runtime.py"
    text = source.read_text(encoding="utf-8")
    assert "requests" not in text
    assert "yfinance" not in text
    assert "websocket" not in text


@pytest.mark.parametrize(
    ("observed_at", "now", "message"),
    [
        ("2026-10-21T19:59:59+00:00", "2026-10-21T20:01:00+00:00", "predates"),
        ("2026-10-21T20:02:00+00:00", "2026-10-21T20:01:00+00:00", "future"),
        ("2026-10-21T20:01:00+00:00", "2026-10-21T20:20:01+00:00", "recording delay"),
    ],
)
def test_backfill_future_and_stale_imports_are_rejected(tmp_path, observed_at, now, message):
    manifest, _, _ = _register(tmp_path)
    with pytest.raises(ValueError, match=message):
        prepare_research_decision(
            manifest,
            event_id="decision:trade-1",
            trade_id="trade-1",
            observed_at=observed_at,
            session_date="2026-10-21",
            direction="long",
            regime="neutral",
            thesis="This timestamp should fail the causal paper validation boundary.",
            signal_snapshot_sha256="1" * 64,
            planned_entry=100.0,
            invalidation=95.0,
            target=110.0,
            max_risk_r=1.0,
            _testing_now=now,
        )


def test_session_date_before_registration_is_rejected(tmp_path):
    manifest, _, _ = _register(tmp_path)
    with pytest.raises(ValueError, match="session_date predates"):
        prepare_research_decision(
            manifest, event_id="decision:old-session", trade_id="trade-old",
            observed_at="2026-10-21T20:01:00+00:00", session_date="2026-10-20",
            direction="long", regime="neutral",
            thesis="An earlier session cannot be inserted after the paper clock starts.",
            signal_snapshot_sha256="1" * 64, planned_entry=100.0,
            invalidation=95.0, target=110.0, max_risk_r=1.0,
            _testing_now="2026-10-21T20:01:30+00:00",
        )


def test_duplicate_events_sessions_and_sources_are_rejected(tmp_path):
    manifest, _, _ = _register(tmp_path)
    _prepare_and_ack(manifest)
    _fill(manifest)
    snapshot = read_verified_paper_snapshot(manifest)
    assert snapshot["rows"][1]["session_date"] == "2026-10-21"
    assert snapshot["rows"][3]["source_record_sha256"] == "a" * 64
    with pytest.raises(ValueError, match="duplicate paper event_id"):
        record_mark(
            manifest,
            event_id="fill:trade-1",
            trade_id="trade-1",
            observed_at="2026-10-21T20:04:00+00:00",
            session_date="2026-10-21",
            price=101.0,
            source_record_sha256="3" * 64,
            _testing_now="2026-10-21T20:04:30+00:00",
        )
    with pytest.raises(ValueError, match="duplicate source record"):
        record_mark(
            manifest,
            event_id="mark:duplicate-source",
            trade_id="trade-1",
            observed_at="2026-10-21T20:04:00+00:00",
            session_date="2026-10-21",
            price=101.0,
            source_record_sha256="a" * 64,
            _testing_now="2026-10-21T20:04:30+00:00",
        )
    with pytest.raises(ValueError, match="duplicate observation session"):
        record_abstention(
            manifest,
            event_id="abstain:same-session",
            observed_at="2026-10-21T20:05:00+00:00",
            session_date="2026-10-21",
            reason="No second session-level observation is permitted for this date.",
            _testing_now="2026-10-21T20:05:30+00:00",
        )


def test_slippage_and_realized_r_must_match_independent_math(tmp_path):
    manifest, _, _ = _register(tmp_path)
    _prepare_and_ack(manifest)
    with pytest.raises(ValueError, match="frozen planned_entry"):
        import_paper_fill(
            manifest, event_id="fill:wrong-expected", trade_id="trade-1",
            observed_at="2026-10-21T20:03:00+00:00", session_date="2026-10-21",
            direction="long", regime="neutral", price=99.0, expected_price=99.0,
            quantity=10.0, slippage_bps=0.0, source_record_sha256="5" * 64,
            _testing_now="2026-10-21T20:03:30+00:00",
        )
    with pytest.raises(ValueError, match="outside frozen"):
        import_paper_fill(
            manifest, event_id="fill:outside", trade_id="trade-1",
            observed_at="2026-10-21T20:03:00+00:00", session_date="2026-10-21",
            direction="long", regime="neutral", price=111.0, expected_price=100.0,
            quantity=10.0, slippage_bps=1100.0, source_record_sha256="6" * 64,
            _testing_now="2026-10-21T20:03:30+00:00",
        )
    with pytest.raises(ValueError, match="slippage_bps mismatch"):
        import_paper_fill(
            manifest,
            event_id="fill:bad-slippage",
            trade_id="trade-1",
            observed_at="2026-10-21T20:03:00+00:00",
            session_date="2026-10-21",
            direction="long",
            regime="neutral",
            price=100.10,
            expected_price=100.0,
            quantity=10.0,
            slippage_bps=0.0,
            source_record_sha256="2" * 64,
            _testing_now="2026-10-21T20:03:30+00:00",
        )
    _fill(manifest)
    with pytest.raises(ValueError, match="realized_r mismatch"):
        record_exit(
            manifest,
            event_id="exit:bad-r",
            trade_id="trade-1",
            observed_at="2026-10-21T20:04:00+00:00",
            session_date="2026-10-21",
            price=105.0,
            quantity=10.0,
            commission=1.0,
            fees=0.5,
            realized_r=1.5,
            exit_reason="Deliberately mismatched outcome for verifier rejection.",
            source_record_sha256="4" * 64,
            _testing_now="2026-10-21T20:04:30+00:00",
        )


def test_registration_rejects_unqualified_or_empty_shadow(tmp_path):
    for name, qualified, message in (
        ("failed", False, "not historically qualified"),
        ("empty", True, "minimum positive closed-observation evidence"),
    ):
        root = tmp_path / name
        shadow = register_shadow_candidate(
            "QQQ",
            _saved_backtest(root, qualified=qualified),
            selection_reason="Freeze this candidate while testing the paper-stage qualification gate.",
            root=root,
            prospective_root=root / "shadow",
            _testing_registration_now=SHADOW_AT,
        )
        with pytest.raises(ValueError, match=message):
            register_paper_runtime(
                Path(shadow["manifest_path"]),
                shadow_ledger_path=Path(shadow["ledger_path"]),
                operator_id="human-operator-1",
                registration_reason="This paper registration must fail closed on upstream evidence.",
                paper_root=root / "paper",
                policy_path=POLICY,
                _testing_now=PAPER_AT,
            )


def test_tamper_and_symlink_fail_closed(tmp_path):
    manifest, paper_root, _ = _register(tmp_path)
    ledger = next((paper_root / "ledgers").glob("*.jsonl"))
    original = ledger.read_text(encoding="utf-8")
    ledger.write_text(original.replace("research_only\":true", "research_only\":false"), encoding="utf-8")
    verification = verify_paper_ledger(manifest)
    assert verification["valid"] is False
    assert "checksum" in verification["error"] or "binding" in verification["error"]

    other = tmp_path / "other.json"
    other.write_text(manifest.read_text(encoding="utf-8"), encoding="utf-8")
    symlink = paper_root / "manifests" / "linked.json"
    symlink.symlink_to(other)
    with pytest.raises(ValueError, match="missing or unreadable"):
        status_paper_runtime(symlink)


def test_review_and_anchor_do_not_self_grant_independence(tmp_path):
    manifest, paper_root, _ = _register(tmp_path)
    with pytest.raises(ValueError, match="signed reviewer attestation"):
        record_review(
            manifest,
            event_id="review:unsafe",
            observed_at="2026-10-21T20:01:00+00:00",
            review_scope="ledger",
            trade_id=None,
            ledger_match=True,
            independent=True,
            approved=True,
            reviewer_id="reviewer-1",
            findings="A local row must not claim independent approval.",
            _testing_now="2026-10-21T20:01:30+00:00",
        )
    record_review(
        manifest, event_id="review:1", observed_at="2026-10-21T20:01:00+00:00",
        review_scope="ledger", trade_id=None, ledger_match=True,
        independent=False, approved=False, reviewer_id="reviewer-1",
        findings="Local reconciliation only; signed external attestation remains required.",
        _testing_now="2026-10-21T20:01:30+00:00",
    )
    record_anchor(
        manifest,
        event_id="anchor:1",
        observed_at="2026-10-21T20:02:00+00:00",
        anchor_medium="manual_export",
        anchor_reference_sha256="a" * 64,
        _testing_now="2026-10-21T20:02:30+00:00",
    )
    verification = verify_paper_ledger(manifest)
    assert verification["valid"] is True
    assert verification["external_anchor_verified"] is False
    report = audit_paper_runtime(paper_root=paper_root)
    assert report["valid_count"] == 1
    assert report["system_order_authority"] is False

