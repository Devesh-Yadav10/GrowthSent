"""Public embed surfaces in front of a project's unmodified GrowthSent desk.

This module opens no sockets. The caller chooses the service bind address.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import os
from pathlib import Path
import re

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Mount, Route

from relaydesk.main import create_app

_ASSETS = Path(__file__).resolve().parent
_ORIGIN = re.compile(
    r"(https?)://(\[[0-9a-fA-F:]+\]|[a-zA-Z0-9.-]+)(?::([0-9]{1,5}))?", re.ASCII
)
_DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_SCRIPTS = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.IGNORECASE | re.DOTALL)
_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


def _origin(value: str) -> str:
    """Return one unambiguous browser origin for the frame-ancestors directive."""
    msg = ("GROWTHSENT_ALLOWED_ORIGIN must be one exact origin, e.g. "
           "https://example.com or http://localhost:5173 (no path).")
    match = _ORIGIN.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise ValueError(msg)
    scheme, host, port = match.groups()
    host = host.lower()
    loopback = host == "localhost"
    if host.startswith("["):
        try:
            ip6 = ipaddress.IPv6Address(host[1:-1])
        except ValueError:
            raise ValueError(msg) from None
        host = f"[{ip6.compressed}]"
        loopback = ip6.is_loopback
    else:
        try:
            ip4 = ipaddress.IPv4Address(host)
        except ValueError:
            labels = host.split(".")
            # Browsers interpret numeric-ending hosts as IPv4 literals. Accept only
            # canonical dotted-decimal IPs via ipaddress above, not shorthand.
            if (len(host) > 253 or any(not _DNS_LABEL.fullmatch(x) for x in labels)
                    or re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]*)", labels[-1])):
                raise ValueError(msg) from None
        else:
            loopback = ip4.is_loopback
    if scheme == "http" and not loopback:
        raise ValueError("Use HTTPS for non-loopback GROWTHSENT_ALLOWED_ORIGIN values.")
    if port:
        number = int(port)
        if not 1 <= number <= 65535 or str(number) != port:
            raise ValueError(msg)
        if number != (443 if scheme == "https" else 80):
            host += ":" + port
    return f"{scheme}://{host}"


def _widget_policy(html: str, origin: str) -> str:
    # These are exact build-owned script texts, not request input; browser CSP
    # hashes cover their whitespace as well. The returned HTML uses the same text.
    scripts = [text for attrs, text in _SCRIPTS.findall(html)
               if not re.search(r"\bsrc\s*=", attrs, re.IGNORECASE)]
    hashes = ["'sha256-" + base64.b64encode(hashlib.sha256(s.encode()).digest()).decode()
              + "'" for s in scripts]
    return "; ".join([
        "default-src 'none'", "base-uri 'none'", f"frame-ancestors {origin}",
        "form-action 'self'", "connect-src 'self'", "img-src 'self' data:",
        "style-src 'self' 'unsafe-inline'", "script-src " + " ".join(["'self'", *hashes]),
    ])


def create_service(*, db_path: str | Path, owner_token: str, allowed_origin: str) -> Starlette:
    origin = _origin(allowed_origin)
    if not os.fspath(db_path).strip():
        raise ValueError("Set GROWTHSENT_DB to this project's private database path.")
    js = (_ASSETS / "embed.js").read_bytes()
    css = (_ASSETS / "launcher.css").read_bytes()
    html = (_ASSETS / "widget.html").read_text(encoding="utf-8")
    policy = _widget_policy(html, origin)
    # The original factory validates the owner token, then creates the database
    # and its parent directory. It remains the sole owner of its API boundaries.
    desk = create_app(db_path=db_path, owner_token=owner_token)

    async def embed_js(_request: Request) -> Response:
        return Response(js, media_type="text/javascript", headers={
            **_HEADERS, "Cross-Origin-Resource-Policy": "cross-origin",
        })

    async def launcher_css(_request: Request) -> Response:
        return Response(css, media_type="text/css", headers={**_HEADERS, "Cross-Origin-Resource-Policy":"cross-origin"})

    async def widget(_request: Request) -> Response:
        return Response(html, media_type="text/html", headers={
            **_HEADERS, "Content-Security-Policy": policy,
        })

    return Starlette(routes=[
        Route("/embed.js", endpoint=embed_js, methods=["GET"]),
        Route("/launcher.css", endpoint=launcher_css, methods=["GET"]),
        Route("/widget", endpoint=widget, methods=["GET"]),
        Mount("/", app=desk),
    ])


def factory() -> Starlette:
    """Uvicorn --factory target; no implicit mailbox, token or trusted origin."""
    def required(name: str) -> str:
        value = os.environ.get(name)
        if value is None or not value.strip():
            raise ValueError(f"Set {name} for this GrowthSent project.")
        return value

    return create_service(
        db_path=Path(required("GROWTHSENT_DB")).expanduser(),
        owner_token=required("GROWTHSENT_OWNER_TOKEN"),
        allowed_origin=required("GROWTHSENT_ALLOWED_ORIGIN"),
    )
