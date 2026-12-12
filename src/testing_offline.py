"""Opt-in pytest plugin: refuse every outbound network connection except localhost, so tests that reach live data
providers fail at once instead of hanging, and never spend provider quota (Alpha Vantage free tier: 25 calls a day).

    OMP_NUM_THREADS=1 .venv/bin/python -m pytest -p src.testing_offline -q

It does not change tests/conftest.py (the live-file guard). A test that fails only under this plugin depends on the
network and should mock its client.
"""
from __future__ import annotations

import os
import socket

_LOCAL = {"127.0.0.1", "::1", "localhost", "0.0.0.0"}
_real_connect = socket.socket.connect
_real_create = socket.create_connection


class NetworkBlocked(OSError):
    pass


def _host(address) -> str:
    if isinstance(address, tuple) and address:
        return str(address[0])
    return str(address)


def _guard_connect(self, address):
    if self.family == getattr(socket, "AF_UNIX", None) or _host(address) in _LOCAL:
        return _real_connect(self, address)
    raise NetworkBlocked(f"network disabled in offline tests: {_host(address)}")


def _guard_create(address, *args, **kwargs):
    if _host(address) in _LOCAL:
        return _real_create(address, *args, **kwargs)
    raise NetworkBlocked(f"network disabled in offline tests: {_host(address)}")


_PROXY_VARS = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
_saved_env: dict = {}


def pytest_configure(config):
    # a local proxy would otherwise carry remote requests through an allowed localhost connection
    for k in _PROXY_VARS:
        if k in os.environ:
            _saved_env[k] = os.environ.pop(k)
    socket.socket.connect = _guard_connect
    socket.create_connection = _guard_create


def pytest_unconfigure(config):
    os.environ.update(_saved_env)
    socket.socket.connect = _real_connect
    socket.create_connection = _real_create
