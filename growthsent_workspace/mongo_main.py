"""Run the loopback-only, Atlas-backed workspace (mail uses offline transport only)."""
import argparse
import getpass
import os
import sys

from pymongo.errors import PyMongoError
from .mongo_storage import MongoStorage, MongoCatalog
from .main import create_app
from .embed import StandaloneSupport


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="command",required=True)
    sub.add_parser("init",help="Provision a new, empty database; refuses existing data.")
    sub.add_parser("upgrade-mail",help="Extend a stopped, backed-up v1 workspace without deleting data.")
    smtp=sub.add_parser("serve-local-smtp",help="Listen on IPv4 loopback only; no public route.")
    smtp.add_argument("--port",type=int,default=8025)
    capture=sub.add_parser("capture-one",help="Capture at most one queued message to an explicitly private local directory.")
    capture.add_argument("--directory",required=True)
    sub.add_parser("check",help="Verify connectivity and initialized schema.")
    verify=sub.add_parser("verify-test-mail-domain",help="Trust a reserved .test fixture only; not DNS proof.")
    verify.add_argument("project_id");verify.add_argument("domain");verify.add_argument("observed_txt")
    founder=sub.add_parser("add-founder")
    founder.add_argument("email")
    serve=sub.add_parser("serve")
    serve.add_argument("--port",type=int,default=8011)
    bind=sub.add_parser("bind-support-page")
    bind.add_argument("project_id")
    bind.add_argument("origin")
    support=sub.add_parser("serve-support-page")
    support.add_argument("project_id")
    support.add_argument("--port",type=int,default=8013)
    sub.add_parser("search-plan",help="Print exact proposed Atlas Search definitions; no database connection.")
    sub.add_parser("search-status",help="Check the three Atlas Search indexes without changes.")
    create_search=sub.add_parser("create-search-indexes",help="Create missing reviewed indexes only.")
    create_search.add_argument("--confirm",action="store_true",required=True)
    args=p.parse_args(argv)
    if args.command=="search-plan":
        import json
        from .atlas_search import index_plan
        print(json.dumps(index_plan(),indent=2))
        return 0
    storage=None
    try:
        storage=MongoStorage(os.environ.get("GROWTHSENT_MONGODB_URI"),
            os.environ.get("GROWTHSENT_MONGODB_DB","GrowthSent"),require_initialized=args.command not in ("init","upgrade-mail"))
        catalog=MongoCatalog(storage)
        if args.command=="init":
            storage.initialize()
            print("MongoDB support and mail schema initialized.")
        elif args.command=="upgrade-mail":
            storage.upgrade_mail()
            print("MongoDB v2 support and mail schema ready.")
        elif args.command in ("search-status","create-search-indexes"):
            import json
            from .atlas_search import inspect_indexes, create_missing_indexes
            states = (create_missing_indexes(storage.db) if args.command=="create-search-indexes"
                      else inspect_indexes(storage.db))
            print(json.dumps(states,indent=2))
        elif args.command=="capture-one":
            import os as osfile,stat
            from pathlib import Path
            from .mongo_mail import MongoMailStore
            from .mail_outbound import drain_one,LocalSpool
            directory=Path(args.directory)
            if not directory.is_absolute() or directory.is_symlink():
                raise ValueError("Use a private absolute directory.")
            directory.mkdir(mode=0o700,parents=True,exist_ok=True)
            st=directory.stat()
            if not directory.is_dir() or st.st_uid!=osfile.getuid() or stat.S_IMODE(st.st_mode)&0o077:
                raise ValueError("Use an owned directory private to this user.")
            row=drain_one(MongoMailStore(storage),LocalSpool(directory))
            print("Local capture: "+(row["status"] if row else "nothing due"))
        elif args.command=="serve-local-smtp":
            import asyncio
            from .mongo_mail import MongoMailStore
            from .mail_inbound import start_listener
            async def serve_local():
                server=await start_listener(MongoMailStore(storage),port=args.port)
                async with server:await server.serve_forever()
            asyncio.run(serve_local())
        elif args.command=="verify-test-mail-domain":
            from .mongo_mail import MongoMailStore
            domain=args.domain.strip().lower()
            if not domain.endswith(".test") or not catalog.public_project(args.project_id):
                raise ValueError("Requires an existing project and a synthetic .test fixture")
            MongoMailStore(storage).verify_domain(args.project_id,domain,args.observed_txt)
            print("Verified local test fixture:",domain)
        elif args.command=="check":
            storage.readiness()
            print("MongoDB support and mail database ready.")
        elif args.command=="add-founder":
            if not sys.stdin.isatty():raise ValueError("Use an interactive terminal to enter the founder password.")
            pw=getpass.getpass("Founder password: ")
            if pw!=getpass.getpass("Confirm password: "):raise ValueError("Passwords do not match.")
            catalog.add_user(args.email,pw)
            print("Founder created.")
        elif args.command=="bind-support-page":
            print(catalog.register_support_page(args.project_id,args.origin))
        elif args.command=="serve-support-page":
            import uvicorn
            from urllib.parse import urlsplit
            app=StandaloneSupport(catalog,args.project_id)
            if app.origin.startswith("http:") and urlsplit(app.origin).port!=args.port:
                raise ValueError("The loopback listener must match the registered port.")
            uvicorn.run(app,host="127.0.0.1",port=args.port,access_log=False,proxy_headers=False)
        else:
            import uvicorn
            uvicorn.run(create_app(mongo_storage=storage,base_origin=f"http://127.0.0.1:{args.port}"),
                        host="127.0.0.1",port=args.port,access_log=False,proxy_headers=False)
        return 0
    except (PyMongoError,RuntimeError,ValueError,KeyError):
        # Driver errors can include URI hosts or configuration, avoid echoing.
        print("GrowthSent: Mongo operation failed. Check connection, permissions and schema.",file=sys.stderr)
        return 1
    finally:
        if storage is not None:storage.close()


if __name__=="__main__":
    raise SystemExit(main())
