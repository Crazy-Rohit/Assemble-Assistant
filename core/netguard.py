"""Zero-cloud-leak guard: blocks every non-loopback network connection made through Python sockets.

offline mode: always blocked. hybrid mode: blocked unless inside `with allow_online(reason)`.
Covers socket.connect/connect_ex/sendto and DNS (getaddrinfo), hence urllib/requests/http.client.
Limit: a child process (e.g. curl) is a separate process and is NOT covered - Phase 1 spawns none.
"""
from __future__ import annotations

import contextlib
import ipaddress
import socket

_state = {"mode": "offline", "online_depth": 0, "installed": False}
_orig = {}


class NetworkBlocked(OSError):
    pass


def _is_local(host) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", "ignore")
    if host in (None, "", "localhost"):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False  # any other hostname would need DNS -> not local


def _check(host) -> None:
    if _is_local(host):
        return
    if _state["mode"] == "hybrid" and _state["online_depth"] > 0:
        return
    raise NetworkBlocked(f"Avengers netguard: blocked connection to {host!r} (mode={_state['mode']})")


def _addr_host(address):
    return address[0] if isinstance(address, tuple) and address else None  # AF_UNIX str -> local


def install(mode: str = "offline") -> None:
    if mode not in ("offline", "hybrid"):
        raise ValueError("mode must be offline or hybrid")
    _state["mode"] = mode
    if _state["installed"]:
        return
    S = socket.socket
    _orig.update(connect=S.connect, connect_ex=S.connect_ex, sendto=S.sendto, getaddrinfo=socket.getaddrinfo)

    def connect(self, address):
        _check(_addr_host(address)); return _orig["connect"](self, address)

    def connect_ex(self, address):
        _check(_addr_host(address)); return _orig["connect_ex"](self, address)

    def sendto(self, data, *a):
        _check(_addr_host(a[-1])); return _orig["sendto"](self, data, *a)

    def getaddrinfo(host, *a, **k):
        _check(host); return _orig["getaddrinfo"](host, *a, **k)

    S.connect, S.connect_ex, S.sendto, socket.getaddrinfo = connect, connect_ex, sendto, getaddrinfo
    _state["installed"] = True


@contextlib.contextmanager
def allow_online(reason: str):
    """Hybrid-only, explicit, scoped. Offline mode can never go online."""
    if _state["mode"] != "hybrid":
        raise NetworkBlocked(f"offline mode: online access refused ({reason})")
    _state["online_depth"] += 1
    try:
        yield
    finally:
        _state["online_depth"] -= 1
