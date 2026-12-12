"""Sampled process RSS guard for macOS and Linux; no dependency or data access."""
from __future__ import annotations

import os
import subprocess
import threading
import time


def rss_mb(pid: int) -> float:
    try:
        result = subprocess.run(['/bin/ps', '-o', 'rss=', '-p', str(pid)],
                                capture_output=True, text=True, timeout=2, check=True)
        return int(result.stdout.strip()) / 1024
    except (OSError, subprocess.SubprocessError, ValueError):
        if pid != os.getpid():
            raise
        # /bin/ps can be unavailable (sandboxed shells). Peak RSS of this process is an upper bound of current RSS,
        # so the budget check stays conservative.
        import resource
        import sys
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == 'darwin' else 1024)


def start_watchdog(on_failure, *, memory_mb=1500, seconds=1800, interval=.5):
    """Return stop Event. Sampled RSS may overshoot between checks, not an OS quota.

    Exit immediately after a failed budget check so native allocations cannot keep
    growing while the main Python thread is inside pandas/numpy.
    """
    stop = threading.Event()
    deadline = time.monotonic() + seconds

    def watch():
        while not stop.wait(interval):
            try:
                used = rss_mb(os.getpid())
                reason = (f'RSS budget exceeded: {used:.1f} > {memory_mb} MiB'
                          if used > memory_mb else
                          'Wall-time budget exceeded' if time.monotonic() > deadline else None)
            except Exception as exc:
                reason = f'Resource monitoring failed: {type(exc).__name__}'
            if reason and not stop.is_set():
                try:
                    on_failure(reason)
                finally:
                    os._exit(1)

    threading.Thread(target=watch, daemon=True, name='arca-resource-budget').start()
    return stop
