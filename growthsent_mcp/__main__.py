"""Local stdio MCP and CLI. The operator selects the repo and local service."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
from typing import Any, Literal
from urllib.parse import urlsplit

from .installer import apply_install, plan_install
from .scanner import scan


@dataclass(frozen=True)
class Settings:
    repo: Path
    profile: Path
    service: str
    app: str
    port: int


def loopback_origin(value: str) -> tuple[str, int]:
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})", value)
    if not match or int(match[1]) > 65535:
        raise ValueError("Use an explicit local origin such as http://127.0.0.1:8011.")
    return value, int(match[1])


def configure(args) -> Settings:
    repo = Path(args.repo).expanduser().resolve(strict=True)
    if not repo.is_dir():
        raise ValueError("The selected repository must be a directory.")
    origin, sep, project_id = args.service_origin.partition("/p/")
    service, port = loopback_origin(origin)
    if sep:
        if not re.fullmatch(r"(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})",project_id):
            raise ValueError("Use the exact project install URL from the dashboard.")
        service += "/p/" + project_id
    app, _ = loopback_origin(args.app_origin)
    if origin == app:
        raise ValueError("Use different ports for the founder site and GrowthSent inbox.")
    base = Path(args.data_home).expanduser().resolve()
    if base == repo or repo in base.parents:
        raise ValueError("Choose a data home outside the founder repository.")
    slug = hashlib.sha256(os.fsencode(repo)).hexdigest()[:24]
    folder = base / slug
    if folder.is_symlink():
        raise ValueError("The project data directory cannot be a symbolic link.")
    return Settings(repo, folder, service, app, port)


def overview(cfg: Settings) -> dict:
    if "/p/" in cfg.service:
        return {"project": cfg.repo.name, "widget_base": cfg.service,
                "inbox_url": cfg.service.split("/p/",1)[0]+"/#project/"+cfg.service.split("/p/",1)[1]+"/inbox",
                "founder_site": cfg.app, "status": "unverified_project_target",
                "note": "A URL alone is not authorization. Connected writes verify the project and require a one-use owner approval."}
    return {
        "project": cfg.repo.name,
        "inbox_url": cfg.service + "/",
        "founder_site": cfg.app,
        "status": "local_profile_exists" if (cfg.profile/"inbox.sqlite3").is_file() else "not_initialized",
        "note": "One local inbox database per configured repository. No cloud or email is provisioned.",
    }


def owner_key(cfg: Settings, create: bool = True) -> str:
    key = cfg.profile/"owner-token"
    if cfg.profile.is_symlink() or key.is_symlink():
        raise ValueError("Project data and owner token paths must not be symbolic links.")
    if create:
        cfg.profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    flag = getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(key, os.O_RDONLY | flag)
    except FileNotFoundError:
        if not create:
            raise ValueError("No local inbox yet. Run prepare or serve first.") from None
        try:
            fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL | flag, 0o600)
        except FileExistsError:
            return owner_key(cfg, create=False)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            token = secrets.token_urlsafe(36)
            f.write(token + "\n")
        return token
    with os.fdopen(fd,"r",encoding="utf-8") as f:
        st = os.fstat(f.fileno())
        if os.name == "posix" and st.st_mode & 0o077:
            raise ValueError("Restrict the local owner-token file to its owner before using it.")
        token = f.read(193).strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{32,192}", token):
        raise ValueError("The local owner-token file is invalid.")
    return token


def local_app(cfg: Settings):
    if "/p/" in cfg.service:
        raise ValueError("Run the connected dashboard via growthsent_workspace.main serve.")
    from .service import create_service

    file = cfg.profile/"inbox.sqlite3"
    if any(Path(str(file)+suffix).is_symlink() for suffix in ("", "-shm", "-wal", "-journal")):
        raise ValueError("SQLite project files must not be symbolic links.")
    return create_service(db_path=file, owner_token=owner_key(cfg), allowed_origin=cfg.app)


def initialize(cfg: Settings) -> dict:
    if "/p/" in cfg.service:
        return overview(cfg)
    local_app(cfg)
    return overview(cfg) | {
        "next": "Start the local service with the same options and the serve command; get your token locally with owner-token.",
    }


Mode = Literal["overlay", "overlay_and_page"]
CHOICES = [
    {"mode":"overlay", "label":"Overlay only", "description":"Open support on top of the app from its small button."},
    {"mode":"overlay_and_page", "label":"Overlay + full support page", "description":"Keep the overlay and add a link to the registered qa subdomain."},
]


def verified_support_origin(cfg: Settings, mode: Mode):
    if mode=="overlay" and "/p/" not in cfg.service:
        return None
    if mode not in {"overlay","overlay_and_page"} or "/p/" not in cfg.service:
        raise ValueError("The full support page requires a connected GrowthSent project.")
    from .service import _origin
    # The configured service is an explicitly pinned loopback port and project ID.
    # Use a direct request, bounded response and no redirects or proxy discovery.
    u = urlsplit(cfg.service)
    conn = HTTPConnection("127.0.0.1", cfg.port, timeout=3)
    try:
        conn.request("GET", u.path + "/install-options", headers={"Accept":"application/json"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Could not confirm the connected project's support page.")
        body = response.read(4097)
        if len(body) > 4096: raise ValueError("Support page configuration is invalid.")
        record = json.loads(body)
    except (OSError, ValueError) as exc:
        raise ValueError("Could not verify this project at the configured local workspace.") from exc
    finally:
        conn.close()
    if not isinstance(record, dict) or record.get("project") != u.path[3:].replace("-", "") or record.get("app_origin") != cfg.app:
        raise ValueError("The connected project's website origin does not match this installation.")
    if mode=="overlay": return None
    page = record.get("support_origin")
    if not isinstance(page, str) or _origin(page) != page or page in {cfg.app, f"http://127.0.0.1:{cfg.port}"}:
        raise ValueError("Bind a separate verified support-page origin to the project first.")
    return page


def choose_plan(cfg: Settings, mode: Mode | None):
    if mode is None:
        return {"status":"choice_required", "question":"Do you want the in-app support overlay only, or also a full support page?",
                "options":CHOICES, "next":"Ask the founder and wait for their selection before calling plan_widget_install again."}
    page = verified_support_origin(cfg, mode)
    inbox=overview(cfg)
    if "/p/" in cfg.service: inbox["status"]="verified_project_target"
    return plan_install(cfg.repo,cfg.service,mode,page) | {"inbox":inbox}


def consume_approval(cfg, fingerprint, mode, page):
    raw = os.environ.get("GROWTHSENT_INSTALL_GRANT")
    path = os.environ.get("GROWTHSENT_INSTALL_GRANT_FILE")
    if path:
        if raw: raise ValueError("Choose only one local approval source.")
        item = Path(path).expanduser()
        resolved = item.resolve(strict=True)
        if not item.is_absolute() or resolved == cfg.repo or cfg.repo in resolved.parents or item.is_symlink():
            raise ValueError("The approval file must be outside the founder repository.")
        fd = os.open(item, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK",0))
        with os.fdopen(fd,"rb") as f:
            info=os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or (hasattr(os,"geteuid") and info.st_uid!=os.geteuid()):
                raise ValueError("Only the current user may read the approval file (mode 0600).")
            raw=f.read(128).decode("ascii").strip()
    if not raw or not re.fullmatch(r"[A-Za-z0-9_-]{43}",raw):
        raise ValueError("Review the mode and fingerprint in the signed-in dashboard and supply its one-use install approval.")
    project_id = urlsplit(cfg.service).path[3:].replace("-","")
    conn = HTTPConnection("127.0.0.1", cfg.port, timeout=3)
    try:
        conn.request("POST","/api/workspace/install-check/"+project_id,
                     body=json.dumps({"mode":mode,"fingerprint":fingerprint,"app_origin":cfg.app,"support_origin":page}),
                     headers={"Content-Type":"application/json","Authorization":"Bearer "+raw})
        response=conn.getresponse()
        if response.status!=200 or json.loads(response.read(1025))!={"approved":True}:
            raise ValueError("A fresh owner approval for this exact plan is required.")
    except OSError:
        raise ValueError("The workspace could not confirm owner approval.") from None
    finally:
        conn.close()


def authorised_apply(cfg: Settings, fingerprint: str, mode: Mode) -> dict:
    if not isinstance(fingerprint, str) or not fingerprint:
        raise ValueError("Provide the fingerprint from the reviewed plan.")
    # Do not write any file before checking the reviewed plan.
    page = verified_support_origin(cfg, mode)
    current = plan_install(cfg.repo, cfg.service, mode, page)
    if current["fingerprint"] != fingerprint:
        raise ValueError("The reviewed plan is stale. Run plan again.")
    # Prepare the inbox before changing the reviewed project file.
    if "/p/" in cfg.service and current["changed"]:
        consume_approval(cfg, fingerprint, mode, page)
    inbox = initialize(cfg)
    if "/p/" in cfg.service: inbox["status"] = "verified_project_target"
    result = apply_install(cfg.repo, cfg.service, fingerprint, mode, page)
    return result | {"inbox": inbox}


def run_mcp(cfg: Settings, allow_apply: bool):
    from mcp.server.fastmcp import FastMCP
    from mcp.types import ToolAnnotations

    mcp = FastMCP(
        "GrowthSent",
        instructions=(
            "Only the operator-selected local repository is in scope. Use scan_project and "
            "plan_widget_install without a mode first. Ask the founder to choose overlay-only or "
            "overlay plus a full support page; never infer the choice. Then show the routes, spaces, and the proposed "
            "file diff. Call apply_widget_install with its fingerprint only after the founder "
            "approves that exact plan. Never run a deploy, alter DNS, transmit repository code, "
            "or ask for owner credentials. The inbox is local; start it with the documented serve command."
        ),
    )

    @mcp.tool(structured_output=True, annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def scan_project() -> dict[str, Any]:
        """Read bounded route metadata and propose relevant support spaces."""
        return scan(cfg.repo)

    @mcp.tool(structured_output=True, annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def plan_widget_install(mode: Mode | None = None) -> dict[str, Any]:
        """Show the patch and revision fingerprint without writing the selected repo."""
        return choose_plan(cfg, mode)

    @mcp.tool(structured_output=True, annotations=ToolAnnotations(readOnlyHint=False, idempotentHint=True, openWorldHint=False))
    def apply_widget_install(expected_fingerprint: str, mode: Mode, confirmed: bool) -> dict[str, Any]:
        """Apply the explicitly approved exact plan, and prepare the corresponding local inbox."""
        if not allow_apply:
            raise ValueError("Write access is disabled. The operator must opt in with --allow-apply.")
        if confirmed is not True:
            raise ValueError("The founder must confirm the exact reviewed installation.")
        return authorised_apply(cfg, expected_fingerprint, mode)

    @mcp.tool(structured_output=True, annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def local_inbox_status() -> dict[str, Any]:
        """Show the per-repository local inbox URL and setup status, without secrets."""
        return overview(cfg)

    mcp.run(transport="stdio")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True, help="The one founder repo you authorize.")
    p.add_argument("--data-home", default="~/.growthsent", help="Private local data outside the repo.")
    p.add_argument("--app-origin", default="http://127.0.0.1:3000")
    p.add_argument("--service-origin", default="http://127.0.0.1:8011")
    commands = p.add_subparsers(dest="command", required=True)
    for name in ("scan", "prepare", "serve", "owner-token"):
        commands.add_parser(name)
    commands.add_parser("plan").add_argument("--mode", choices=["overlay","overlay_and_page"])
    apply = commands.add_parser("apply")
    apply.add_argument("fingerprint")
    apply.add_argument("--mode", choices=["overlay","overlay_and_page"], required=True)
    apply.add_argument("--confirm", action="store_true", required=True)
    commands.add_parser("mcp").add_argument("--allow-apply", action="store_true")
    args = p.parse_args(argv)
    try:
        cfg = configure(args)
        if args.command == "mcp":
            run_mcp(cfg,args.allow_apply)
        elif args.command == "serve":
            import uvicorn
            uvicorn.run(local_app(cfg), host="127.0.0.1", port=cfg.port, proxy_headers=False, access_log=False)
        elif args.command == "owner-token":
            if not sys.stdout.isatty():
                raise ValueError("Read your owner token from a local interactive terminal, not a coding-agent tool or pipeline.")
            print(owner_key(cfg,create=False))
        else:
            result = (
                scan(cfg.repo) if args.command == "scan" else
                choose_plan(cfg,args.mode) if args.command == "plan" else
                initialize(cfg) if args.command == "prepare" else authorised_apply(cfg,args.fingerprint,args.mode)
            )
            print(json.dumps(result,indent=2,ensure_ascii=False))
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"GrowthSent: {exc}",file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

