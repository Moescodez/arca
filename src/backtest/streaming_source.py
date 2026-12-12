"""Bounded reads of existing canonical minute CSVs; no acquisition or conversion."""
from __future__ import annotations

import csv
import hashlib
import os
import stat
from pathlib import Path

import pandas as pd

from src.backtest.replay_engine import REQUIRED


def csv_sessions(path, expected_sha256):
    """Yield <=390 rows. Verify source identity at EOF before a run may complete.

    Canonical CSV: REQUIRED replay columns, one physical line per row. Untrusted
    pickle deserialization and in-memory CSV reads are deliberately unavailable.
    """
    from src.data_acquisition.core import assert_not_quarantined
    assert_not_quarantined(Path(path))
    path = Path(path).absolute()
    if path.resolve() != path:
        raise ValueError('Symlink input paths are not supported')
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, 'rb') as handle:
        before = os.fstat(handle.fileno())
        if not stat.S_ISREG(before.st_mode):
            raise ValueError('Source must be a regular CSV file')
        digest = hashlib.sha256()

        def lines():
            while True:
                raw = handle.readline(4097)
                if not raw:
                    break
                if len(raw) > 4096:
                    raise ValueError('CSV line exceeds 4096 bytes')
                digest.update(raw)
                # csv.reader must not accumulate an unbounded quoted multiline field.
                yield next(csv.reader([raw.decode('utf-8-sig')], strict=True))

        rows = iter(lines())
        header = next(rows, [])
        if len(set(header)) != len(header) or not set(REQUIRED) <= set(header):
            raise ValueError('Missing or duplicate canonical minute columns')
        buffer, day = [], None
        for values in rows:
            if len(values) != len(header):
                raise ValueError('Malformed CSV row')
            row = dict(zip(header, values))
            current = row['session_end_date']
            if day is not None and current != day:
                yield frame_for(buffer)
                buffer = []
            day = current
            if len(buffer) >= 390:
                raise ValueError('Session exceeds 390 rows')
            buffer.append(row)
        if buffer:
            yield frame_for(buffer)
        after = os.fstat(handle.fileno())
        if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
            raise ValueError('CSV changed during streaming')
        if digest.hexdigest() != expected_sha256:
            raise ValueError('CSV checksum mismatch; no successful receipt may be published')


def frame_for(rows):
    frame = pd.DataFrame(rows)
    for key in ('open', 'high', 'low', 'close', 'volume'):
        frame[key] = pd.to_numeric(frame[key], errors='raise')
    # Parse explicit offsets; never guess a timezone for naive data.
    for key in ('bar_start_utc', 'bar_start_et'):
        if not frame[key].str.contains(r'(?:Z|[+-]\d\d:\d\d)$', regex=True).all():
            raise ValueError('Explicit timestamp offsets required')
        frame[key] = pd.to_datetime(frame[key], utc=True)
    frame['bar_start_et'] = frame.bar_start_et.dt.tz_convert('America/New_York')
    return frame
