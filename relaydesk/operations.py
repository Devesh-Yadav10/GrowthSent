"""Durable, mailbox-local operation receipts and time-limited guest credentials."""
from datetime import datetime, timedelta

import hashlib
import json
import math
import re
import time

from fastapi import HTTPException

GUEST_TTL = 30 * 24 * 3600
HANDOFF_TTL = 60
VERIFIER = re.compile(r"[A-Za-z0-9_-]{43,96}")
SCHEMA = """
CREATE TABLE IF NOT EXISTS guest_access (
 thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
 digest TEXT NOT NULL, expires_at INTEGER NOT NULL,
 audience TEXT NOT NULL DEFAULT '', PRIMARY KEY(thread_id,digest)
);
CREATE TABLE IF NOT EXISTS operation_receipts (
 scope TEXT NOT NULL, operation TEXT NOT NULL, payload_hash TEXT NOT NULL,
 thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
 PRIMARY KEY(scope,operation)
);
CREATE TABLE IF NOT EXISTS guest_handoffs (
 digest TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
 issuer TEXT NOT NULL, audience TEXT NOT NULL, expires_at INTEGER NOT NULL
);
"""

# Pilot admission bounds apply across visitor origins, credentials, workers and restarts.
# The opening message counts; founder replies, notes and imported mail do not.
DAILY_VISITOR_THREADS = 200
VISITOR_MESSAGES_PER_THREAD = 100

def intake_window(stamp):
    """Existing UTC ISO-8601 timestamps sort lexically within these date bounds."""
    moment = datetime.fromisoformat(stamp)
    tomorrow = (moment + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return moment.date().isoformat(), tomorrow.date().isoformat(), max(1, math.ceil((tomorrow - moment).total_seconds()))

def intake_quota_exceeded(retry_after):
    return HTTPException(429, "This project has reached its daily support request limit. Try again after midnight UTC.",
                         headers={"Retry-After": str(retry_after)})

def reply_quota_exceeded():
    return HTTPException(429, "This conversation has reached its visitor message limit. You can still read replies.")

def now():
    return int(time.time())

def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(',',':')).encode()).hexdigest()

def operation_key(request):
    values = request.headers.getlist("idempotency-key")
    if not values:
        return None
    if len(values) != 1 or not re.fullmatch(r"[A-Za-z0-9_-]{16,128}", values[0]):
        raise HTTPException(422, "Provide one valid operation key")
    return values[0]

def intake_credential(request, key):
    from .security import make_token
    if not key:
        return make_token()
    values = request.headers.getlist("x-growthsent-recovery")
    if len(values) != 1 or not VERIFIER.fullmatch(values[0]):
        raise HTTPException(422, "A separate random recovery credential is required")
    # Domain-separated by operation and mailbox. Public operation IDs alone never
    # reproduce a visitor capability. Clients generate a fresh 256-bit secret.
    return fingerprint(["visitor-intake-v1", getattr(request.app.state,"project_id","local"), key, values[0]])

def receipt(db, scope, key, payload):
    if not key:
        return None
    row = db.execute("SELECT payload_hash, thread_id FROM operation_receipts WHERE scope=? AND operation=?", (scope,key)).fetchone()
    if row and row["payload_hash"] != fingerprint(payload):
        raise HTTPException(409, "This operation was already used with different content")
    return row["thread_id"] if row else None

def remember(db, scope, key, payload, thread_id):
    if key:
        db.execute("INSERT INTO operation_receipts VALUES(?,?,?,?)", (scope,key,fingerprint(payload),thread_id))

def guest(db, thread_id, digest, audience=""):
    return db.execute("SELECT expires_at FROM guest_access WHERE thread_id=? AND digest=? AND audience=? AND expires_at>?",(thread_id,digest,audience,now())).fetchone()

def revoke(store, thread_id):
    if hasattr(store, "revoke_guest"):
        return store.revoke_guest(thread_id)
    with store._transaction(write=True) as db:
        if not db.execute("SELECT 1 FROM threads WHERE id=?", (thread_id,)).fetchone():
            return None
        db.execute("DELETE FROM guest_access WHERE thread_id=?", (thread_id,))
        db.execute("DELETE FROM guest_handoffs WHERE thread_id=?", (thread_id,))
        return {"revoked":True}

def mint(store, thread_id, issuer, audience):
    if hasattr(store, "mint_handoff"):
        return store.mint_handoff(thread_id, issuer, audience)
    from .security import make_token, token_hash
    raw=make_token()
    with store._transaction(write=True) as db:
        if not guest(db,thread_id,issuer):
            return None
        db.execute("DELETE FROM guest_handoffs WHERE expires_at<=?",(now(),))
        db.execute("INSERT INTO guest_handoffs VALUES(?,?,?,?,?)",(token_hash(raw),thread_id,issuer,audience,now()+HANDOFF_TTL))
    return raw

def redeem(store, thread_id, code, audience):
    if hasattr(store, "redeem_handoff"):
        return store.redeem_handoff(thread_id, code, audience)
    from .security import make_token, token_hash
    with store._transaction(write=True) as db:
        query="WHERE thread_id=? AND digest=? AND audience=? AND expires_at>?"
        args=(thread_id,token_hash(code),audience,now())
        row=db.execute("SELECT issuer FROM guest_handoffs "+query,args).fetchone()
        if not row: return None
        source = guest(db,thread_id,row["issuer"])
        if not source: return None
        db.execute("DELETE FROM guest_handoffs "+query,args)
        raw=make_token()
        db.execute("INSERT INTO guest_access VALUES(?,?,?,?)", (thread_id,token_hash(raw),min(source["expires_at"],now()+3600),audience))
        return raw
