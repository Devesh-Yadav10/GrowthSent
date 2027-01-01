"""Owner-only persisted mailbox and queue quota counters."""
import sqlite3
from fastapi import APIRouter, Depends, HTTPException, Request
from .api import PREFIX, OwnerRoute, project_for_owner
from .mail_store import MAX_QUOTA, NATIVE_FOLDERS
from .mail_outbound import MAX_PENDING_BYTES
from .storage import StorageUnavailable

router = APIRouter(prefix=f"{PREFIX}/projects/{{project_id}}/mail",
                   route_class=OwnerRoute, tags=["Project webmail usage"])

@router.get("/storage")
def storage_usage(request: Request, project: dict = Depends(project_for_owner)):
    store = getattr(request.app.state, "mail_store", None)
    if store is None:
        raise HTTPException(503, "Mail storage is unavailable")
    pid = project["id"]
    if hasattr(store, "storage_usage"):
        usage = store.storage_usage(pid)
        # Mongo's webmail adapter exposes persisted accounting. Do not turn a
        # missing queue counter into a synthetic zero.
        return {
            "scope": "project",
            "used_bytes": usage["used_bytes"],
            "limit_bytes": usage["limit_bytes"],
            "queued_bytes": usage.get("queued_bytes"),
            "queued_limit_bytes": usage.get("queued_limit_bytes"),
        }
    # SQLite uses the same byte_size and pending-raw quantities as writes.
    with store._db() as db:
        db.execute("BEGIN")
        used = db.execute("SELECT COALESCE(SUM(byte_size),0) FROM mail_messages WHERE project_id=?",
                          (pid,)).fetchone()[0]
        queued = db.execute("SELECT COALESCE(SUM(length(raw)),0) FROM gs_mail_outbox WHERE project=?",
                            (pid,)).fetchone()[0]
    return {"scope":"project", "used_bytes":used, "limit_bytes":MAX_QUOTA,
            "queued_bytes":queued, "queued_limit_bytes":MAX_PENDING_BYTES}

@router.get("/folders")
def folder_counts(request: Request, project: dict = Depends(project_for_owner)):
    store = getattr(request.app.state, "mail_store", None)
    if store is None or not hasattr(store, "folder_counts"):
        raise HTTPException(503, "Mail storage is unavailable")
    try:
        counts = store.folder_counts(project["id"])
    except (StorageUnavailable, sqlite3.Error):
        raise HTTPException(503, "Mail storage is unavailable") from None
    if not isinstance(counts, dict) or set(counts) != set(NATIVE_FOLDERS):
        raise HTTPException(503, "Mail storage is unavailable")
    return {"scope": "project", "folders": {name: counts[name] for name in NATIVE_FOLDERS}}
