#!/usr/bin/env python3
"""Demonstrate the complete synthetic local mail loop using existing local daemons.

Requires one local dev founder, the workspace HTTP server, and SMTP receiver
sharing --data. This command creates local demo rows and dispatches due jobs
in that directory. Use a dedicated disposable data directory.
"""
import argparse
import getpass
from pathlib import Path
import subprocess
import sys
import uuid

import httpx


def demo(data, founder, password, http_port=8011, smtp_port=8025):
    origin = f"http://127.0.0.1:{http_port}"
    suffix = uuid.uuid4().hex[:12]
    root = Path(__file__).resolve().parents[1]
    with httpx.Client(base_url=origin, headers={"Origin":origin}, timeout=15,
                      trust_env=False, follow_redirects=False) as client:
        def read(route, **kwargs):
            r = client.get(route, **kwargs)
            r.raise_for_status()
            return r.json()

        def post(route, obj):
            r = client.post(route, json=obj)
            r.raise_for_status()
            return r.json()

        w = "/api/workspace"
        post(w + "/login", {"email": founder, "password": password})
        pid = post(w + "/projects", {"name": f"Mail demo {suffix}"})["project"]["id"]
        mail = f"{w}/projects/{pid}/mail"
        domain = f"demo-{suffix}.test"
        d = post(mail + "/domains", {"domain":domain})["domain"]
        subprocess.run([sys.executable, "-m", "growthsent_workspace.main", "--data", str(data),
                        "verify-test-mail-domain", pid, domain, d["txt_value"]], cwd=root, check=True)
        a, b = "billing@" + domain, "support@" + domain
        for addr in [a, b]:
            post(mail + "/mailboxes", {"address":addr})
        # Synchronous one-pass dispatch to this same machine's incoming SMTP listener.
        def send(obj):
            job = post(mail + "/send", obj)["delivery"]
            subprocess.run([sys.executable, "-m", "growthsent_workspace.mail_outbound",
                            "--data-dir", str(data), "--smtp-port", str(smtp_port),
                            "--limit", "20"], cwd=root, check=True)
            status = read(mail + "/outbox/" + job["id"])["delivery"]
            if status["status"] != "sent":
                raise RuntimeError(f"Expected sent, got {status['status']}; check both local services and paths")
            return read(mail + "/messages/" + status["sent_item"])["message"]

        sent = send({"from_address":a, "to":[b], "subject":"Local invoice question",
                     "body":"Can you check this synthetic invoice?", "idempotency_key":"first"})
        inbound = read(mail+"/messages", params={"folder":"inbox","mailbox":b})["messages"]
        assert len(inbound)==1 and inbound[0]["message_id"]==sent["message_id"]
        received = inbound[0]
        ticket = post(mail + "/messages/" + received["id"] + "/ticket", {"space":"bugs"})
        same = post(mail + "/messages/" + received["id"] + "/ticket", {"space":"bugs"})
        assert ticket["created"] and not same["created"] and ticket["thread"]["id"]==same["thread"]["id"]
        sent_reply = send({"from_address":b, "to":[a], "subject":"Re: Local invoice question",
                           "body":"Checked. This reply stayed on this computer.",
                           "idempotency_key":"reply", "reply_to_id":received["id"]})
        replies = read(mail+"/messages", params={"folder":"inbox","mailbox":a})["messages"]
        assert len(replies)==1 and replies[0]["in_reply_to"]==sent["message_id"]
        assert replies[0]["thread_id"]==sent["thread_id"]
        assert sent_reply["thread_id"]==received["thread_id"]
        post(w + "/logout", {})
        print(f"PASS: local mail delivered both ways; matching threads and support ticket. Project: {pid}")
        return pid


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--founder", required=True)
    p.add_argument("--data", type=Path, required=True)
    p.add_argument("--http-port", type=int, default=8011)
    p.add_argument("--smtp-port", type=int, default=8025)
    args=p.parse_args()
    demo(args.data.expanduser().resolve(), args.founder, getpass.getpass("Local demo founder password: "),
         args.http_port, args.smtp_port)
