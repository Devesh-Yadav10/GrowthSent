"""Project-scoped public widget, mounted at /p. No founder routes or session state."""
from __future__ import annotations

from functools import lru_cache
import re
from html import escape
from urllib.parse import parse_qs, urlsplit

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from relaydesk import operations as op
from fastapi.exceptions import RequestValidationError
from starlette._utils import get_route_path
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from growthsent_mcp.service import _ASSETS, _HEADERS, _origin, _widget_policy
from relaydesk.main import Boundary
from relaydesk.public import router as public_router, _visitor_digest, _limited
from relaydesk.security import RateLimiter


_PROJECT = re.compile(r"/([0-9a-f]{32}|[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})(/.*)")
_REQUEST = re.compile(r"/api/requests(?:/([0-9a-f]{32})(/replies|/handoff|/redeem)?)?")
_DENY = "default-src 'none'; base-uri 'none'; frame-ancestors 'none'"
_DENY_HEADERS = {**_HEADERS, "Content-Security-Policy": _DENY, "X-Frame-Options": "DENY"}


class HandoffCode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    code: str = Field(min_length=16,max_length=128,pattern=r"^[A-Za-z0-9_-]+$")

class HandoffTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: str = Field(min_length=1,max_length=300)

class ProjectEmbed:
    """Serve five explicit visitor operations. Re-read the frame origin after edits."""

    def __init__(self, catalog, full_page=False, fixed_binding=None):
        self.fixed_binding = fixed_binding
        self.catalog = catalog
        self.full_page = full_page
        self.js = (_ASSETS / "embed.js").read_bytes()
        self.html = (_ASSETS / "widget.html").read_text(encoding="utf-8")
        # Process-wide budgets persist even if an old mailbox app leaves the cache.
        self.create_limit = RateLimiter(limit=12, window=60)
        self.read_limit = RateLimiter(limit=90, window=60)
        self._project_app = lru_cache(maxsize=64)(self._make_app)

    def _make_app(self, project_id):
        # Never mutate a shared app's state.store during requests. Each immutable
        # binding uses its own already-provisioned project and the visitor router only.
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None,
                      redirect_slashes=False)
        app.state.store = self.catalog.thread_store(project_id)
        app.state.project_id = project_id
        def audience(binding):
            return op.fingerprint([project_id, *binding])
        app.state.guest_audience = lambda: audience(self.fixed_binding) if self.fixed_binding else ""

        if self.full_page:
            @app.post("/api/requests/{thread_id}/redeem")
            def redeem(thread_id: str, payload: HandoffCode, request: Request):
                _limited(request, app.state.public_limit)
                binding = self.catalog.support_binding(project_id)
                if self.fixed_binding and binding == self.fixed_binding:
                    raw = op.redeem(app.state.store, thread_id, payload.code, audience(binding))
                    if raw: return {"access_token":raw}
                raise HTTPException(404, "Handoff expired or unavailable")
        else:
            @app.post("/api/requests/{thread_id}/handoff")
            def handoff(thread_id: str, payload: HandoffTarget, request: Request):
                _limited(request, app.state.public_limit)
                binding = self.catalog.support_binding(project_id)
                # Reject stale widget pages after the destination changes.
                if binding and binding[0]==payload.origin:
                    raw = op.mint(app.state.store, thread_id, _visitor_digest(request), audience(binding))
                    if raw: return {"code":raw, "origin":binding[0], "expires_in":op.HANDOFF_TTL}
                raise HTTPException(404, "Support page or conversation unavailable")

        app.state.public_limit = self.create_limit
        app.state.visitor_limit = self.read_limit
        app.add_middleware(Boundary, demo_csp=_DENY.encode("ascii"))

        from .storage import StorageUnavailable
        @app.exception_handler(StorageUnavailable)
        async def unavailable(request, exc):
            return JSONResponse({"detail":"Workspace storage unavailable."},status_code=503,headers=_DENY_HEADERS)

        if hasattr(self.catalog, "storage"):
            from pymongo.errors import PyMongoError
            app.add_exception_handler(PyMongoError, unavailable)

        @app.exception_handler(RequestValidationError)
        async def invalid(_request, _exc):
            return JSONResponse({"detail": "Invalid or missing request fields."}, status_code=422)

        app.include_router(public_router)
        return app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "websocket":
            return await send({"type": "websocket.close", "code": 1008})
        if scope["type"] != "http":
            return
        miss = JSONResponse({"detail": "Not found."}, status_code=404, headers=_DENY_HEADERS)
        match = _PROJECT.fullmatch(get_route_path(scope))
        if not match:
            return await miss(scope, receive, send)
        project_id, path = match.groups()
        project_id = project_id.replace("-", "")  # canonical catalog ID, never a file path
        asset = path in ("/embed.js", "/widget", "/install-options")
        api = _REQUEST.fullmatch(path)
        if not asset and not api:
            return await miss(scope, receive, send)
        method = "GET" if asset or (api[1] and not api[2]) else "POST"
        if scope["method"] != method:
            return await JSONResponse({"detail": "Method not allowed."}, status_code=405,
                                      headers={**_DENY_HEADERS, "Allow": method})(scope, receive, send)
        try:
            project = await run_in_threadpool(self.catalog.public_project, project_id)
        except Exception as exc:
            from .storage import StorageUnavailable
            if isinstance(exc, StorageUnavailable) or (hasattr(self.catalog, "storage") and isinstance(exc, __import__("pymongo.errors", fromlist=["PyMongoError"]).PyMongoError)):
                return await JSONResponse({"detail":"Workspace storage unavailable."},status_code=503,headers=_DENY_HEADERS)(scope,receive,send)
            raise
        if project is None:
            return await miss(scope, receive, send)
        if asset:
            if path == "/install-options":
                page = await run_in_threadpool(self.catalog.support_page, project_id)
                return await JSONResponse({"project": project_id, "app_origin": project["origin"],
                                           "support_origin": page}, headers=_DENY_HEADERS)(scope, receive, send)
            if path == "/embed.js":
                response = Response(self.js, media_type="text/javascript", headers={
                    **_HEADERS, "Cross-Origin-Resource-Policy": "cross-origin",
                })
            else:
                qs = parse_qs(scope.get("query_string", b"").decode("ascii", "replace"), max_num_fields=64) if len(scope.get("query_string", b"")) < 2048 and scope.get("query_string", b"").count(b"&") < 64 else {}
                page = await run_in_threadpool(self.catalog.support_page, project_id) if (
                    not self.full_page and qs.get("mode") == ["overlay_and_page"]) else None
                markup = self.html.replace('<main>', '<main data-expand-origin="' +
                                           escape((page or ""), quote=True) + '">', 1)
                allowed = "'none'" if self.full_page else _origin(project["origin"])
                response = Response(markup, media_type="text/html", headers={
                    **_HEADERS, "Content-Security-Policy": _widget_policy(markup, allowed),
                })
            return await response(scope, receive, send)
        app = await run_in_threadpool(self._project_app, project_id)
        # Internal dispatch only: no redirects, CORS, cookies or owner API access.
        child = {**scope, "root_path": "", "app_root_path": "", "path": path,
                 "raw_path": path.encode("ascii"),
                 "headers": [(k, v) for k, v in scope.get("headers", []) if k.lower() != b"cookie"]}
        return await app(child, receive, send)


class StandaloneSupport:
    """Separate listener exposes this project's visitor page and three scoped operations."""
    def __init__(self, catalog, project_id):
        self.catalog, self.project_id = catalog, project_id
        self.binding = catalog.support_binding(project_id)
        self.origin = self.binding[0] if self.binding else None
        if not self.origin:
            raise ValueError("Configure this project's verified support origin first.")
        self.embed = ProjectEmbed(catalog, full_page=True, fixed_binding=self.binding)
        self.host = urlsplit(self.origin).netloc

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                event = await receive()
                await send({"type": event["type"] + ".complete"})
                if event["type"] == "lifespan.shutdown":
                    return
        if scope["type"] != "http":
            return await send({"type": "websocket.close", "code": 1008})
        path = scope["path"]
        host = [v for k,v in scope["headers"] if k == b"host"]
        binding = await run_in_threadpool(self.catalog.support_binding, self.project_id)
        if binding != self.binding or host != [self.host.encode("ascii")] or (path != "/" and not _REQUEST.fullmatch(path)):
            return await JSONResponse({"detail":"Not found."}, status_code=404, headers=_DENY_HEADERS)(scope,receive,send)
        mapped = f"/{self.project_id}" + ("/widget" if path == "/" else path)
        child = {**scope, "path": mapped, "raw_path": mapped.encode("ascii"), "root_path": "", "app_root_path": ""}
        return await self.embed(child, receive, send)
