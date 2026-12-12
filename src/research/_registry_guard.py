"""Serialise experiment-registry appends across threads and processes (AUD-02).

`src/research/experiment_registry.py` is SHA-256-pinned by frozen protocols (MNQ-C1 v1 preregistration, ema20 and
ema50 protocols, three registry rows), so it must stay byte-identical. This guard wraps its `append_event` right
after the module is imported, so every caller, including `from ... import append_event`, gets the guarded version:

- an exclusive `fcntl.flock` on `<registry>.lock` covers the whole read, duplicate check, checksum, append and fsync;
- the lock is polled for at most LOCK_TIMEOUT_S, then TimeoutError: never an unlocked append;
- a registry whose last byte is not a newline (a torn or truncated tail) is refused with RegistryTornTail and
  left untouched; repair is a separate manual step;
- rows are written by the original, unchanged function, so the encoding stays byte-identical.

Readers are not locked: a reader racing a writer can at worst raise and retry; it cannot corrupt the chain.
"""
from __future__ import annotations

import fcntl
import functools
import importlib.abc
import importlib.machinery
import os
import sys
import time

TARGET = "src.research.experiment_registry"
LOCK_TIMEOUT_S = 30.0


class RegistryTornTail(RuntimeError):
    """The registry does not end with a newline; appending would merge rows and break the chain."""


def _guard(original, module):
    @functools.wraps(original)
    def append_event(event):
        path = module.PATH                      # read at call time, so a monkeypatched test PATH gets its own lock
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path.with_name(path.name + ".lock"), "a+") as lock:
            deadline = time.monotonic() + LOCK_TIMEOUT_S
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise TimeoutError(f"registry lock not acquired within {LOCK_TIMEOUT_S}s; nothing appended")
                    time.sleep(0.02)
            try:
                if path.exists() and path.stat().st_size:
                    with path.open("rb") as handle:
                        handle.seek(-1, os.SEEK_END)
                        if handle.read(1) != b"\n":
                            raise RegistryTornTail(f"{path} does not end with a newline; refusing to append")
                return original(event)
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)

    append_event.registry_guard = True
    return append_event


def install(module) -> None:
    if not getattr(module.append_event, "registry_guard", False):
        module.append_event = _guard(module.append_event, module)


class _Loader(importlib.abc.Loader):
    def __init__(self, inner):
        self._inner = inner

    def create_module(self, spec):
        return self._inner.create_module(spec)

    def exec_module(self, module):
        self._inner.exec_module(module)
        install(module)

    def __getattr__(self, name):                # get_source, get_code, is_package, ... for inspect and tooling
        return getattr(self._inner, name)


class _Finder(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name != TARGET:
            return None
        spec = importlib.machinery.PathFinder.find_spec(name, path)
        if spec is not None and spec.loader is not None and not isinstance(spec.loader, _Loader):
            spec.loader = _Loader(spec.loader)
        return spec


def activate() -> None:
    if TARGET in sys.modules:
        install(sys.modules[TARGET])
    elif not any(isinstance(finder, _Finder) for finder in sys.meta_path):
        sys.meta_path.insert(0, _Finder())
