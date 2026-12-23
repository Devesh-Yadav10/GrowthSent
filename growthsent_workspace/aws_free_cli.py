"""Private operator CLI. No automatic provisioning, AWS sender or billable resources."""
import argparse
import json
import os
from pathlib import Path
import sys

from .aws_free import AWSConfig,AWSFree,budget_plan

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    commands=p.add_subparsers(dest="command",required=True)
    commands.add_parser("doctor",help="Check expected IAM role and SES regional readiness.")
    commands.add_parser("budget-status",help="Read the named monitoring-only budget.")
    for cmd in ("budget-plan","budget-create"):
        b=commands.add_parser(cmd,help="Account-wide gross-cost alerts, no actions or reports.")
        b.add_argument("--amount",required=True);b.add_argument("--email",required=True)
        if cmd=="budget-create":b.add_argument("--confirm-account-wide",action="store_true",required=True)
    d=commands.add_parser("domain-status");d.add_argument("domain")
    prep=commands.add_parser("prepare-domain",help="Create missing SES identity for a freshly verified project domain; no DNS changes or send.")
    prep.add_argument("project");prep.add_argument("domain")
    prep.add_argument("--confirm",action="store_true",required=True)
    # Explicitly select the initialized Mongo app DB, or an existing local workspace.
    store=prep.add_mutually_exclusive_group(required=True)
    store.add_argument("--mongo",action="store_true");store.add_argument("--data",type=Path)
    validation=commands.add_parser("validate-policy",help="Basic no-charge IAM policy validation, not custom checks.")
    validation.add_argument("file",type=Path)
    a=p.parse_args(argv)
    storage=None
    try:
        if a.command=="budget-plan":result=budget_plan(a.amount,a.email)
        else:
            # Explicit CLI invocation, separate from disabled public web runtime.
            aws=AWSFree(AWSConfig.from_env())
            if a.command=="doctor":result=aws.doctor()
            elif a.command=="domain-status":result=aws.domain_status(a.domain)
            elif a.command=="budget-status":result=aws.budget_status()
            elif a.command=="budget-create":result=aws.create_budget(a.amount,a.email)
            elif a.command=="validate-policy":
                if a.file.stat().st_size>100_000:raise ValueError("Policy too large")
                data=a.file.read_text();json.loads(data)
                result=aws.validate_policy(data)
            else:
                if a.mongo:
                    from .mongo_storage import MongoStorage,MongoCatalog
                    from .mongo_mail import MongoMailStore
                    storage=MongoStorage(os.environ.get("GROWTHSENT_MONGODB_URI"),os.environ.get("GROWTHSENT_MONGODB_DB","GrowthSent"))
                    catalog=MongoCatalog(storage);mail=MongoMailStore(storage)
                else:
                    from .catalog import Catalog
                    from .mail_store import MailStore
                    catalog=Catalog(a.data);mail=MailStore(a.data)
                if not catalog.public_project(a.project):raise ValueError("Project not found")
                result=aws.prepare_domain(mail,a.project,a.domain)
        print(json.dumps(result,indent=2,default=str));return 0
    except Exception:
        print("AWS preparation failed. Check the configured role, account, region, permissions, and project ownership.",file=sys.stderr)
        return 1
    finally:
        if storage is not None:storage.close()

if __name__=="__main__":
    raise SystemExit(main())
