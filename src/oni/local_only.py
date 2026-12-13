"""Loopback-only guard for endpoints that expose full tool I/O or screen contents.

The backend can listen on a tailnet interface (iPhone access), so a client IP check alone is not
enough behind a local reverse proxy such as Tailscale Serve: the Host header must be loopback too.
Carried over from v1's ``local_only.py``.
"""

from __future__ import annotations

from fastapi import HTTPException, Request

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
