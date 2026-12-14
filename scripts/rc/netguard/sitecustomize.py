"""Closed-network guard for the ADOP0003 RC offline verification (release tooling only).

Loaded automatically when this directory is on ``PYTHONPATH`` (site.py imports
``sitecustomize``). It refuses every outbound connection that is not loopback and refuses
DNS resolution of anything but local names, and records each refusal to
``AMRE_NETGUARD_LOG`` — so the RC install/run evidence can show that the package never
touched an external network.

It is deliberately *not* shipped as part of the product: it exists to prove the closed-network
claim during verification. ``AMRE_NETGUARD_MODE=audit`` only logs, ``enforce`` (default) blocks.
"""

from __future__ import annotations

import os
import socket
import sys
import threading

_MODE = os.environ.get("AMRE_NETGUARD_MODE", "enforce").strip().lower() or "enforce"
_LOG_PATH = os.environ.get("AMRE_NETGUARD_LOG", "")
_LOCK = threading.Lock()

_ALLOWED_NAMES = {"localhost", "localhost.localdomain", "ip6-localhost", ""}
_LOCAL_PREFIXES = ("127.",)


def _is_loopback_host(host: object) -> bool:
    if host is None:
        return True
    text = str(host).strip().strip("[]").lower()
    if text in _ALLOWED_NAMES:
        return True
    if text == "::1" or text.startswith("::ffff:127."):
        return True
    return any(text.startswith(prefix) for prefix in _LOCAL_PREFIXES)


def _record(kind: str, detail: str) -> None:
    line = f"{kind}\t{detail}\n"
    with _LOCK:
        if _LOG_PATH:
            try:
                with open(_LOG_PATH, "a", encoding="utf-8") as handle:
                    handle.write(line)
                    handle.flush()
                return
            except OSError:
                pass
        sys.stderr.write(f"[netguard] {line}")


def _install() -> None:
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex
    real_getaddrinfo = socket.getaddrinfo
    real_sendto = socket.socket.sendto

    def _check(address: object, kind: str) -> bool:
        if isinstance(address, tuple) and address:
            host = address[0]
            if not _is_loopback_host(host):
                _record("DENY", f"{kind} {host}:{address[1] if len(address) > 1 else '?'}")
                return False
        return True

    def connect(self, address):  # type: ignore[no-untyped-def]
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _check(address, "connect"):
            raise OSError(101, f"Network is unreachable (closed-network guard: {address!r})")
        return real_connect(self, address)

    def connect_ex(self, address):  # type: ignore[no-untyped-def]
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _check(address, "connect_ex"):
            return 101
        return real_connect_ex(self, address)

    def sendto(self, data, *args):  # type: ignore[no-untyped-def]
        address = args[-1] if args else None
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _check(address, "sendto"):
            raise OSError(101, f"Network is unreachable (closed-network guard: {address!r})")
        return real_sendto(self, data, *args)

    def getaddrinfo(host, port, *args, **kwargs):  # type: ignore[no-untyped-def]
        if not _is_loopback_host(host):
            _record("DENY", f"getaddrinfo {host}:{port}")
            raise socket.gaierror(
                socket.EAI_NONAME, f"Name resolution blocked (closed-network guard: {host!r})"
            )
        return real_getaddrinfo(host, port, *args, **kwargs)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.socket.sendto = sendto
    socket.getaddrinfo = getaddrinfo

    if _MODE == "enforce":
        _record("GUARD", f"enforce mode active (pid {os.getpid()})")
    else:
        _record("GUARD", f"audit mode active (pid {os.getpid()}) — nothing is blocked")


if _MODE != "off":
    _install()
