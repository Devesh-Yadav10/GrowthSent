"""One-shot lease renewal. Operators may schedule this; no background task is installed."""
from __future__ import annotations

import argparse
import os
import sys
import time
from .mail_dns import NativeDNS, observe


def refresh_due(store,project,resolver_factory=NativeDNS,clock=time.time,limit=50):
    """Only renew previously DNS-verified rows due within 12h, never a fresh claim."""
    due=sorted((r for r in store.list_domains(project) if not r["domain"].endswith(".test") and r.get("verified_until") and r["verified_until"]<=int(clock())+43200),key=lambda r:r["verified_until"])
    totals={"checked":0,"verified":0,"unavailable":0,"lost":0,"deferred":max(0,len(due)-limit)}
    for row in due[:limit]:
        state,_=observe(store,project,row,resolver_factory())
        totals["checked"]+=1
        totals["lost" if state in ("not_found","mismatch") else state]+=1
    return totals


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--project",required=True,help="Existing project ID")
    src=p.add_mutually_exclusive_group(required=True)
    src.add_argument("--data",help="Existing local SQLite workspace")
    src.add_argument("--mongo",action="store_true",help="Use explicitly configured existing Mongo workspace")
    p.add_argument("--limit",type=int,default=50)
    args=p.parse_args(argv)
    if not 1<=args.limit<=500: p.error("limit must be between 1 and 500")
    storage=None
    try:
        if args.mongo:
            from .mongo_storage import MongoStorage, MongoCatalog
            from .mongo_mail import MongoMailStore
            storage=MongoStorage(os.environ.get("GROWTHSENT_MONGODB_URI"),os.environ.get("GROWTHSENT_MONGODB_DB","GrowthSent"))
            catalog=MongoCatalog(storage); store=MongoMailStore(storage)
        else:
            from .mail_store import MailStore
            from .catalog import Catalog
            from .recovery import lease
            from contextlib import ExitStack
            with ExitStack() as stack:
                stack.enter_context(lease(args.data))
                catalog=Catalog(args.data); store=MailStore(args.data)
                # Require actual project; do not reveal account details or DNS challenge.
                if not catalog.public_project(args.project): raise ValueError()
                result=refresh_due(store,args.project,limit=args.limit)
                print(" ".join(f"{k}={v}" for k,v in result.items()))
                return int(bool(result["lost"] or result["unavailable"] or result["deferred"]))
        if not catalog.public_project(args.project): raise ValueError()
        result=refresh_due(store,args.project,limit=args.limit)
        print(" ".join(f"{k}={v}" for k,v in result.items()))
        return int(bool(result["lost"] or result["unavailable"] or result["deferred"]))
    except Exception:
        print("DNS renewal did not complete. Check the workspace and resolver configuration.",file=sys.stderr)
        return 1
    finally:
        if storage is not None: storage.close()

if __name__=="__main__": raise SystemExit(main())
