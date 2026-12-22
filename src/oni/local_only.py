"""Loopback-only guard for endpoints that expose full tool I/O or screen contents.

The backend can listen on a tailnet interface (iPhone access), so a client IP check alone is not
enough behind a local reverse proxy such as Tailscale Serve: the Host header must be loopback too.
Carried over from v1's ``local_only.py``.
"""

from __future__ import annotations

import re
import socket
from urllib.parse import urlparse

from fastapi import Depends, HTTPException, Request

from oni.config import LOOPBACK_HOSTS


def _host_only(value: str) -> str:
    value = value.strip()
    if value.startswith("["):  # [::1]:8765
        return value.split("]")[0] + "]"
    return value.split(":")[0]


def require_local_client(request: Request) -> None:
    """FastAPI dependency: 403 unless both the peer address and the Host header are loopback."""
    peer = request.client.host if request.client else ""
    host = _host_only(request.headers.get("host", ""))
    if peer not in LOOPBACK_HOSTS or host not in LOOPBACK_HOSTS:
        raise HTTPException(status_code=403, detail="this endpoint is loopback-only")


LOCAL = [Depends(require_local_client)]  # what a route that must stay on this Mac passes as ``dependencies``


# Pages that may use the API from another origin: the Tauri app and the dashboard's dev server. Not every page on this Mac: a
# command of Oni's can serve one, and Mohit may open it.
OTHER_ORIGINS = re.compile(r"^(http://(localhost|127\.0\.0\.1):5173|tauri://localhost|https?://tauri\.localhost)$")


def _is_this_mac(address: str) -> bool:
    """Is this one of this computer's own addresses? Only such an address can be bound."""
    if not address:  # would mean every address
        return False
    try:
        with socket.socket(socket.AF_INET6 if ":" in address else socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.bind((address, 0))
            return True
    except (OSError, ValueError):
        return False


def require_mohits_click(request: Request) -> None:
    """FastAPI dependency for whatever changes something: 403 for a request that a strange page made in Mohit's browser, and
    for one that a program on this Mac sent the long way round, over the network or through Tailscale's proxy. His phone comes
    from another machine and his Mac comes straight to loopback."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    origin = request.headers.get("origin")
    if origin and not OTHER_ORIGINS.match(origin) and urlparse(origin).netloc != request.headers.get("host", ""):
        raise HTTPException(status_code=403, detail="this page may not use Oni")
    peer = request.client.host if request.client else ""
    if peer not in LOOPBACK_HOSTS and _is_this_mac(peer):
        raise HTTPException(status_code=403, detail="on this Mac, use Oni at 127.0.0.1")
