"""Run the connected GrowthSent workspace on a local test machine."""
from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
from .recovery import lease
import getpass
from pathlib import Path
import sys
from urllib.parse import urlsplit

from fastapi import FastAPI
from starlette.responses import JSONResponse
from .storage import StorageUnavailable, readiness
from starlette.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from relaydesk.main import Boundary
from relaydesk.security import RateLimiter
from .catalog import Catalog
from .api import router
from .mail_api import router as mail_router
from .mail_store import MailStore
from .embed import ProjectEmbed, StandaloneSupport

ASSETS = Path(__file__).resolve().parent.parent / "dashboard"
CSP = (b"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; "
       b"connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


class WorkspaceHeaders:
    def __init__(self, app, dashboard_csp=CSP):
        self.app = app
        self.dashboard_csp = dashboard_csp
        self.api = Boundary(app, CSP)
        self.mail_api = Boundary(app, CSP, max_body=2 * 1024 * 1024)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path == "/p" or path.startswith("/p/"):
            return await self.app(scope, receive, send)
        if path.startswith("/api/workspace/"):
            parts = path.split("/")
            if len(parts) >= 6 and parts[3] == "projects" and parts[5] == "mail":
                return await self.mail_api(scope, receive, send)
            return await self.api(scope, receive, send)

        async def protect(message):
            if message["type"] == "http.response.start":
                message["headers"] = list(message.get("headers", [])) + [
                    (b"content-security-policy", self.dashboard_csp), (b"cache-control", b"no-store"),
                    (b"referrer-policy", b"no-referrer"), (b"x-content-type-options", b"nosniff"),
                    (b"x-frame-options", b"DENY"),
                ]
            await send(message)

        return await self.app(scope, receive, protect)


def create_app(*, data_dir=None, base_origin="http://127.0.0.1:8011", mongo_storage=None, public_https=False, hosted_support_page=False):
    if mongo_storage is not None and data_dir is not None:
        raise ValueError("Choose one storage backend explicitly.")
    origin = urlsplit(base_origin)
    if public_https:
        from .clerk_auth import _origin
        if mongo_storage is None or origin.scheme != "https" or origin.port or _origin(base_origin) != base_origin:
            raise ValueError("Public HTTPS requires native MongoDB and a canonical HTTPS host.")
    elif origin.scheme != "http" or origin.hostname != "127.0.0.1" or not origin.port or base_origin != f"http://127.0.0.1:{origin.port}":
        raise ValueError("A canonical loopback origin with port is required.")
    @asynccontextmanager
    async def lifespan(app):
        if mongo_storage is not None:
            try:
                yield
            finally:
                mongo_storage.close()
        else:
            with lease(data_dir):
                yield
    app = FastAPI(lifespan=lifespan, title="GrowthSent workspace", docs_url=None, redoc_url=None, openapi_url=None)
    if mongo_storage is None:
        app.state.catalog = Catalog(Path(data_dir))
        app.state.mail_store = MailStore(app.state.catalog.data_dir)
    else:
        from .mongo_storage import MongoCatalog
        from .mongo_mail import MongoMailStore
        app.state.catalog = MongoCatalog(mongo_storage)
        app.state.mail_store = MongoMailStore(mongo_storage)
    app.state.catalog.hosted_support_base = base_origin if public_https or hosted_support_page else None
    app.state.search_mode = mongo_storage.search_mode if mongo_storage is not None else "local"
    from .aws_free import configured_provider
    from .aws_free_api import router as aws_free_router
    app.state.aws_free = configured_provider()
    app.state.mail_enabled = True
    app.state.base_origin = base_origin
    from .clerk_auth import configure_founder_auth
    configure_founder_auth(app)
    if public_https and (app.state.clerk_auth is None or base_origin not in app.state.clerk_auth.parties):
        raise ValueError("Public HTTPS requires issuer-verified Clerk authentication and exact dashboard origin.")
    app.state.secure_cookie = public_https
    app.state.login_limit = RateLimiter(limit=10, window=60)
    auth = app.state.clerk_auth
    dashboard_csp = CSP
    if auth and auth.publishable_key:
        # Enable scripts only from the configured first-party Clerk FAPI.
        issuer=auth.issuer.encode("ascii")
        dashboard_csp=CSP.replace(b"script-src 'self';", b"script-src 'self' "+issuer+b";").replace(
            b"connect-src 'self';",b"connect-src 'self' "+issuer+b";")
    app.add_middleware(WorkspaceHeaders,dashboard_csp=dashboard_csp)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=[origin.hostname] if public_https else ["127.0.0.1", "localhost"])
    app.include_router(router)
    app.include_router(mail_router)
    app.include_router(aws_free_router)
    if mongo_storage is not None:
        from pymongo.errors import PyMongoError
        from .atlas_search import AtlasSearchUnavailable
        @app.exception_handler(AtlasSearchUnavailable)
        async def search_unavailable(request, exc):
            return JSONResponse({"detail":"Search is temporarily unavailable. You can still browse your inbox."},status_code=503)
        @app.exception_handler(PyMongoError)
        async def mongo_unavailable(request, exc):
            return JSONResponse({"detail":"Workspace storage unavailable."},status_code=503)

    @app.get("/api/workspace/capabilities")
    def capabilities():
        return {"support":True,"mail":app.state.mail_enabled,"external_delivery":False,
                "mail_transport":"local_only","storage":"mongodb" if mongo_storage is not None else "sqlite",
                "search": app.state.search_mode, "aws_setup": app.state.aws_free is not None}
    if app.state.mail_enabled:
        from .mail_usage import router as mail_usage_router
        from .mail_search import router as mail_search_router
        app.include_router(mail_usage_router)
        app.include_router(mail_search_router)
        from .mail_productivity_api import configure_productivity
        configure_productivity(app, mongo_storage=mongo_storage)

    app.mount("/p", ProjectEmbed(app.state.catalog))

    @app.exception_handler(StorageUnavailable)
    async def unavailable(request, exc):
        return JSONResponse({"detail":"Workspace storage unavailable."},status_code=503)

    @app.get("/healthz")
    def health():
        if mongo_storage is not None:
            mongo_storage.readiness()
        else:
            readiness(app.state.catalog.data_dir)
        return {"status": "ok"}

    app.mount("/", StaticFiles(directory=ASSETS, html=True), name="dashboard")
    return app


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--data", type=Path, default=Path.home() / ".growthsent-workspace")
    commands = p.add_subparsers(dest="command", required=True)
    founder = commands.add_parser("add-founder")
    founder.add_argument("email")
    verify = commands.add_parser("verify-test-mail-domain", help="Trust a synthetic .test mail domain on this computer only; does not verify live DNS.")
    verify.add_argument("project_id")
    verify.add_argument("domain")
    verify.add_argument("observed_txt")
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8011)
    bind = commands.add_parser("bind-support-page", help="Operator: bind an already verified support origin.")
    bind.add_argument("project_id")
    bind.add_argument("origin")
    support = commands.add_parser("serve-support-page")
    support.add_argument("project_id")
    support.add_argument("--port", type=int, default=8013)
    args = p.parse_args(argv)
    try:
        with lease(args.data):
            if args.command == "add-founder":
                if not sys.stdin.isatty():
                    raise ValueError("Use an interactive terminal to enter the founder password.")
                password = getpass.getpass("Founder password (12+ characters): ")
                if getpass.getpass("Confirm password: ") != password:
                    raise ValueError("Passwords do not match.")
                user = Catalog(args.data).add_user(args.email, password)
                print("Founder account created:", user["email"])
            elif args.command == "verify-test-mail-domain":
                domain = args.domain.strip().lower()
                if not domain.endswith(".test") or not Catalog(args.data).public_project(args.project_id):
                    raise ValueError("This local-only verifier accepts an existing project and a reserved .test domain.")
                MailStore(args.data).verify_domain(args.project_id, domain, args.observed_txt)
                print("Verified local test fixture:", domain)
            elif args.command == "bind-support-page":
                print(Catalog(args.data).register_support_page(args.project_id, args.origin))
            elif args.command == "serve-support-page":
                import uvicorn
                public = StandaloneSupport(Catalog(args.data), args.project_id)
                if public.origin.startswith("http:") and urlsplit(public.origin).port != args.port:
                    raise ValueError("The loopback listener must match the registered port.")
                with lease(args.data):
                    uvicorn.run(public, host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False)
            else:
                import uvicorn
                uvicorn.run(create_app(data_dir=args.data, base_origin=f"http://127.0.0.1:{args.port}"),
                            host="127.0.0.1", port=args.port, access_log=False, proxy_headers=False)
        return 0
    except (KeyError, OSError, ValueError, RuntimeError) as exc:
        print(f"GrowthSent: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
