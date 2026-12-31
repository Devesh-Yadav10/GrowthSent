"""Local stdio MCP and CLI for a founder-selected local or hosted GrowthSent project."""
from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import json
import os
from pathlib import Path
import re
import secrets
import stat
import ssl
import sys
from typing import Any, Literal
from urllib.parse import urlsplit

from .installer import apply_install, plan_install, plan_remove, apply_remove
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


# Only these first-party hosts can receive a real dashboard-issued capability.
# The local HTTP(S) variant is for explicit developer workspaces and TLS tests.
_HOSTED = {"https://www.growthsent.com", "https://preview.growthsent.com"}
_PROJECT = re.compile(r"(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})")
def configure(args) -> Settings:
    from .service import _origin
    repo = Path(args.repo).expanduser().absolute()
    if not repo.is_dir() or repo != repo.resolve(strict=True) or repo==Path(repo.anchor):
        raise ValueError("Select one real project directory, not a symlink or filesystem root.")
    origin, sep, project_id = args.service_origin.partition("/p/")
    if origin in _HOSTED:
        if not sep:
            raise ValueError("Copy the full /p/<project-id> install URL from your GrowthSent dashboard.")
        service, port = origin, 443
    elif sep and origin.startswith("https://127.0.0.1:"):
        _,port=loopback_origin("http://"+origin.removeprefix("https://"))
        service=origin
    else:
        service, port = loopback_origin(origin)
    if sep:
        if not _PROJECT.fullmatch(project_id):
            raise ValueError("Use the exact project install URL from the dashboard.")
        service += "/p/" + project_id.replace("-","")
    app = _origin(args.app_origin)
    if app != args.app_origin or (origin in _HOSTED and not app.startswith("https://")):
        raise ValueError("Use the exact registered website origin, e.g. https://www.example.com (no trailing slash).")
    if origin == app:
        raise ValueError("Use separate origins for the founder site and GrowthSent inbox.")
    base = Path(args.data_home).expanduser().resolve()
    if base == repo or repo in base.parents:
        raise ValueError("Choose a data home outside the founder repository.")
    slug = hashlib.sha256(os.fsencode(repo)).hexdigest()[:24]
    folder = base / slug
    if folder.is_symlink():
        raise ValueError("The project data directory cannot be a symbolic link.")
    return Settings(repo, folder, service, app, port)


def _request(cfg, method, path, *, body=None, headers=None, limit=4096):
    """No requests to customer sites, redirects, proxies, cookies or inherited session."""
    u = urlsplit(cfg.service)
    if u.scheme=="https":
        if "https://"+u.netloc not in _HOSTED and u.hostname!="127.0.0.1":
            raise ValueError("Unknown GrowthSent service host.")
        conn=HTTPSConnection(u.hostname, cfg.port, timeout=10, context=ssl.create_default_context())
    else:
        if u.scheme!="http" or u.hostname!="127.0.0.1":
            raise ValueError("Only loopback can use HTTP.")
        conn=HTTPConnection("127.0.0.1",cfg.port,timeout=5)
    try:
        conn.request(method,path,body=body,headers={"Accept":"application/json","User-Agent":"GrowthSent-MCP/1",**(headers or {})})
        response=conn.getresponse()
        # Never forward capabilities to redirects; never expose raw response data.
        if 300<=response.status<400:
            raise ValueError("GrowthSent returned a redirect; use the dashboard's exact install URL.")
        if response.getheader("cf-mitigated","").lower()=="challenge":
            raise ValueError("The deployment returned a browser challenge instead of a machine API response.")
        data=response.read(limit+1)
        if len(data)>limit:raise ValueError("Unexpected oversized GrowthSent response; verify the project URL and service availability.")
        return response.status,data,{k.lower():v for k,v in response.getheaders()}
    except (ssl.SSLError,OSError,HTTPException):
        raise ValueError("Could not securely reach the configured GrowthSent service. No new edits made.") from None
    finally:
        conn.close()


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
    {"mode":"overlay_and_page", "label":"Overlay + full support page", "description":"Add a full-page link to the project’s verified custom support site or enabled GrowthSent-hosted page."},
]


def verified_support_origin(cfg: Settings, mode: Mode):
    if mode=="overlay" and "/p/" not in cfg.service:
        return None
    if mode not in {"overlay","overlay_and_page"} or "/p/" not in cfg.service:
        raise ValueError("The full support page requires a connected GrowthSent project.")
    from .service import _origin
    u = urlsplit(cfg.service)
    status, body, _ = _request(cfg,"GET",u.path+"/install-options")
    if status!=200: raise ValueError(f"Could not verify this GrowthSent project (HTTP {status}).")
    try: record=json.loads(body)
    except (UnicodeDecodeError,ValueError): raise ValueError("GrowthSent returned an invalid install configuration.") from None
    if not isinstance(record, dict) or record.get("project") != u.path[3:].replace("-", "") or record.get("app_origin") != cfg.app:
        raise ValueError("The connected project's website origin does not match this installation.")
    if mode=="overlay": return None
    page = record.get("support_origin")
    if page is None:
        expected=cfg.service+"/full/"
        if record.get("support_page_url")==expected:
            return expected
        raise ValueError("Full-page mode is not enabled for this project; use overlay only or configure a verified support page first.")
    if not isinstance(page, str) or _origin(page) != page or page in {cfg.app, f"{u.scheme}://{u.netloc}"}:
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
    if (cfg.service.split("/p/")[0] in _HOSTED) and raw:
        raise ValueError("For hosted installs, use the private approval file, not a token in the environment.")
    if path:
        if raw: raise ValueError("Choose only one local approval source.")
        item = Path(path).expanduser()
        resolved = item.resolve(strict=True)
        if not item.is_absolute() or item!=resolved or resolved == cfg.repo or cfg.repo in resolved.parents:
            raise ValueError("The approval file must be outside the founder repository.")
        fd = os.open(item, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK",0))
        with os.fdopen(fd,"rb") as f:
            info=os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>128 or info.st_mode & 0o077 or (hasattr(os,"geteuid") and info.st_uid!=os.geteuid()):
                raise ValueError("Only the current user may read the approval file (mode 0600).")
            raw=f.read(128).decode("ascii").strip()
    if not raw or not re.fullmatch(r"[A-Za-z0-9_-]{43}",raw):
        raise ValueError("Review the mode and fingerprint in the signed-in dashboard and supply its one-use install approval.")
    project_id = urlsplit(cfg.service).path[3:].replace("-","")
    status,body,_ = _request(cfg,"POST","/api/workspace/install-check/"+project_id,
                     body=json.dumps({"mode":mode,"fingerprint":fingerprint,"app_origin":cfg.app,"support_origin":page}),
                     headers={"Content-Type":"application/json","Authorization":"Bearer "+raw},limit=1024)
    try: accepted = status==200 and json.loads(body)=={"approved":True}
    except (ValueError,UnicodeDecodeError): accepted=False
    if not accepted:
        raise ValueError("A fresh owner approval for this exact plan is required.")


def save_grant(cfg):
    """Human-only input; no secret in shell history, config, chat or tool results."""
    import getpass
    if not sys.stdin.isatty() or not sys.stderr.isatty():
        raise ValueError("Run save-grant in your own interactive terminal.")
    name=os.environ.get("GROWTHSENT_INSTALL_GRANT_FILE")
    if not name or os.environ.get("GROWTHSENT_INSTALL_GRANT"):
        raise ValueError("Set only GROWTHSENT_INSTALL_GRANT_FILE to a private absolute path.")
    path=Path(name).expanduser()
    if not path.is_absolute() or path!=path.resolve() or path==cfg.repo or cfg.repo in path.parents:
        raise ValueError("Choose a private absolute grant file outside the repository.")
    path.parent.mkdir(mode=0o700, parents=True,exist_ok=True)
    st=path.parent.stat()
    if st.st_uid!=os.geteuid() or st.st_mode & 0o022:
        raise ValueError("Choose a directory owned by you and not writable by others.")
    from .installer import _directory
    with _directory(path.parent) as parent:
        raw=getpass.getpass("One-use GrowthSent approval (hidden): ").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{43}",raw):raise ValueError("Not a valid install grant.")
        temp=".growthsent-approval-"+secrets.token_hex(12)
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=parent)
        try:
            with os.fdopen(fd,"w",encoding="ascii") as f:
                f.write(raw+"\n"); f.flush(); os.fsync(f.fileno())
            try: old=os.stat(path.name,dir_fd=parent,follow_symlinks=False)
            except FileNotFoundError: old=None
            if old is not None and (not stat.S_ISREG(old.st_mode) or old.st_uid!=os.geteuid() or old.st_nlink!=1 or old.st_mode&0o077):
                raise ValueError("Existing grant file must be private, unlinked and owned by you.")
            if old is not None:
                with os.fdopen(os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW,dir_fd=parent),"rb") as prev:
                    if old.st_size>128 or not re.fullmatch(rb"(?:[A-Za-z0-9_-]{43})?\s*",prev.read(129)):
                        raise ValueError("Refusing to overwrite a non-grant file.")
            os.replace(temp,path.name,src_dir_fd=parent,dst_dir_fd=parent)
        finally:
            try: os.unlink(temp,dir_fd=parent)
            except FileNotFoundError:pass
    return {"status":"private_grant_saved","note":"Ask the coding agent to apply the already-reviewed exact plan."}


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


def verify_install(cfg, mode):
    """Verify source and actual connected assets, not customer-site deployment/rendering."""
    plan=choose_plan(cfg,mode)
    result={"source_matches":not plan["changed"],"target":plan["target"],"asset_checks":{},
            "deployed_site_verified":False,"note":"Source checks do not prove the founder site was rebuilt or CSP permits it. Open the actual site for the final check."}
    path=urlsplit(cfg.service).path
    checks=[("embed.js","javascript",128*1024),("widget","text/html",256*1024)]
    if mode=="overlay_and_page" and plan.get("support_origin")==cfg.service+"/full/":
        checks.append(("full/","text/html",256*1024))
    for suffix,kind,limit in checks:
        try:
            status,content,headers=_request(cfg,"GET",path+"/"+suffix,limit=limit)
        except ValueError as exc:
            result["asset_checks"][suffix]=False
            result.setdefault("asset_errors",{})[suffix]=str(exc)
            continue
        ok=status==200 and kind in headers.get("content-type","").lower() and bool(content)
        if suffix=="embed.js" and b"launcher.css" in content:
            checks.append(("launcher.css","text/css",128*1024))
        if suffix=="widget":
            policy=headers.get("content-security-policy","")
            ok=ok and any(part.strip().split()==["frame-ancestors",cfg.app] for part in policy.split(";"))
        result["asset_checks"][suffix]=bool(ok)
    result["ready_for_site_test"]=result["source_matches"] and all(result["asset_checks"].values())
    return result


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
            "or ask for credentials or grant text. The owner signs in to the configured dashboard and saves a one-use grant privately. Verify after applying; do not claim the website was deployed."
        ),
    )

    @mcp.tool(structured_output=True, annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def scan_project() -> dict[str, Any]:
        """Read bounded route metadata and propose relevant support spaces."""
        return scan(cfg.repo)

    @mcp.tool(structured_output=True, annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=True))
    def plan_widget_install(mode: Mode | None = None) -> dict[str, Any]:
        """Show the patch and revision fingerprint without writing the selected repo."""
        return choose_plan(cfg, mode)

    @mcp.tool(structured_output=True, annotations=ToolAnnotations(readOnlyHint=False, idempotentHint=True, openWorldHint=True))
    def apply_widget_install(expected_fingerprint: str, mode: Mode, confirmed: bool) -> dict[str, Any]:
        """Apply the explicitly approved exact plan, and prepare the corresponding local inbox."""
        if not allow_apply:
            raise ValueError("Write access is disabled. The operator must opt in with --allow-apply.")
        if confirmed is not True:
            raise ValueError("The founder must confirm the exact reviewed installation.")
        return authorised_apply(cfg, expected_fingerprint, mode)

    @mcp.tool(structured_output=True, annotations=ToolAnnotations(readOnlyHint=True, openWorldHint=False))
    def local_inbox_status() -> dict[str, Any]:
        """Show the configured project and local or hosted inbox URL, without secrets."""
        return overview(cfg)

    @mcp.tool(structured_output=True,annotations=ToolAnnotations(readOnlyHint=True,openWorldHint=True))
    def verify_widget_install(mode: Mode) -> dict[str,Any]:
        """Verify the checked-out install and reachable widget assets, not a live website render."""
        return verify_install(cfg,mode)

    @mcp.tool(structured_output=True,annotations=ToolAnnotations(readOnlyHint=True,openWorldHint=False))
    def plan_widget_removal() -> dict[str,Any]:
        """Preview removing only this project's exact generated embed, without contacting any service."""
        return plan_remove(cfg.repo,cfg.service)

    @mcp.tool(structured_output=True,annotations=ToolAnnotations(readOnlyHint=False,idempotentHint=True,openWorldHint=False))
    def remove_widget_install(expected_fingerprint:str,confirmed:bool) -> dict[str,Any]:
        """After explicit local operator approval, remove the exact reviewed tag, never the inbox."""
        if not allow_apply or confirmed is not True:raise ValueError("Enable --allow-apply and confirm this exact removal.")
        return apply_remove(cfg.repo,cfg.service,expected_fingerprint)

    mcp.run(transport="stdio")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--repo", required=True, help="The one founder repo you authorize.")
    p.add_argument("--data-home", default="~/.growthsent", help="Private local data outside the repo.")
    p.add_argument("--app-origin", default="http://127.0.0.1:3000")
    p.add_argument("--service-origin", default="http://127.0.0.1:8011")
    commands = p.add_subparsers(dest="command", required=True)
    for name in ("scan", "prepare", "serve", "owner-token","save-grant","plan-remove"):
        commands.add_parser(name)
    commands.add_parser("plan").add_argument("--mode", choices=["overlay","overlay_and_page"])
    apply = commands.add_parser("apply")
    apply.add_argument("fingerprint")
    apply.add_argument("--mode", choices=["overlay","overlay_and_page"], required=True)
    apply.add_argument("--confirm", action="store_true", required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--mode", choices=["overlay","overlay_and_page"],required=True)
    verify.add_argument("--check", action="store_true",
                        help="Exit 1 unless ready_for_site_test is true. Does not verify real-site delivery.")
    remove=commands.add_parser("remove");remove.add_argument("fingerprint");remove.add_argument("--confirm",action="store_true",required=True)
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
            if "/p/" in cfg.service: raise ValueError("Connected projects do not use local owner tokens.")
            if not sys.stdout.isatty():
                raise ValueError("Read your owner token from a local interactive terminal, not a coding-agent tool or pipeline.")
            print(owner_key(cfg,create=False))
        else:
            result = (
                save_grant(cfg) if args.command=="save-grant" else
                plan_remove(cfg.repo,cfg.service) if args.command=="plan-remove" else
                apply_remove(cfg.repo,cfg.service,args.fingerprint) if args.command=="remove" else
                verify_install(cfg,args.mode) if args.command=="verify" else
                scan(cfg.repo) if args.command == "scan" else
                choose_plan(cfg,args.mode) if args.command == "plan" else
                initialize(cfg) if args.command == "prepare" else authorised_apply(cfg,args.fingerprint,args.mode)
            )
            print(json.dumps(result,indent=2,ensure_ascii=False))
            if args.command == "verify" and args.check and not result["ready_for_site_test"]:
                return 1
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"GrowthSent: {exc}",file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

