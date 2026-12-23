"""Private account/session catalog. Each mailbox has its own SQLite store.

No account registration endpoint: add_user is for the local operator's CLI.
Owner operations always filter by the authenticated user ID. Widget callers
must separately authenticate the visitor before returning any conversation.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from growthsent_mcp.service import _origin
from relaydesk.store import Store
from . import grants
from .storage import checked, provision, wsid

SESSION_SECONDS = 7 * 24 * 60 * 60
_ITERATIONS = 600_000
_PROJECT_FIELDS = "id, name, origin, created_at"
_ID = re.compile(r"[0-9a-f]{32}")
_TOKEN = re.compile(r"[a-zA-Z0-9_-]{43}")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY NOT NULL,
    email TEXT UNIQUE NOT NULL,
    salt BLOB NOT NULL,
    iterations INTEGER NOT NULL,
    password_hash BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    digest BLOB PRIMARY KEY NOT NULL,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY NOT NULL,
    owner_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL,
    origin TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(owner_id, name_key)
);
CREATE TABLE IF NOT EXISTS support_pages (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    origin TEXT UNIQUE NOT NULL
);
CREATE INDEX IF NOT EXISTS project_owner_created ON projects(owner_id, created_at);
""" + grants.SCHEMA


def _email(value):
    if not isinstance(value, str):
        raise ValueError("Enter a valid email address.")
    value = value.strip().casefold()
    if (len(value) > 254 or not value.isascii() or not value.isprintable()
            or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value)):
        raise ValueError("Enter a valid email address.")
    return value


def _project_fields(name, origin):
    if not isinstance(name, str):
        raise ValueError("Project names must be 1 to 80 printable characters.")
    name = unicodedata.normalize("NFC", name.strip())
    if not 1 <= len(name) <= 80 or not name.isprintable():
        raise ValueError("Project names must be 1 to 80 printable characters.")
    if not isinstance(origin, str) or len(origin) > 300:
        raise ValueError("Enter an exact site origin, e.g. https://example.com.")
    try:
        origin = _origin(origin.strip().removesuffix("/"))
    except ValueError:
        raise ValueError("Use an HTTPS site origin with no path, or HTTP on localhost.") from None
    return name, name.casefold(), origin


def _derive(password, salt, iterations):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)


def _digest(token):
    if not isinstance(token, str) or not _TOKEN.fullmatch(token):
        return None
    return hashlib.sha256(token.encode("ascii")).digest()


def _dict(row):
    return dict(row) if row is not None else None


class Catalog:
    def __init__(self, data_dir):
        self.data_dir = Path(data_dir).expanduser().resolve()
        self.projects_dir = self.data_dir / "projects"
        self.path = self.data_dir / "catalog.sqlite3"
        self.workspace = wsid(self.data_dir)
        self.identity = (self.workspace,"catalog","")
        checked(self.path,self.identity).close()

    @contextmanager
    def _db(self):
        db = checked(self.path, self.identity, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                yield db
        finally:
            db.close()

    def add_user(self, email, password):
        address = _email(email)
        if not isinstance(password, str) or not 12 <= len(password) <= 1024:
            raise ValueError("Use a password of 12 to 1024 characters.")
        user_id = uuid4().hex
        salt = secrets.token_bytes(16)
        digest = _derive(password, salt, _ITERATIONS)
        try:
            with self._db() as db:
                db.execute("INSERT INTO users(id,email,salt,iterations,password_hash) "
                           "VALUES(?,?,?,?,?)", (user_id, address, salt, _ITERATIONS, digest))
        except sqlite3.IntegrityError:
            raise ValueError("An account with that email already exists.") from None
        return {"id": user_id, "email": address}

    def login(self, email, password):
        try:
            address = _email(email)
        except ValueError:
            return None
        if not isinstance(password, str) or not 1 <= len(password) <= 1024:
            return None
        with self._db() as db:
            row = db.execute("SELECT id,email,salt,iterations,password_hash FROM users "
                             "WHERE email=?", (address,)).fetchone()
        # A valid-looking address costs one derivation, whether registered or not.
        digest = _derive(password, row["salt"] if row else bytes(16),
                         row["iterations"] if row else _ITERATIONS)
        if not hmac.compare_digest(digest, row["password_hash"] if row else bytes(32)) or not row:
            return None
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        with self._db() as db:
            db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
            db.execute("INSERT INTO sessions(digest,user_id,expires_at) VALUES(?,?,?)",
                       (_digest(token), row["id"], now + SESSION_SECONDS))
        return {"user": {"id": row["id"], "email": row["email"]}, "token": token}

    def user_by_id(self, user_id):
        with self._db() as db:
            return _dict(db.execute("SELECT id,email FROM users WHERE id=?", (user_id,)).fetchone())

    def session_user(self, token):
        digest = _digest(token)
        if digest is None:
            return None
        with self._db() as db:
            return _dict(db.execute("SELECT u.id,u.email FROM sessions s "
                                    "JOIN users u ON u.id=s.user_id "
                                    "WHERE s.digest=? AND s.expires_at>?",
                                    (digest, int(time.time()))).fetchone())

    def logout(self, token):
        digest = _digest(token)
        if digest is not None:
            with self._db() as db:
                db.execute("DELETE FROM sessions WHERE digest=?", (digest,))

    def list_projects(self, user_id):
        with self._db() as db:
            return [dict(row) for row in db.execute(
                f"SELECT {_PROJECT_FIELDS} FROM projects WHERE owner_id=? "
                "ORDER BY created_at DESC, id DESC", (user_id,))]

    def create_project(self, user_id, name, origin):
        name, key, origin = _project_fields(name, origin)
        project_id = uuid4().hex
        stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        try:
            with self._db() as db:
                db.execute("INSERT INTO projects(id,owner_id,name,name_key,origin,created_at) "
                           "VALUES(?,?,?,?,?,?)", (project_id, user_id, name, key, origin, stamp))
                provision(self.projects_dir/f"{project_id}.sqlite3", (self.workspace,"project",project_id))
        except sqlite3.IntegrityError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY:
                raise ValueError("Unknown founder account.") from None
            raise ValueError("A project with that name already exists.") from None
        return {"id": project_id, "name": name, "origin": origin, "created_at": stamp}

    def get_project(self, user_id, project_id):
        with self._db() as db:
            return _dict(db.execute(f"SELECT {_PROJECT_FIELDS} FROM projects "
                                    "WHERE owner_id=? AND id=?", (user_id, project_id)).fetchone())

    def update_project(self, user_id, project_id, name, origin):
        name, key, origin = _project_fields(name, origin)
        try:
            with self._db() as db:
                changed = db.execute("UPDATE projects SET name=?,name_key=?,origin=? "
                                     "WHERE owner_id=? AND id=?", 
                                     (name, key, origin, user_id, project_id)).rowcount
                if not changed:
                    return None
                return _dict(db.execute(f"SELECT {_PROJECT_FIELDS} FROM projects "
                                        "WHERE owner_id=? AND id=?",
                                        (user_id, project_id)).fetchone())
        except sqlite3.IntegrityError:
            raise ValueError("A project with that name already exists.") from None

    def public_project(self, project_id):
        if not isinstance(project_id, str) or not _ID.fullmatch(project_id):
            return None
        with self._db() as db:
            return _dict(db.execute(f"SELECT {_PROJECT_FIELDS} FROM projects WHERE id=?",
                                    (project_id,)).fetchone())

    def register_support_page(self, project_id, origin):
        """Operator-only binding. Public callers cannot claim or change a hostname."""
        from urllib.parse import urlsplit
        if not isinstance(project_id, str) or not _ID.fullmatch(project_id):
            raise ValueError("Use the project's canonical ID.")
        origin = _origin(origin)
        u = urlsplit(origin)
        if u.scheme == "https":
            if u.port is not None or not re.fullmatch(r"qa\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}", u.hostname or ""):
                raise ValueError("Use a verified HTTPS qa.example.com origin with no port.")
        elif u.hostname != "127.0.0.1" or not u.port:
            raise ValueError("Local preview uses an explicit 127.0.0.1 port.")
        with self._db() as db:
            project = db.execute("SELECT origin FROM projects WHERE id=?", (project_id,)).fetchone()
            if not project or project["origin"] == origin:
                raise ValueError("Choose an existing project and a separate support origin.")
            try:
                db.execute("INSERT INTO support_pages VALUES (?,?) ON CONFLICT(project_id) "
                           "DO UPDATE SET origin=excluded.origin", (project_id, origin))
            except sqlite3.IntegrityError:
                raise ValueError("That support origin is already assigned.") from None
        return origin

    def support_page(self, project_id):
        with self._db() as db:
            row = db.execute("SELECT s.origin FROM support_pages s JOIN projects p ON p.id=s.project_id "
                             "WHERE s.project_id=? AND s.origin<>p.origin", (project_id,)).fetchone()
        return row["origin"] if row else None

    hosted_page_url = grants.hosted_page_url
    hosted_binding = grants.hosted_binding
    issue_install_grant = grants.issue
    consume_install_grant = grants.consume

    def support_binding(self, project_id):
        with self._db() as db:
            value = grants.binding(db, project_id)
            if not value or not value["page"] or value["app"] == value["page"]: return None
            return (value["page"], value["epoch"])

    def thread_store(self, project_id):
        # Call only AFTER owner authorization or scoped visitor-route dispatch.
        # An arbitrary or malformed ID must never create a new database on disk.
        if self.public_project(project_id) is None:
            raise ValueError("Unknown project.")
        return Store(self.projects_dir / f"{project_id}.sqlite3", identity=(self.workspace,"project",project_id))
