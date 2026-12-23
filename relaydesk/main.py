"""GrowthSent support desk app factory. Run it on loopback for this MVP."""

import base64
import hashlib
import os
from pathlib import Path
import re

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse

from . import owner, public
from .security import RateLimiter
from .store import Store

MAX_BODY = 24 * 1024
DEMO = Path(__file__).with_name("demo.html")


class Boundary:
    """Bound request bodies before JSON parsing; add non-cacheable response defaults."""
    def __init__(self, app, demo_csp, max_body=MAX_BODY):
        self.app = app
        self.demo_csp = demo_csp
        self.max_body = max_body

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def secure_send(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + [
                    (b"cache-control", b"no-store"),
                    (b"x-content-type-options", b"nosniff"),
                    (b"referrer-policy", b"no-referrer"),
                    (b"x-frame-options", b"DENY"),
                    (b"content-security-policy", self.demo_csp),
                ]
            await send(message)

        if scope["method"] not in ("POST", "PATCH", "PUT"):
            return await self.app(scope, receive, secure_send)

        # This prototype only accepts small JSON messages, never file uploads.
        headers = dict(scope.get("headers", []))
        content_type = headers.get(b"content-type", b"").split(b";", 1)[0].strip().lower()
        if content_type != b"application/json":
            return await JSONResponse({"detail": "Expected application/json."}, 415)(scope, receive, secure_send)
        chunks, n = [], 0
        while True:
            event = await receive()
            if event["type"] == "http.disconnect":
                return
            chunk = event.get("body", b"")
            n += len(chunk)
            if n > self.max_body:
                return await JSONResponse({"detail": "Request body too large."}, 413)(scope, receive, secure_send)
            if chunk:
                chunks.append(chunk)
            if not event.get("more_body"):
                break
        body = b"".join(chunks)
        served = False

        async def replay():
            nonlocal served
            if served:
                return await receive()
            served = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, secure_send)


def create_app(*, db_path, owner_token: str) -> FastAPI:
    if not isinstance(owner_token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{32,192}", owner_token):
        raise ValueError("Set a random, URL-safe GROWTHSENT_OWNER_TOKEN (32–192 characters).")
    app = FastAPI(title="GrowthSent Support Desk", version="0.1.0", docs_url=None, redoc_url=None)
    app.state.owner_token = owner_token
    app.state.store = Store(str(db_path))
    app.state.public_limit = RateLimiter(limit=12, window=60)
    app.state.visitor_limit = RateLimiter(limit=90, window=60)
    demo = DEMO.read_text(encoding="utf-8") if DEMO.is_file() else "<h1>GrowthSent API</h1>"
    hashes = " ".join(
        "'sha256-" + base64.b64encode(hashlib.sha256(block.encode()).digest()).decode() + "'"
        for block in re.findall(r"<script(?:\s[^>]*)?>(.*?)</script>", demo, re.DOTALL | re.IGNORECASE)
    )
    csp = (
        "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; "
        "connect-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' " + hashes
    )
    app.add_middleware(Boundary, demo_csp=csp.encode("ascii"))

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request: Request, _exc: RequestValidationError):
        # Don't echo untrusted input (including contact details or request text).
        return JSONResponse({"detail": "Invalid or missing request fields."}, status_code=422)

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def demo_page():
        return HTMLResponse(demo)

    app.include_router(public.router)
    app.include_router(owner.router)
    return app


def factory() -> FastAPI:
    path = Path(os.environ.get("GROWTHSENT_DB", "data/growthsent.sqlite3")).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    return create_app(db_path=path, owner_token=os.environ.get("GROWTHSENT_OWNER_TOKEN", ""))

