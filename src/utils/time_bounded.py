"""Run callables with a hard wall-clock timeout (thread pool)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from typing import Callable, Optional, TypeVar

T = TypeVar("T")


def call_with_timeout(
    fn: Callable[[], T],
    timeout_sec: float,
    *,
    default: Optional[T] = None,
) -> Optional[T]:
    """Return fn() or default if timeout_sec elapses."""
    if timeout_sec <= 0:
        return fn()
    with ThreadPoolExecutor(max_workers=1) as pool:
        fut = pool.submit(fn)
        try:
            return fut.result(timeout=timeout_sec)
        except FuturesTimeoutError:
            return default
        except Exception:
            raise
