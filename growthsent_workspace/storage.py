"""Explicit lifecycle for the managed workspace. Opening a live DB never creates it."""
from contextlib import closing
import os
from pathlib import Path
import re
import sqlite3
import uuid

MARKER = ".growthsent-workspace"
ID = re.compile(r"[a-f0-9]{32}")
VERSION = 1

class StorageUnavailable(RuntimeError):
    pass

def plain(path):
    return path.is_file() and not path.is_symlink()

def wsid(root):
    p = Path(root) / MARKER
    if not plain(p):
        raise StorageUnavailable("Workspace is not initialized or its identity file is missing.")
    value = p.read_text(encoding="ascii").strip()
    if not ID.fullmatch(value):
        raise StorageUnavailable("Workspace identity is invalid.")
    return value

def existing(path, *, readonly=False, **kw):
    p = Path(path).absolute()
    if not plain(p) or p.parent.is_symlink():
        raise StorageUnavailable("Required workspace database is unavailable.")
    return sqlite3.connect(p.as_uri() + ("?mode=ro" if readonly else "?mode=rw"), uri=True, **kw)

def schemas():
    from .catalog import _SCHEMA as catalog
    from .mail_store import SCHEMA as mail
    from .mail_outbound import _SCHEMA as queue
    from .mail_productivity import SQL_SCHEMA as productivity
    from relaydesk.store import _SCHEMA as project
    return {"catalog": catalog, "mail": mail + "\n" + queue + "\n" + productivity, "project": project}

def checked(path, identity, **kw):
    db = None
    try:
        db = existing(path, **kw)
        row = db.execute("SELECT workspace,kind,target,version FROM gs_identity WHERE singleton=1").fetchone()
        if row is None or tuple(row) != (*identity,VERSION):
            raise StorageUnavailable("Database identity or schema version does not match.")
        return db
    except (sqlite3.Error, StorageUnavailable) as e:
        if db is not None: db.close()
        raise StorageUnavailable("Required database is unavailable or has the wrong identity/version.") from e

def stamp(db, identity):
    db.execute("CREATE TABLE gs_identity(singleton INTEGER PRIMARY KEY CHECK(singleton=1), workspace TEXT NOT NULL, kind TEXT NOT NULL, target TEXT NOT NULL, version INTEGER NOT NULL)")
    db.execute("INSERT INTO gs_identity VALUES(1,?,?,?,?)",(*identity,VERSION))
    if identity[1] == "mail":
        db.execute("CREATE TABLE gs_dispatch(singleton INTEGER PRIMARY KEY CHECK(singleton=1), paused INTEGER NOT NULL CHECK(paused IN(0,1)))")
        db.execute("INSERT INTO gs_dispatch VALUES(1,0)")

def provision(path, identity):
    path = Path(path)
    if path.parent.is_symlink() or not path.parent.is_dir():
        raise StorageUnavailable("Project or workspace storage directory is missing.")
    os.close(os.open(path, os.O_CREAT|os.O_EXCL|os.O_WRONLY, 0o600))
    with closing(existing(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("BEGIN IMMEDIATE;\n" + schemas()[identity[1]])
        stamp(db, identity)
        db.commit()

def initialize(root):
    """Only provision a genuinely empty/new data root. Never 'repair' from absence."""
    root = Path(root).expanduser().absolute()
    if root.is_symlink(): raise StorageUnavailable("Refusing linked workspace directory.")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(root.iterdir()): raise StorageUnavailable("Initialization needs an empty directory.")
    # Reserve marker exclusively; an interrupted setup is visibly incomplete.
    fd = os.open(root / MARKER, os.O_CREAT|os.O_WRONLY|os.O_EXCL, 0o600)
    with os.fdopen(fd,"w") as marker:
        key = uuid.uuid4().hex
        (root/"projects").mkdir(mode=0o700)
        provision(root/"catalog.sqlite3",(key,"catalog",""))
        provision(root/"mail.sqlite3",(key,"mail",""))
        marker.write(key+"\n")
    return root

def inventory(root, key, catalog):
    root=Path(root)
    pdir=root/"projects"
    if pdir.is_symlink() or not pdir.is_dir():
        raise StorageUnavailable("Project storage directory is missing.")
    ids={r[0] for r in catalog.execute("SELECT id FROM projects")}
    if any(not isinstance(i,str) or not ID.fullmatch(i) for i in ids):
        raise StorageUnavailable("Invalid project inventory.")
    names={p.name for p in pdir.glob("*.sqlite3")}
    if names != {i+".sqlite3" for i in ids}: raise StorageUnavailable("Project database inventory does not match catalog.")
    return {"catalog.sqlite3":(key,"catalog",""), "mail.sqlite3":(key,"mail",""),
            **{"projects/"+i+".sqlite3":(key,"project",i) for i in sorted(ids)}}

def readiness(root):
    root=Path(root)
    key=wsid(root)
    with closing(checked(root/"catalog.sqlite3",(key,"catalog",""),readonly=True)) as cat:
        cat.execute("BEGIN") # stable catalog view; concurrent creation may transiently fail readiness
        for rel,identity in inventory(root,key,cat).items():
            with closing(checked(root/rel,identity,readonly=True)) as db:
                pass
