"""Local owner approvals, and binding epochs for the separate visitor listener."""
import hashlib
import re
import secrets
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS binding_epochs(
 project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
 epoch INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS install_grants(
 digest TEXT PRIMARY KEY, project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
 epoch INTEGER NOT NULL, mode TEXT NOT NULL, fingerprint TEXT NOT NULL, expires_at INTEGER NOT NULL);
"""
for trigger, event, predicate in [
 ("app_change","AFTER UPDATE OF origin ON projects","WHEN NEW.origin <> OLD.origin"),
 ("support_new","AFTER INSERT ON support_pages",""),
 ("support_change","AFTER UPDATE OF origin ON support_pages","WHEN NEW.origin <> OLD.origin"),
 ("support_remove","AFTER DELETE ON support_pages",""),
]:
    key = "NEW.id" if trigger=="app_change" else "OLD.project_id" if trigger=="support_remove" else "NEW.project_id"
    SCHEMA += f"""CREATE TRIGGER IF NOT EXISTS epoch_{trigger} {event} {predicate}
      BEGIN INSERT INTO binding_epochs VALUES ({key},1) ON CONFLICT(project_id) DO UPDATE SET epoch=epoch+1; END;
    """

def binding(db, project_id):
    return db.execute("SELECT p.owner_id,p.origin AS app,s.origin AS page,coalesce(b.epoch,0) AS epoch FROM projects p LEFT JOIN support_pages s ON p.id=s.project_id LEFT JOIN binding_epochs b ON p.id=b.project_id WHERE p.id=?", (project_id,)).fetchone()

def issue(catalog, owner, project_id, mode, fingerprint):
    if mode not in ("overlay","overlay_and_page") or not re.fullmatch("[a-f0-9]{64}",fingerprint):
        return None
    raw=secrets.token_urlsafe(32)
    with catalog._db() as db:
        db.execute("BEGIN IMMEDIATE")
        b=binding(db,project_id)
        if not b or b["owner_id"]!=owner or (mode=="overlay_and_page" and (not b["page"] or b["page"]==b["app"])): return None
        db.execute("DELETE FROM install_grants WHERE expires_at<=?", (int(time.time()),))
        db.execute("INSERT INTO install_grants VALUES(?,?,?,?,?,?)", (hashlib.sha256(raw.encode()).hexdigest(),project_id,b["epoch"],mode,fingerprint,int(time.time())+600))
    return raw

def consume(catalog, project_id, raw, plan):
    if not isinstance(raw,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",raw): return False
    with catalog._db() as db:
        db.execute("BEGIN IMMEDIATE")
        b=binding(db,project_id)
        if (not b or plan["app_origin"]!=b["app"] or (plan["mode"]=="overlay_and_page" and not b["page"])
            or plan.get("support_origin")!=(b["page"] if plan["mode"]=="overlay_and_page" else None)): return False
        return bool(db.execute("DELETE FROM install_grants WHERE digest=? AND project_id=? AND epoch=? AND mode=? AND fingerprint=? AND expires_at>?",
                     (hashlib.sha256(raw.encode()).hexdigest(),project_id,b["epoch"],plan["mode"],plan["fingerprint"],int(time.time()))).rowcount)
