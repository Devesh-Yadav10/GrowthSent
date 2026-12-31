"""Offline, local-only workspace lifecycle. Use --help and docs/operations/RECOVERY.md."""
from contextlib import closing, contextmanager, ExitStack
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import uuid
from .storage import (ID, MARKER, StorageUnavailable, checked, existing, initialize,
                      inventory, plain, schemas, stamp, wsid)

class RecoveryError(RuntimeError):
    pass

@contextmanager
def lease(root, exclusive=False):
    """Service CLIs keep a shared lease; offline commands take the exclusive lease."""
    fd = os.open(Path(root).expanduser(), os.O_DIRECTORY|os.O_RDONLY)
    try:
        try:
            fcntl.flock(fd,(fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)|fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise RecoveryError("Workspace is busy; stop every service and worker first.") from e
        yield
    finally: os.close(fd)

def digest(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        for piece in iter(lambda:f.read(1024*1024), b""): h.update(piece)
    return h.hexdigest()

@contextmanager
def new_dir(destination, source):
    dest=Path(destination).expanduser().absolute()
    src=Path(source).resolve()
    if src in (dest.resolve(),*dest.resolve().parents):
        raise RecoveryError("Choose a new destination outside the source.")
    dest.mkdir(mode=0o700,exist_ok=False)
    try:
        yield dest
    except BaseException:
        # Exclusively created by this invocation; never clean up the source.
        shutil.rmtree(dest)
        raise

def create_text(path, value):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        f.write(value); f.flush(); os.fsync(f.fileno())

def copy_file(src,dest):
    if not plain(src): raise RecoveryError("Expected a regular data file.")
    fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"wb") as dst, src.open("rb") as inp:
        shutil.copyfileobj(inp,dst)
        dst.flush(); os.fsync(dst.fileno())

def db_copy(src,dst):
    os.close(os.open(dst,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600))
    with closing(existing(src,readonly=True)) as r,closing(existing(dst)) as w:
        r.backup(w)
        w.execute("PRAGMA journal_mode=DELETE") # self-contained; never rely on a copied WAL

def spool_files(root):
    d=root/"mail-spool"
    if d.is_symlink(): raise RecoveryError("Linked spool refused.")
    if not d.exists(): return []
    if not d.is_dir(): raise RecoveryError("Invalid spool.")
    result=[]
    for p in sorted(d.iterdir()):
        if not plain(p) or p.suffix != ".eml" or not ID.fullmatch(p.stem):
            raise RecoveryError("Unexpected capture or unfinished spool file.")
        result.append("mail-spool/"+p.name)
    return result

def lockdb(stack,p,ident=None):
    db=stack.enter_context(closing(checked(p,ident,timeout=1) if ident else existing(p,timeout=1)))
    db.execute("BEGIN IMMEDIATE") # locks writers, never issue source mutations
    return db

def integrity(db):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or db.execute("PRAGMA foreign_key_check").fetchone():
        raise RecoveryError("Database failed its integrity/foreign-key check.")

def expected_columns(kind):
    # Exact base table/column shapes from this executable, including sibling modules.
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(schemas()[kind])
        return {r[0]:{c[1] for c in db.execute(f"PRAGMA table_info({r[0]})")}
                for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}

def verify_data(root,key):
    """Validate store identity, owned project inventory, schemas and mail tenant references."""
    with closing(checked(root/"catalog.sqlite3",(key,"catalog",""),readonly=True)) as c:
        files=inventory(root,key,c)
    projects={i[2] for i in files.values() if i[1]=="project"}
    shapes={kind:expected_columns(kind) for kind in ("catalog","project","mail")}
    for rel,identity in files.items():
        with closing(checked(root/rel,identity,readonly=True)) as db:
            integrity(db)
            for table,cols in shapes[identity[1]].items():
                if not cols.issubset({r[1] for r in db.execute(f"PRAGMA table_info({table})")}):
                    raise RecoveryError("Database schema does not match this application.")
            if identity[1]=="mail":
                if db.execute("SELECT paused FROM gs_dispatch WHERE singleton=1").fetchone() not in ((0,),(1,)):
                    raise RecoveryError("Invalid dispatch gate.")
                for table,col in [("mail_domains","project_id"),("mail_addresses","project_id"),("mail_messages","project_id"),("mail_receipts","project_id"),("mail_thread_refs","project_id"),("gs_mail_outbox","project")]:
                    if any(r[0] not in projects for r in db.execute(f"SELECT DISTINCT {col} FROM {table}")):
                        raise RecoveryError("Mail references an unknown project.")
    return set(files)|set(spool_files(root))

def require_manifest(root):
    manifest=root/"manifest.json"
    if not plain(manifest): raise RecoveryError("Missing backup manifest.")
    m=json.loads(manifest.read_text(encoding="utf-8"))
    if not isinstance(m,dict) or m.get("version")!=1 or not isinstance(m.get("workspace"),str) or not ID.fullmatch(m["workspace"]):
        raise RecoveryError("Unsupported backup manifest.")
    files=verify_data(root,m["workspace"])
    if not isinstance(m.get("files"),dict) or set(m["files"])!=files:
        raise RecoveryError("Backup inventory mismatch.")
    # Compare actual paths, never use a manifest-supplied path to read/write.
    allowed=files|{"manifest.json","projects"}|({"mail-spool"} if (root/"mail-spool").is_dir() else set())
    actual={p.relative_to(root).as_posix() for p in root.rglob("*")}
    if allowed!=actual: raise RecoveryError("Unexpected or missing backup files.")
    for rel in sorted(files):
        if digest(root/rel)!=m["files"][rel]: raise RecoveryError("Backup checksum mismatch.")
    return m,files

def backup(source,target):
    src=Path(source).expanduser().resolve()
    with lease(src,True), ExitStack() as stack, new_dir(target,src) as dest:
        key=wsid(src)
        cat=lockdb(stack,src/"catalog.sqlite3",(key,"catalog",""))
        files=inventory(src,key,cat)
        for rel,identity in sorted(files.items()):
            if rel!="catalog.sqlite3": lockdb(stack,src/rel,identity)
        (dest/"projects").mkdir(mode=0o700)
        for rel in files: db_copy(src/rel,dest/rel)
        spool=spool_files(src)
        if spool: (dest/"mail-spool").mkdir(mode=0o700)
        for rel in spool: copy_file(src/rel,dest/rel)
        allfiles=verify_data(dest,key)
        create_text(dest/"manifest.json",json.dumps({"version":1,"workspace":key,"files":{r:digest(dest/r) for r in sorted(allfiles)}},sort_keys=True,indent=2)+"\n")
        require_manifest(dest)
    return len(allfiles)

def fence_restored_db(db,kind):
    # A backup can predate revocation; never resurrect access after recovering.
    present={r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if kind=="mail":
        db.execute("UPDATE gs_dispatch SET paused=1 WHERE singleton=1")
    elif kind=="catalog":
        db.execute("DELETE FROM sessions")
        if "install_grants" in present: db.execute("DELETE FROM install_grants")
    else:
        if "guest_handoffs" in present: db.execute("DELETE FROM guest_handoffs")
        if "guest_access" in present: db.execute("DELETE FROM guest_access")
        # Deliberately impossible value for the legacy hex digest matcher.
        db.execute("UPDATE threads SET token_hash='restore-disabled'")
        # Retain idempotency receipts to prevent previously submitted operations
        # being created again, but no old return capability is reauthorized.

def restore(source,target):
    src=Path(source).expanduser().resolve()
    m,files=require_manifest(src)
    with new_dir(target,src) as dest:
        (dest/"projects").mkdir(mode=0o700)
        if any(r.startswith("mail-spool/") for r in files): (dest/"mail-spool").mkdir(mode=0o700)
        for rel in sorted(files):
            copy_file(src/rel,dest/rel)
            if digest(dest/rel)!=m["files"][rel]: raise RecoveryError("Copy failed verification.")
        for rel in sorted(files):
            if rel.endswith(".sqlite3"):
                with closing(existing(dest/rel)) as db,db:
                    kind="project" if rel.startswith("projects/") else rel.split(".")[0]
                    fence_restored_db(db,kind)
        verify_data(dest,m["workspace"])
        create_text(dest/MARKER,m["workspace"]+"\n") # publish readiness last
    return len(files)

def migrate_legacy(source,target):
    """Copy *complete* pre-identity databases; validate first, never modify originals."""
    src=Path(source).expanduser().resolve()
    if (src/MARKER).exists(): raise RecoveryError("Already managed; use backup/restore.")
    with lease(src,True), ExitStack() as stack, new_dir(target,src) as dest:
        key=uuid.uuid4().hex
        cat=lockdb(stack,src/"catalog.sqlite3")
        files=inventory(src,key,cat)
        (dest/"projects").mkdir(mode=0o700)
        for rel,identity in files.items():
            conn=cat if rel=="catalog.sqlite3" else lockdb(stack,src/rel)
            integrity(conn)
            kind=identity[1]
            required={"catalog":{"users","sessions","projects","support_pages"},
                      "project":{"threads","messages","mail_ticket_links"},
                      "mail":{"mail_domains","mail_addresses","mail_messages","mail_receipts","mail_attachments","mail_thread_refs"}}[kind]
            present={r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if not required.issubset(present) or "gs_identity" in present: raise RecoveryError("Incomplete or already managed legacy database.")
            db_copy(src/rel,dest/rel)
            with closing(existing(dest/rel)) as c,c:
                c.executescript("BEGIN IMMEDIATE;\n"+schemas()[kind])
                stamp(c,identity)
                fence_restored_db(c,kind)
        spool=spool_files(src)
        if spool: (dest/"mail-spool").mkdir(mode=0o700)
        for rel in spool: copy_file(src/rel,dest/rel)
        verify_data(dest,key)
        create_text(dest/MARKER,key+"\n")
    return len(files)

def enable_reconciled_dispatch(root):
    # Explicit offline operator action. Never replay pre-restore outstanding work.
    with lease(root,True):
        key=wsid(root)
        verify_data(root,key)
        with closing(checked(root/"mail.sqlite3",(key,"mail",""))) as db,db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM gs_mail_outbox WHERE status NOT IN ('sent','cancelled','failed') LIMIT 1").fetchone():
                raise RecoveryError("Unresolved queue jobs remain. Keep dispatch paused; reconcile before cutover.")
            db.execute("UPDATE gs_dispatch SET paused=0 WHERE singleton=1")

def main(argv=None):
    writers = (
        "the GrowthSent application, standalone support server, SMTP receiver, "
        "workers, operator scripts and other writers"
    )
    p = argparse.ArgumentParser(
        description=(
            "Offline recovery for a local GrowthSent workspace.\n\n"
            "A live workspace is the directory used by the GrowthSent application.\n"
            "A backup snapshot is the separate directory created by the backup command.\n\n"
            "Stop the GrowthSent application, standalone support server, SMTP receiver,\n"
            "workers, operator scripts and other writers before running check, backup,\n"
            "migrate-legacy or enable-reviewed-dispatch. The backup and migrate-legacy\n"
            "commands also require the --offline acknowledgement. Verify reads a\n"
            "backup snapshot without stopping a live workspace. Restore reads a backup\n"
            "snapshot and writes a new live workspace."
        ),
        epilog=(
            "Path guide:\n"
            "  WORKSPACE           Empty or nonexistent directory used for init.\n"
            "  LIVE_WORKSPACE      Existing managed workspace used by the application.\n"
            "  LEGACY_WORKSPACE    Existing unstamped legacy workspace used by\n"
            "                      migrate-legacy.\n"
            "  BACKUP              Existing backup snapshot containing manifest.json.\n"
            "  BACKUP_DESTINATION  New directory outside LIVE_WORKSPACE. Its parent\n"
            "                      directory must already exist.\n"
            "  RESTORED_WORKSPACE  For restore, a new directory outside BACKUP; it must\n"
            "                      not already exist and its parent must already exist.\n"
            "                      For enable-reviewed-dispatch, an existing workspace\n"
            "                      created by restore or migrate-legacy.\n"
            "  NEW_WORKSPACE       New directory outside LEGACY_WORKSPACE; it must not\n"
            "                      already exist and its parent must already exist.\n\n"
            "See docs/operations/RECOVERY.md for the complete offline procedure."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    cmds = p.add_subparsers(dest="cmd", required=True, title="commands")
    command_help = {
        "init": {
            "summary": "create a new live workspace",
            "description": (
                "Create a new live GrowthSent workspace. WORKSPACE is the directory "
                "to initialize, not an existing backup snapshot. Use an empty or "
                "nonexistent directory. Never use init as a repair tool."
            ),
            "source_metavar": "WORKSPACE",
            "source_help": (
                "Empty or nonexistent directory to initialize as a new live workspace."
            ),
        },
        "check": {
            "summary": "check an existing live workspace",
            "description": (
                "Check an existing managed live workspace, not a backup snapshot. "
                "LIVE_WORKSPACE is the data directory used by the GrowthSent "
                f"application. Stop {writers} before running this command; it needs "
                "the exclusive workspace lease."
            ),
            "source_metavar": "LIVE_WORKSPACE",
            "source_help": "Existing live workspace directory to check.",
        },
        "verify": {
            "summary": "verify an offline backup snapshot",
            "description": (
                "Verify an offline backup snapshot, not a live workspace. BACKUP is "
                "the directory created by backup and must contain manifest.json. "
                "This is a read-only check of the manifest, inventory, database "
                "integrity and checksums. No live workspace needs to be stopped; "
                "keep the snapshot unchanged while it is being checked."
            ),
            "source_metavar": "BACKUP",
            "source_help": "Existing backup snapshot directory to verify.",
        },
        "backup": {
            "summary": "back up a live workspace to a new snapshot",
            "description": (
                "Create a backup snapshot from an existing live managed workspace, "
                "not a backup snapshot. LIVE_WORKSPACE is the data directory used by "
                "the GrowthSent application. BACKUP_DESTINATION must be a new, "
                "nonexistent directory outside LIVE_WORKSPACE; its parent directory "
                f"must already exist. Stop {writers} first. The --offline flag "
                "records your acknowledgement; it does not stop processes "
                "automatically."
            ),
            "source_metavar": "LIVE_WORKSPACE",
            "source_help": "Existing live workspace to back up, not a backup snapshot.",
            "destination_metavar": "BACKUP_DESTINATION",
            "destination_help": (
                "New backup directory outside LIVE_WORKSPACE; it must not already "
                "exist and its parent directory must already exist."
            ),
        },
        "restore": {
            "summary": "restore a backup snapshot into a new workspace",
            "description": (
                "Restore from an existing offline backup snapshot into a new live "
                "workspace. BACKUP is the snapshot created by backup, not a live "
                "workspace. RESTORED_WORKSPACE must be a new, nonexistent directory "
                "outside BACKUP; its parent directory must already exist. Restore "
                "never overwrites an existing workspace or starts services. Keep "
                "services for the restored workspace stopped until it has been "
                "checked. Outbound dispatch starts paused."
            ),
            "source_metavar": "BACKUP",
            "source_help": "Existing backup snapshot to restore, not a live workspace.",
            "destination_metavar": "RESTORED_WORKSPACE",
            "destination_help": (
                "New live workspace directory outside BACKUP; it must not already "
                "exist and its parent directory must already exist."
            ),
        },
        "migrate-legacy": {
            "summary": "copy an old unstamped workspace into a new workspace",
            "description": (
                "Copy an old unstamped pre-identity legacy workspace into a new "
                "managed workspace. LEGACY_WORKSPACE is the old source directory; "
                "NEW_WORKSPACE must be a new, nonexistent directory outside "
                "LEGACY_WORKSPACE and its parent directory must already exist. The "
                f"source remains unchanged. Stop {writers} first. The --offline flag "
                "records your acknowledgement; it does not stop processes "
                "automatically."
            ),
            "source_metavar": "LEGACY_WORKSPACE",
            "source_help": (
                "Existing unstamped legacy workspace without the current identity "
                "marker."
            ),
            "destination_metavar": "NEW_WORKSPACE",
            "destination_help": (
                "New managed workspace directory outside LEGACY_WORKSPACE; it must "
                "not already exist and its parent directory must already exist."
            ),
        },
        "enable-reviewed-dispatch": {
            "summary": "enable dispatch after manual queue reconciliation",
            "description": (
                "Enable outbound dispatch on a restored live workspace after manual "
                "queue reconciliation. RESTORED_WORKSPACE is an existing managed "
                "workspace created by restore or migrate-legacy, not the backup "
                f"snapshot. Stop {writers} on the restored workspace first. The "
                "--after-manual-reconciliation flag only confirms your manual review; "
                "this command does not reconcile the queue or replay unresolved "
                "messages and refuses if unresolved jobs remain."
            ),
            "source_metavar": "RESTORED_WORKSPACE",
            "source_help": (
                "Existing restored or migrated live workspace whose queue was "
                "manually reviewed."
            ),
        },
    }
    for name, details in command_help.items():
        cmd = cmds.add_parser(
            name,
            help=details["summary"],
            description=details["description"],
        )
        cmd.add_argument(
            "source",
            type=Path,
            metavar=details["source_metavar"],
            help=details["source_help"],
        )
        if "destination_metavar" in details:
            cmd.add_argument(
                "destination",
                type=Path,
                metavar=details["destination_metavar"],
                help=details["destination_help"],
            )
        if name=="enable-reviewed-dispatch":
            cmd.add_argument(
                "--after-manual-reconciliation",
                action="store_true",
                required=True,
                help=(
                    "Confirm the restored queue has been manually reviewed and "
                    "reconciled. This flag does not reconcile the queue or replay "
                    "unresolved messages."
                ),
            )
        if name in ("backup","migrate-legacy"):
            cmd.add_argument(
                "--offline",
                action="store_true",
                required=True,
                help=(
                    f"Confirm {writers} are stopped. This flag is only an operator "
                    "acknowledgement; it does not stop processes automatically."
                ),
            )
    a=p.parse_args(argv)
    try:
        if a.cmd=="init": initialize(a.source)
        elif a.cmd=="check":
            with lease(a.source,True): verify_data(a.source,wsid(a.source))
        elif a.cmd=="verify": require_manifest(a.source)
        elif a.cmd=="backup": backup(a.source,a.destination)
        elif a.cmd=="restore": restore(a.source,a.destination)
        elif a.cmd=="migrate-legacy": migrate_legacy(a.source,a.destination)
        else: enable_reconciled_dispatch(a.source)
    except (OSError,sqlite3.Error,RuntimeError,ValueError) as exc:
        print(f"GrowthSent recovery refused: {exc}",file=sys.stderr); return 1
    print(a.cmd+" OK"+("; outbound dispatch paused" if a.cmd in ("restore","migrate-legacy") else ""))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
