"""SQLite persistence for a single Relaydesk workspace.

The caller authenticates the owner before using methods without a token.
Visitor methods take a *digest* of their private conversation token, never its
plaintext. Explicit field selection keeps that digest out of every response.
"""
from . import operations as op
import os
import secrets
import sqlite3
import threading
from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


_MAIL_LINK = "EXISTS(SELECT 1 FROM mail_ticket_links AS l WHERE l.thread_id=threads.id)"
_FIELDS = ("id, space, subject, name, source_path, status, created_at, updated_at, "
           f"CASE WHEN {_MAIL_LINK} THEN 'email' ELSE 'widget' END AS source_kind")
_MAIL_COPY_LIMIT = 8000
_SUPPORT_SPACES = frozenset(("apps", "billing", "privacy", "bugs", "general"))
# Additive, optional extension on first note. Old DBs and old readers continue
# to work; a rollback cannot accidentally display a note as a public reply.
_PRIVATE_NOTE_DDL = """CREATE TABLE IF NOT EXISTS support_private_notes (
    id TEXT PRIMARY KEY NOT NULL, thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    body TEXT NOT NULL, created_at TEXT NOT NULL)"""


class SourceActionConflict(ValueError):
    """The requested action is not supported by this conversation's source."""

_SCHEMA = """
CREATE TABLE IF NOT EXISTS threads (
    id TEXT PRIMARY KEY NOT NULL,
    space TEXT NOT NULL,
    subject TEXT NOT NULL,
    name TEXT,
    source_path TEXT,
    status TEXT NOT NULL CHECK(status IN ('open', 'closed')),
    token_hash TEXT NOT NULL CHECK(length(token_hash) > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY NOT NULL,
    thread_id TEXT NOT NULL REFERENCES threads(id) ON DELETE CASCADE,
    author TEXT NOT NULL CHECK(author IN ('owner', 'visitor')),
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS mail_ticket_links (
    mail_message_id TEXT PRIMARY KEY NOT NULL,
    thread_id TEXT UNIQUE NOT NULL REFERENCES threads(id) ON DELETE CASCADE
);
-- Historical links remain authoritative, even when no copy statistics exist.
CREATE TABLE IF NOT EXISTS mail_ticket_copy (
    thread_id TEXT PRIMARY KEY NOT NULL REFERENCES mail_ticket_links(thread_id) ON DELETE CASCADE,
    original_text_chars INTEGER NOT NULL CHECK(original_text_chars>=0),
    copied_text_chars INTEGER NOT NULL CHECK(copied_text_chars>=0 AND copied_text_chars<=original_text_chars)
);
CREATE INDEX IF NOT EXISTS message_thread ON messages(thread_id);
CREATE INDEX IF NOT EXISTS inbox_recent ON threads(updated_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS inbox_space ON threads(space, updated_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS inbox_status ON threads(status, updated_at DESC, id DESC);
""" + op.SCHEMA


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class Store:
    """File databases use a separate connection and transaction per operation."""

    def __init__(self, path, *, identity=None):
        self.identity = identity
        self.path = os.fspath(path)
        self._memory = None
        self._lock = threading.RLock()
        if self.identity is not None:
            self._connect().close()
            return
        if self.path == ":memory:":
            # Keep one connection alive; serialize its use across HTTP threads.
            self._memory = self._connect(shared=True)
        else:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
            os.close(fd)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA)
            db.commit()

    def close(self):
        """Release an in-memory DB (file stores retain no connection)."""
        with self._lock:
            if self._memory is not None:
                self._memory.close()
                self._memory = None

    def _connect(self, shared=False):
        if self.identity is None:
            db = sqlite3.connect(self.path, timeout=10, isolation_level=None, check_same_thread=not shared)
        else:
            from growthsent_workspace.storage import checked
            db = checked(self.path,self.identity,timeout=10,isolation_level=None,check_same_thread=not shared)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @contextmanager
    def _connection(self):
        memory = self.path == ":memory:"
        with self._lock if memory else nullcontext():
            if memory and self._memory is None:
                raise RuntimeError("store is closed")
            db = self._memory if memory else self._connect()
            try:
                yield db
            finally:
                try:
                    if db.in_transaction:
                        db.rollback()
                finally:
                    if not memory:
                        db.close()

    @contextmanager
    def _transaction(self, write=False):
        with self._connection() as db:
            # An IMMEDIATE lock makes authorize -> check status -> insert atomic
            # even when replies and status updates arrive simultaneously.
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()

    @staticmethod
    def _thread(db, thread_id, token_hash, audience=""):
        query = f"SELECT {_FIELDS} FROM threads WHERE id=?"
        args = [thread_id]
        if token_hash is not None:
            if not op.guest(db, thread_id, token_hash, audience):
                return None
            query += f" AND NOT {_MAIL_LINK}"
        return db.execute(query, args).fetchone()

    @staticmethod
    def _detail(db, row, *, owner=False):
        if row is None:
            return None
        thread = dict(row)
        thread["messages"] = [dict(msg) for msg in db.execute(
            "SELECT id, author, body, created_at FROM messages "
            "WHERE thread_id=? ORDER BY rowid", (row["id"],)
        )]
        is_email = thread["source_kind"] == "email"
        for msg in thread["messages"]:
            msg["kind"] = ("internal_note" if msg["author"] == "owner" else "imported_email") if is_email else "reply"
        if owner and not is_email and db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='support_private_notes'"
        ).fetchone():
            notes = db.execute("SELECT id, body, created_at FROM support_private_notes "
                               "WHERE thread_id=? ORDER BY created_at, rowid", (row["id"],))
            thread["messages"].extend({**dict(n), "author":"owner", "kind":"internal_note"} for n in notes)
            thread["messages"].sort(key=lambda message: message["created_at"])
        if is_email:
            link = db.execute(
                "SELECT l.mail_message_id,c.original_text_chars,c.copied_text_chars "
                "FROM mail_ticket_links l LEFT JOIN mail_ticket_copy c ON c.thread_id=l.thread_id "
                "WHERE l.thread_id=?", (row["id"],)
            ).fetchone()
            original, copied = link["original_text_chars"], link["copied_text_chars"]
            thread["email_source"] = {
                # Store-generated message ID, not an untrusted RFC Message-ID.
                "message_id": link["mail_message_id"], "sender_verification": "unverified",
                "attachments_copied": False, "original_text_chars": original,
                "copied_text_chars": copied, "body_truncated": None if original is None else copied < original,
            }
        return thread

    @staticmethod
    def _insert_message(db, thread_id, author, body, stamp):
        db.execute("INSERT INTO messages(id,thread_id,author,body,created_at) "
                   "VALUES (?,?,?,?,?)", (uuid4().hex, thread_id, author, body, stamp))

    def create_thread(self, space, subject, name, body, source_path, token_hash, *, operation_key=None, audience=""):
        thread_id = uuid4().hex
        with self._transaction(write=True) as db:
            payload = [space, subject, name, body, source_path, token_hash, audience]
            scope = "intake"
            previous = op.receipt(db, scope, operation_key, payload)
            if previous:
                return self._detail(db, self._thread(db, previous, token_hash, audience))
            stamp = _now()
            today, tomorrow, retry = op.intake_window(stamp)
            # Per-project DB; BEGIN IMMEDIATE serializes admission and insertion.
            # updated_at narrows the scan through the existing inbox_recent index.
            if db.execute(f"SELECT 1 FROM threads WHERE updated_at>=? AND created_at>=? AND created_at<? "
                          f"AND NOT {_MAIL_LINK} LIMIT 1 OFFSET ?",
                          (today,today,tomorrow,op.DAILY_VISITOR_THREADS - 1)).fetchone():
                raise op.intake_quota_exceeded(retry)
            db.execute("INSERT INTO threads(id,space,subject,name,source_path,status,"
                       "token_hash,created_at,updated_at) VALUES (?,?,?,?,?,'open',?,?,?)",
                       (thread_id, space, subject, name, source_path, token_hash, stamp, stamp))
            db.execute("INSERT INTO guest_access VALUES(?,?,?,?)", (thread_id, token_hash, op.now()+op.GUEST_TTL, audience))
            op.remember(db, scope, operation_key, payload, thread_id)
            self._insert_message(db, thread_id, "visitor", body, stamp)
            return self._detail(db, self._thread(db, thread_id, token_hash, audience))

    def create_mail_ticket(self, mail_message_id, *, space, subject, sender, body):
        """Create one owner-only support thread per chosen email in this project.

        Insert the link and ticket in one write transaction. No usable visitor
        token exists, and inbound text can never choose a project or category.
        """
        if not mail_message_id or space not in ("apps", "billing", "privacy", "bugs", "general"):
            raise ValueError("Invalid email ticket")
        with self._transaction(write=True) as db:
            existing = db.execute("SELECT thread_id FROM mail_ticket_links WHERE mail_message_id=?",
                                  (mail_message_id,)).fetchone()
            if existing:
                row = self._thread(db, existing["thread_id"], None)
                if row["space"] != space:
                    raise SourceActionConflict("Email was already filed in a different space")
                return self._detail(db, row), False
            thread_id, stamp = uuid4().hex, _now()
            db.execute("INSERT INTO threads(id,space,subject,name,source_path,status,token_hash,"
                       "created_at,updated_at) VALUES (?,?,?,?,?,'open',?,?,?)",
                       (thread_id, space, subject, sender, None, secrets.token_hex(32), stamp, stamp))
            original = body or ""
            snapshot = original[:_MAIL_COPY_LIMIT]
            self._insert_message(db, thread_id, "visitor", snapshot or "(No plain-text body; see the original mail.)", stamp)
            db.execute("INSERT INTO mail_ticket_links VALUES(?,?)", (mail_message_id, thread_id))
            db.execute("INSERT INTO mail_ticket_copy(thread_id,original_text_chars,copied_text_chars) "
                       "VALUES(?,?,?)", (thread_id, len(original), len(snapshot)))
            return self._detail(db, self._thread(db, thread_id, None)), True

    def list_threads(self, space=None, status=None, query=None, limit=50, offset=0):
        filters, args = [], []
        if space is not None:
            filters.append("space=?")
            args.append(space)
        if status is not None:
            filters.append("status=?")
            args.append(status)
        if query:
            # Literal substring search: % and _ are ordinary user input.
            filters.append("(instr(lower(subject),lower(?)) > 0 OR "
                           "instr(lower(coalesce(name,'')),lower(?)) > 0 OR "
                           "EXISTS(SELECT 1 FROM messages m WHERE m.thread_id=threads.id "
                           "AND instr(lower(m.body),lower(?)) > 0))")
            args.extend((query, query, query))
        where = (" WHERE " + " AND ".join(filters)) if filters else ""
        sql = f"SELECT {_FIELDS} FROM threads{where} ORDER BY updated_at DESC,id DESC LIMIT ? OFFSET ?"
        args.extend((max(0, min(int(limit), 100)), max(0, int(offset))))
        with self._transaction() as db:
            return [dict(row) for row in db.execute(sql, args)]

    def get_thread(self, thread_id, token_hash=None, *, audience=""):
        with self._transaction() as db:
            return self._detail(db, self._thread(db, thread_id, token_hash, audience), owner=token_hash is None)

    def add_message(self, thread_id, author, body, token_hash=None, *, internal_note=False, operation_key=None, audience=""):
        with self._transaction(write=True) as db:
            row = self._thread(db, thread_id, token_hash, audience)
            if row is None:
                return None
            if (row["source_kind"] == "email") != internal_note or (internal_note and (author != "owner" or token_hash is not None)):
                raise SourceActionConflict("Imported email accepts internal notes only; widget conversations accept replies only")
            scope = f"{'note' if internal_note else 'reply'}:{author}:{thread_id}:{token_hash or 'owner'}"
            if op.receipt(db, scope, operation_key, body):
                return self._detail(db, row, owner=token_hash is None)
            if row["status"] == "closed":
                raise ValueError("closed")
            if author not in ("visitor", "owner") or (token_hash is not None and author != "visitor"):
                raise ValueError("invalid author")
            if author == "visitor" and db.execute(
                    "SELECT 1 FROM messages WHERE thread_id=? AND author='visitor' LIMIT 1 OFFSET ?",
                    (thread_id,op.VISITOR_MESSAGES_PER_THREAD - 1)).fetchone():
                raise op.reply_quota_exceeded()
            stamp = _now()
            op.remember(db, scope, operation_key, body, thread_id)
            self._insert_message(db, thread_id, author, body, stamp)
            db.execute("UPDATE threads SET updated_at=? WHERE id=?", (stamp, thread_id))
            return self._detail(db, self._thread(db, thread_id, token_hash, audience), owner=token_hash is None)

    def add_private_note(self, thread_id, body, *, operation_key=None):
        """A founder-only annotation, never an entry in the visitor transcript."""
        with self._transaction(write=True) as db:
            row = self._thread(db, thread_id, None)
            if row is None:
                return None
            if row["source_kind"] != "widget":
                raise SourceActionConflict("Use the imported email note action for this conversation")
            scope = f"private-note:{thread_id}"
            if not op.receipt(db, scope, operation_key, body):
                if row["status"] == "closed":
                    raise ValueError("closed")
                db.execute(_PRIVATE_NOTE_DDL)
                db.execute("CREATE INDEX IF NOT EXISTS support_private_note_order "
                           "ON support_private_notes(thread_id,created_at)")
                db.execute("INSERT INTO support_private_notes(id,thread_id,body,created_at) VALUES(?,?,?,?)",
                           (uuid4().hex,thread_id,body,_now()))
                op.remember(db, scope, operation_key, body, thread_id)
            return self._detail(db, row, owner=True)

    def set_space(self, thread_id, space):
        if space not in _SUPPORT_SPACES:
            raise ValueError("invalid space")
        with self._transaction(write=True) as db:
            row = self._thread(db, thread_id, None)
            if row is None:
                return None
            if row["source_kind"] != "widget":
                raise SourceActionConflict("Imported email keeps its original filing space")
            db.execute("UPDATE threads SET space=?,updated_at=? WHERE id=? AND space<>?",
                       (space,_now(),thread_id,space))
            return self._detail(db, self._thread(db, thread_id, None), owner=True)

    def set_status(self, thread_id, status):
        if status not in ("open", "closed"):
            raise ValueError("invalid status")
        with self._transaction(write=True) as db:
            db.execute("UPDATE threads SET status=?,updated_at=? WHERE id=? AND status<>?",
                       (status, _now(), thread_id, status))
            return self._detail(db, self._thread(db, thread_id, None), owner=True)

