"""R2 B0.1 closed-network guard (verification tool, not product code).

Loaded through ``PYTHONPATH`` so it applies to the packaged interpreter *before*
the product starts:

    R2_NETGUARD_MODE=enforce R2_NETGUARD_LOG=/path/netguard.log PYTHONPATH=<pkg>/rc/netguard

It refuses every non-loopback connection and DNS lookup and writes a ``DENY`` line
for each attempt, so "the package ran without touching the network" is evidence
from the process itself rather than an assumption. Loopback, AF_UNIX and the
``socketpair``/``ioctl`` paths the product needs are left untouched.

Modes: ``enforce`` (default) refuses, ``audit`` only logs.
"""

from __future__ import annotations

import os
import socket
import sys
import threading

_MODE = os.environ.get("R2_NETGUARD_MODE", "enforce").lower()
_LOG_PATH = os.environ.get("R2_NETGUARD_LOG", "")
_ALLOW = {"127.0.0.1", "::1", "localhost", "0.0.0.0", "::", ""}
_lock = threading.Lock()
_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex
_original_getaddrinfo = socket.getaddrinfo
_original_gethostbyname = socket.gethostbyname
_original_create_connection = socket.create_connection


def _log(line: str) -> None:
    if _LOG_PATH:
        try:
            with _lock, open(_LOG_PATH, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError:
            pass


def _is_loopback(host: object) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "replace")
    text = str(host or "")
    return text in _ALLOW or text.startswith("127.") or text.startswith("::ffff:127.")


def _deny(what: str, target: object) -> None:
    _log(f"DENY {what} {target}")
    if _MODE == "enforce":
        raise OSError(f"closed-network guard: {what} to {target} refused")


def _guarded_connect(self, address):  # type: ignore[no-untyped-def]
    if self.family in (socket.AF_INET, socket.AF_INET6):
        host = address[0] if isinstance(address, tuple) and address else address
        if not _is_loopback(host):
            _deny("connect", address)
    return _original_connect(self, address)


def _guarded_connect_ex(self, address):  # type: ignore[no-untyped-def]
    if self.family in (socket.AF_INET, socket.AF_INET6):
        host = address[0] if isinstance(address, tuple) and address else address
        if not _is_loopback(host):
            _deny("connect_ex", address)
            if _MODE == "enforce":
                return 111  # ECONNREFUSED, without opening a socket
    return _original_connect_ex(self, address)


def _guarded_getaddrinfo(host, *args, **kwargs):  # type: ignore[no-untyped-def]
    if not _is_loopback(host):
        _deny("getaddrinfo", host)
    return _original_getaddrinfo(host, *args, **kwargs)


def _guarded_gethostbyname(host):  # type: ignore[no-untyped-def]
    if not _is_loopback(host):
        _deny("gethostbyname", host)
    return _original_gethostbyname(host)


def _guarded_create_connection(address, *args, **kwargs):  # type: ignore[no-untyped-def]
    host = address[0] if isinstance(address, tuple) and address else address
    if not _is_loopback(host):
        _deny("create_connection", address)
    return _original_create_connection(address, *args, **kwargs)


socket.socket.connect = _guarded_connect
socket.socket.connect_ex = _guarded_connect_ex
socket.getaddrinfo = _guarded_getaddrinfo
socket.gethostbyname = _guarded_gethostbyname
socket.create_connection = _guarded_create_connection

_log(f"GUARD start mode={_MODE} python={sys.version.split()[0]}")
