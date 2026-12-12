"""Tests for atomic JSON file writes."""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from src.utils.atomic_json import atomic_write_json


class TestAtomicWriteJson:
    def test_writes_complete_valid_json(self, tmp_path: Path):
        target = tmp_path / "nested" / "state.json"
        payload = {"ticker": "QQQ", "values": [1, 2, 3]}

        atomic_write_json(target, payload, trailing_newline=True)

        assert target.is_file()
        loaded = json.loads(target.read_text(encoding="utf-8"))
        assert loaded == payload
        assert target.read_text(encoding="utf-8").endswith("\n")

    def test_no_partial_read_during_replace(self, tmp_path: Path):
        """Readers should see prior complete file or new complete file, never truncated JSON."""
        target = tmp_path / "race.json"
        atomic_write_json(target, {"version": 1, "data": "x" * 5000})

        seen: list[str] = []
        stop = threading.Event()

        def reader():
            while not stop.is_set():
                if not target.exists():
                    continue
                text = target.read_text(encoding="utf-8")
                if text:
                    seen.append(text)
                    json.loads(text)

        threads = [threading.Thread(target=reader) for _ in range(4)]
        for t in threads:
            t.start()

        for i in range(2, 12):
            atomic_write_json(target, {"version": i, "data": "y" * 8000})

        stop.set()
        for t in threads:
            t.join(timeout=2)

        assert seen
        for text in seen:
            parsed = json.loads(text)
            assert "version" in parsed
            assert isinstance(parsed["data"], str)

    def test_default_str_serialization(self, tmp_path: Path):
        from datetime import datetime, timezone

        target = tmp_path / "board.json"
        ts = datetime(2026, 6, 30, tzinfo=timezone.utc)
        atomic_write_json(target, {"updated_at": ts}, default=str)

        loaded = json.loads(target.read_text(encoding="utf-8"))
        assert "2026-06-30" in loaded["updated_at"]
