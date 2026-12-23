"""Durable project-owned mail submission and offline delivery worker.

No AWS client, live SMTP configuration, public listener or Internet transport.
The default transport writes a private RFC822 spool. Optional SMTP only talks
to IPv4 loopback and only accepts reserved test domains. "sent" means the
configured local transport accepted the message, NOT Internet delivery.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import smtplib
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import format_datetime
from pathlib import Path
from typing import Protocol
from uuid import uuid4

from . import mail_content_policy as content_policy


MAX_RECIPIENTS = 50
MAX_ATTACHMENT = 1_000_000
MAX_ATTACHMENT_TOTAL = 2_000_000
MAX_RAW = 4_000_000
MAX_DAILY_ENVELOPES = 200
MAX_PENDING_BYTES = 64 * 1024 * 1024
MAX_ATTEMPTS = 5
LEASE = 300
_ADDR_LOCAL = re.compile(r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~.-]{1,64}")
_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")
_MSGID = re.compile(r"<[^<>\s\x00-\x1f\x7f]{1,240}@[^<>\s\x00-\x1f\x7f]{1,240}>")
_TOKEN = re.compile(r"[a-zA-Z0-9!#$%&'+.^_`|~-]{1,64}")
_KEY = re.compile(r"[A-Za-z0-9._:+/-]{1,160}")
_SELECT = "id,status,message_id,transport,attempts,created,updated,available,last_error,sent_item"
_SCHEMA = """
CREATE TABLE IF NOT EXISTS gs_mail_outbox (
 id TEXT PRIMARY KEY, project TEXT NOT NULL, idem TEXT NOT NULL, fingerprint TEXT NOT NULL,
 mailbox TEXT NOT NULL, sender TEXT NOT NULL, metadata TEXT NOT NULL, raw BLOB,
 recipient_count INTEGER NOT NULL, message_id TEXT NOT NULL, status TEXT NOT NULL,
 transport TEXT, attempts INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL,
 updated INTEGER NOT NULL, available INTEGER NOT NULL, lease_end INTEGER NOT NULL DEFAULT 0,
 worker TEXT, last_error TEXT, sent_item TEXT, UNIQUE(project,idem)
);
CREATE INDEX IF NOT EXISTS gs_mail_due ON gs_mail_outbox(status,available);
CREATE INDEX IF NOT EXISTS gs_mail_quota ON gs_mail_outbox(project,created);
"""


class QuotaError(ValueError):
    pass


class ConflictError(ValueError):
    pass


class RetryLater(Exception):
    """Known not accepted and eligible for retry."""


class Rejected(Exception):
    """Known not accepted and not retryable."""


class Uncertain(Exception):
    """Acceptance unknown. No automatic resend."""


class Transport(Protocol):
    """Trusted worker plugin; never selected by an HTTP request.

    Return only after accepting the entire envelope; RetryLater must mean
    definitely not accepted, Rejected means permanent rejection, and all
    unknown outcomes are held instead of automatically resending.
    """
    name: str

    def deliver(self, row: sqlite3.Row, envelope: list[str]) -> None: ...


def _schema(store):
    with _db(store) as db:
        db.execute("SELECT 1 FROM gs_mail_outbox LIMIT 0")


@contextmanager
def _db(store):
    from .storage import checked
    db = checked(store.path, store.identity, timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def _address(value):
    if not isinstance(value, str) or not value.isascii() or len(value) > 254 or value.count("@") != 1:
        raise ValueError("Use plain ASCII mailbox addresses")
    local, domain = value.split("@")
    labels = domain.split(".")
    if (not _ADDR_LOCAL.fullmatch(local) or local.startswith(".") or local.endswith(".")
            or ".." in local or len(labels) < 2 or not all(_LABEL.fullmatch(x) for x in labels)):
        raise ValueError("Invalid mailbox address")
    # GrowthSent normalizes owned addresses case-insensitively; don't change
    # arbitrary recipients' local part before handing off their envelope.
    return local + "@" + domain.lower()


def _header(value, limit, name):
    if (not isinstance(value, str) or len(value) > limit
            or any(unicodedata.category(c) in {"Cc", "Cs"} for c in value)):
        raise ValueError("Invalid " + name)
    return value


def _parts(attachments):
    if not isinstance(attachments, (list, tuple)) or len(attachments) > 10:
        raise ValueError("Invalid attachments")
    total, out = 0, []
    for item in attachments:
        if not isinstance(item, dict):
            raise ValueError("Invalid attachment")
        filename = _header(item.get("filename"), 200, "attachment name")
        kind = item.get("content_type", "application/octet-stream")
        if (not filename or "/" in filename or "\\" in filename or filename in {".", ".."}
                or not isinstance(kind, str) or kind.count("/") != 1
                or not all(_TOKEN.fullmatch(x) for x in kind.split("/"))
                or kind.split("/")[0].lower() in {"message", "multipart"}):
            raise ValueError("Invalid attachment name or type")
        if content_policy.blocked(filename, kind):
            raise ValueError(content_policy.BLOCK_REASON)
        data = item.get("data")
        if not isinstance(data, bytes) or len(data) > MAX_ATTACHMENT:
            raise ValueError("Attachment too large or invalid")
        total += len(data)
        if total > MAX_ATTACHMENT_TOTAL:
            raise ValueError("Attachments too large")
        out.append((filename, kind.lower(), data))
    return out


def _groups(to, cc, bcc):
    if any(not isinstance(g, (list, tuple)) for g in (to, cc, bcc)):
        raise ValueError("Invalid recipient list")
    if not 1 <= sum(map(len, (to, cc, bcc))) <= MAX_RECIPIENTS:
        raise ValueError("Provide 1 to 50 recipients")
    seen, normalized = set(), []
    for group in (to, cc, bcc):
        this = []
        for addr in group:
            addr = _address(addr)
            if addr not in seen:
                seen.add(addr)
                this.append(addr)
        normalized.append(this)
    return normalized


def _refs(value):
    parts = value if isinstance(value, (list, tuple)) else str(value or "").split()
    return [s for s in parts if isinstance(s, str) and s.isascii() and len(s) < 250 and _MSGID.fullmatch(s)][-20:]


def _summary(row):
    return {key: row[key] for key in _SELECT.split(",")}


def submit(store, project_id, *, from_address, to, subject, body, idempotency_key,
           cc=(), bcc=(), attachments=(), reply_to_id=None):
    sender = _address(from_address).lower()
    owner = store.resolve(sender)
    if not owner or owner["project_id"] != project_id:
        raise PermissionError("Unverified or unauthorized sender")
    mailbox = owner["mailbox"]
    if not isinstance(idempotency_key, str) or not _KEY.fullmatch(idempotency_key):
        raise ValueError("Invalid idempotency key")
    if reply_to_id is not None:
        _header(reply_to_id, 160, "reply id")
    groups = _groups(to, cc, bcc)
    subject = _header(subject, 512, "subject")
    if not isinstance(body, str) or len(body) > 256_000 or len(body.encode("utf-8")) > 512_000 or "\x00" in body:
        raise ValueError("Invalid body")
    parts = _parts(attachments)
    fingerprint = hashlib.sha256(json.dumps([
        sender, groups, subject, body, reply_to_id,
        [(name, kind, hashlib.sha256(data).hexdigest()) for name, kind, data in parts]
    ], ensure_ascii=True, separators=(",", ":")).encode()).hexdigest()
    native=hasattr(store,"queue_add")
    if not native:_schema(store)
    # Idempotency wins over a later change to the parent message or quota.
    def existing(db):
        prior = db.execute("SELECT * FROM gs_mail_outbox WHERE project=? AND idem=?",
                           (project_id, idempotency_key)).fetchone()
        if prior:
            if prior["fingerprint"] != fingerprint:
                raise ConflictError("Different request for idempotency key")
            return _summary(prior)
    if native:
        prior=store.queue_existing(project_id,idempotency_key,fingerprint)
    else:
        with _db(store) as db:prior=existing(db)
    if prior:return prior
    refs, parent, thread = [], "", None
    if reply_to_id:
        orig = store.get_message(project_id, reply_to_id)
        if not orig or orig["mailbox"] != mailbox:
            raise KeyError("Reply message not found in this mailbox")
        thread = orig.get("thread_id")
        ids = _refs([orig.get("message_id")])
        if ids:
            parent = ids[0]
            refs = list(dict.fromkeys([*_refs(orig.get("references")), parent]))[-20:]
    qid = uuid4().hex
    msgid = "<" + qid + "@" + sender.rsplit("@", 1)[1] + ">"
    msg = EmailMessage(policy=policy.SMTP)
    msg["From"] = sender
    if groups[0]:
        msg["To"] = ", ".join(groups[0])
    elif not groups[1]:
        msg["To"] = "undisclosed-recipients:;"
    if groups[1]:
        msg["Cc"] = ", ".join(groups[1])
    msg["Subject"], msg["Message-ID"] = subject, msgid
    msg["Date"] = format_datetime(datetime.now(timezone.utc))
    if parent:
        msg["In-Reply-To"], msg["References"] = parent, " ".join(refs)
    msg.set_content(body, cte="quoted-printable")
    for name, kind, data in parts:
        major, minor = kind.split("/")
        msg.add_attachment(data, maintype=major, subtype=minor, filename=name)
    raw = msg.as_bytes()
    if len(raw) > MAX_RAW:
        raise ValueError("Message too large")
    now = int(time.time())
    meta = json.dumps({"to": groups[0], "cc": groups[1], "bcc": groups[2], "subject": subject,
                       "in_reply_to": parent, "references": refs, "thread_id": thread})
    count = sum(map(len, groups))
    if native:
        return store.queue_add(project=project_id,idem=idempotency_key,fingerprint=fingerprint,id=qid,
            mailbox=mailbox,sender=sender,metadata=meta,raw=raw,recipient_count=count,message_id=msgid,now=now)
    with _db(store) as db:
        db.execute("BEGIN IMMEDIATE")
        prior = existing(db)
        if prior:
            return prior
        used = db.execute("SELECT coalesce(sum(recipient_count),0) FROM gs_mail_outbox WHERE project=? AND created>?",
                          (project_id, now-86400)).fetchone()[0]
        if used + count > MAX_DAILY_ENVELOPES:
            raise QuotaError("Daily envelope limit reached")
        pending = db.execute("SELECT coalesce(sum(length(raw)),0) FROM gs_mail_outbox WHERE project=?",
                             (project_id,)).fetchone()[0]
        if pending + len(raw) > MAX_PENDING_BYTES:
            raise QuotaError("Pending mailbox storage limit reached")
        db.execute("""INSERT INTO gs_mail_outbox(id,project,idem,fingerprint,mailbox,sender,metadata,raw,
                      recipient_count,message_id,status,created,updated,available)
                      VALUES(?,?,?,?,?,?,?,?,?,?,'queued',?,?,?)""",
                   (qid, project_id, idempotency_key, fingerprint, mailbox, sender, meta, raw, count, msgid, now, now, now))
        return _summary(db.execute("SELECT * FROM gs_mail_outbox WHERE id=?", (qid,)).fetchone())


def get_status(store, project_id, queue_id):
    if hasattr(store,"queue_status"):return store.queue_status(project_id,queue_id)
    _schema(store)
    with _db(store) as db:
        row = db.execute("SELECT " + _SELECT + " FROM gs_mail_outbox WHERE project=? AND id=?", (project_id, queue_id)).fetchone()
    if not row:
        raise KeyError("Submission not found")
    return _summary(row)


def list_status(store, project_id, *, limit=50, offset=0):
    if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
        raise ValueError("Invalid queue page")
    if hasattr(store,"queue_list"):return store.queue_list(project_id,limit,offset)
    _schema(store)
    with _db(store) as db:
        return [_summary(row) for row in db.execute(
            f"SELECT {_SELECT} FROM gs_mail_outbox WHERE project=? ORDER BY created DESC,id DESC LIMIT ? OFFSET ?",
            (project_id, limit, offset))]


def cancel(store, project_id, queue_id):
    if hasattr(store,"queue_cancel"):return store.queue_cancel(project_id,queue_id)
    _schema(store)
    with _db(store) as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(f"SELECT {_SELECT} FROM gs_mail_outbox WHERE project=? AND id=?",
                         (project_id, queue_id)).fetchone()
        if not row:
            raise KeyError("Submission not found")
        if row["status"] == "cancelled":
            return _summary(row)
        if row["status"] not in {"queued", "retry"}:
            raise ConflictError("Submission already in progress or final")
        db.execute("""UPDATE gs_mail_outbox SET status='cancelled', updated=?,raw=NULL,
                      last_error=NULL WHERE id=? AND project=?""", (int(time.time()), queue_id, project_id))
        return _summary(db.execute(f"SELECT {_SELECT} FROM gs_mail_outbox WHERE id=? AND project=?",
                                   (queue_id,project_id)).fetchone())


class LocalSpool:
    name = "spool"

    def __init__(self, directory):
        self.directory = Path(directory)

    def deliver(self, row, envelope):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = self.directory / (row["id"] + ".eml")
        if path.exists():
            if path.read_bytes() != row["raw"]:
                raise Uncertain("Conflicting local capture")
            return
        tmp = self.directory / ("." + uuid4().hex + ".tmp")
        try:
            fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(row["raw"])
                f.flush()
                os.fsync(f.fileno())
            try:
                os.link(tmp, path)
            except FileExistsError:
                if path.read_bytes() != row["raw"]:
                    raise Uncertain("Conflicting local capture")
            dirfd = os.open(self.directory, os.O_RDONLY)
            try:
                os.fsync(dirfd)
            finally:
                os.close(dirfd)
        finally:
            tmp.unlink(missing_ok=True)


class LoopbackSMTP:
    name = "loopback_smtp"

    def __init__(self, port):
        if type(port) is not int or not 1024 <= port <= 65535:
            raise ValueError("Choose a loopback test SMTP port between 1024 and 65535")
        self.port = port

    @staticmethod
    def _accepted(code):
        if 200 <= code < 300:
            return
        if 400 <= code < 500:
            raise RetryLater("Transient local SMTP rejection")
        raise Rejected("Local SMTP rejection")

    def deliver(self, row, envelope):
        if not all(a.rsplit("@", 1)[-1].endswith((".test", ".example", ".invalid")) for a in [row["sender"], *envelope]):
            raise Rejected("Loopback transport only accepts reserved test domains")
        cli = None
        try:
            cli = smtplib.SMTP("127.0.0.1", self.port, local_hostname="growthsent.localhost", timeout=5)
            cli.ehlo_or_helo_if_needed()
            self._accepted(cli.mail(row["sender"])[0])
            # Do not send DATA unless every RCPT has been accepted. Disconnect
            # discards an unfinished SMTP transaction; no partial batch sends.
            for addr in envelope:
                self._accepted(cli.rcpt(addr)[0])
            try:
                code, _ = cli.data(row["raw"])
            except smtplib.SMTPDataError as exc:
                self._accepted(exc.smtp_code)
                raise Rejected("Unexpected SMTP DATA response") from None
            except (OSError, smtplib.SMTPException):
                raise Uncertain("Connection lost during DATA; acceptance unknown") from None
            self._accepted(code)
        except (OSError, smtplib.SMTPException) as exc:
            if isinstance(exc, smtplib.SMTPResponseException) and 500 <= exc.smtp_code < 600:
                raise Rejected("Local SMTP unavailable") from None
            raise RetryLater("Local SMTP unavailable") from None
        finally:
            if cli is not None:
                cli.close()


def _claim(store, now, transport):
    if hasattr(store,"queue_claim"):return store.queue_claim(now,transport)
    token = uuid4().hex
    with _db(store) as db:
        db.execute("BEGIN IMMEDIATE")
        # A crash during DATA may have happened after successful delivery. Do
        # not automatically duplicate an email. A crashed mirror is safe to retry.
        db.execute("""UPDATE gs_mail_outbox SET status='uncertain',worker=NULL,updated=?,
                      last_error='Worker stopped before acceptance was recorded'
                      WHERE status='sending' AND lease_end<=?""", (now,now))
        db.execute("""UPDATE gs_mail_outbox SET status='accepted',worker=NULL,updated=?
                      WHERE status='mirroring' AND lease_end<=?""", (now,now))
        row = db.execute("""SELECT * FROM gs_mail_outbox WHERE available<=? AND
                         (status='accepted' OR (status IN ('queued','retry') AND (transport IS NULL OR transport=?)))
                         ORDER BY available,created,id LIMIT 1""", (now, transport)).fetchone()
        if not row:
            return None
        mirror = row["status"] == "accepted"
        db.execute("""UPDATE gs_mail_outbox SET status=?, attempts=attempts+?, updated=?, worker=?,
                       lease_end=?,transport=coalesce(transport,?) WHERE id=?""",
                   ("mirroring" if mirror else "sending", 0 if mirror else 1, now, token, now+LEASE, transport, row["id"]))
        return db.execute("SELECT * FROM gs_mail_outbox WHERE id=?", (row["id"],)).fetchone()


def _set(store, row, status, *, delay=0, error=None, sent_id=None, keep=False):
    if hasattr(store,"queue_set"):return store.queue_set(row,status,delay,error,sent_id,keep)
    now = int(time.time())
    with _db(store) as db:
        changed = db.execute("""UPDATE gs_mail_outbox SET status=?,updated=?,available=?,last_error=?, sent_item=?,
                    worker=?, lease_end=?, raw=CASE WHEN ? IN ('sent','failed') THEN NULL ELSE raw END
                    WHERE id=? AND worker=?""",
                  (status, now, now+delay, error, sent_id, row["worker"] if keep else None,
                   now+LEASE if keep else 0, status, row["id"], row["worker"])).rowcount
        if not changed:
            raise RuntimeError("Lost mail worker lease")


def _mirror(store, row, meta, envelope):
    msg = BytesParser(policy=policy.default).parsebytes(row["raw"])
    parts = list(msg.iter_attachments())
    text = msg.get_body(preferencelist=("plain",))
    parsed = dict(meta)
    parsed.update(from_addr=row["sender"], message_id=row["message_id"],
                text=text.get_content() if text else "",
                attachments=[{"filename":p.get_filename(),"content_type":p.get_content_type(),
                              "data":p.get_payload(decode=True)} for p in parts])
    return store.save_sent(row["project"],row["mailbox"],row["sender"],envelope,row["raw"],parsed,row["id"])


def drain_one(store, transport: Transport | None = None):
    if hasattr(store,"queue_claim"):
        if not isinstance(transport,(LocalSpool,LoopbackSMTP)):
            raise ValueError("Mongo dispatch requires an explicitly selected local capture or loopback transport")
    else:
        _schema(store)
        transport = transport if transport is not None else LocalSpool(Path(store.path).parent / "mail-spool")
        with _db(store) as db:
            if db.execute("SELECT paused FROM gs_dispatch WHERE singleton=1").fetchone()[0]:
                raise RuntimeError("Outbound dispatch is paused after restore; reconcile before enabling it.")
    row = _claim(store, int(time.time()), transport.name)
    if not row:
        return None
    meta = json.loads(row["metadata"])
    envelope = [*meta["to"], *meta["cc"], *meta["bcc"]]
    if row["status"] == "sending":
        owner = store.resolve(row["sender"])
        if not owner or owner["project_id"] != row["project"] or owner["mailbox"] != row["mailbox"]:
            _set(store, row, "failed", error="Sender authorization revoked")
            return get_status(store,row["project"],row["id"])
        try:
            transport.deliver(row, envelope)
        except RetryLater:
            retry = row["attempts"] < MAX_ATTEMPTS
            _set(store, row, "retry" if retry else "failed", delay=min(3600, 5*2**row["attempts"]) if retry else 0,
                 error="Temporary delivery failure" if retry else "Retry limit reached")
        except Rejected:
            _set(store, row, "failed", error="Local transport rejected submission")
        except Exception:
            # Errors not explicitly known to be pre-acceptance are ambiguous.
            _set(store, row, "uncertain", error="Delivery acceptance unknown; not automatically retried")
        else:
            _set(store, row, "mirroring", keep=True)
        if get_status(store,row["project"],row["id"])["status"] != "mirroring":
            return get_status(store,row["project"],row["id"])
    try:
        sent = _mirror(store, row, meta, envelope)
        sent_id = sent["id"] if isinstance(sent,dict) else sent
        if not isinstance(sent_id,str) or not sent_id:
            raise ValueError("Missing Sent item ID")
    except Exception:
        # Only mirror the already accepted bytes next time. Never resend these.
        _set(store, row, "accepted", delay=10, error="Accepted locally; Sent indexing pending")
    else:
        _set(store, row, "sent", sent_id=sent_id)
    return get_status(store,row["project"],row["id"])


def main(argv=None):
    from .mail_store import MailStore
    p = argparse.ArgumentParser(description="Drain local mail queue; no Internet delivery or AWS.")
    p.add_argument("--data-dir", required=True)
    p.add_argument("--limit", type=int, default=20, help="max jobs per pass")
    p.add_argument("--smtp-port", type=int, help="use reserved test addresses and IPv4 loopback fixture only")
    p.add_argument("--watch", action="store_true", help="keep polling until interrupted")
    args = p.parse_args(argv)
    if not 1 <= args.limit <= 500:
        p.error("--limit must be between 1 and 500")
    from .recovery import lease
    with lease(args.data_dir):
        store = MailStore(args.data_dir)
        transport = LoopbackSMTP(args.smtp_port) if args.smtp_port is not None else None
        while True:
            events = []
            for _ in range(args.limit):
                item = drain_one(store, transport)
                if not item:
                    break
                events.append({"id":item["id"],"status":item["status"]})
            if events or not args.watch:
                print(json.dumps({"count":len(events), "jobs":events}),flush=True)
            if not args.watch:
                return
            time.sleep(2)


if __name__ == "__main__":
    main()
