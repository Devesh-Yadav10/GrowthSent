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

def hosted_page_url(catalog, project_id):
    if not isinstance(project_id, str) or not re.fullmatch(r"[a-f0-9]{32}", project_id):
        return None
    # Only the deployment-configured canonical base qualifies. Never use a
    # client-supplied host, Origin or grant field to build this URL.
    base = getattr(catalog, "hosted_support_base", None)
    return base + "/p/" + project_id + "/full/" if base else None


def _host_row(db, pid):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='hosted_support_pages'").fetchone():
        return None
    return db.execute("SELECT url,epoch FROM hosted_support_pages WHERE project_id=?", (pid,)).fetchone()


def hosted_binding(catalog, pid):
    url=hosted_page_url(catalog,pid)
    if not url:return None
    with catalog._db() as db:
        db.execute("BEGIN")
        b=binding(db,pid)
        h=_host_row(db,pid)
        if not b or b["page"] or not h or h["url"]!=url or h["epoch"]!=b["epoch"]:
            return None
        return url, b["epoch"]


def _target(catalog, pid, b):
    return b["page"] if b["page"] and b["app"]!=b["page"] else (
        hosted_page_url(catalog, pid) if not b["page"] else None
    )


def issue(catalog, owner, project_id, mode, fingerprint):
    if mode not in ("overlay","overlay_and_page") or not re.fullmatch("[a-f0-9]{64}",fingerprint):
        return None
    raw=secrets.token_urlsafe(32)
    with catalog._db() as db:
        db.execute("BEGIN IMMEDIATE")
        b=binding(db,project_id)
        if not b or b["owner_id"]!=owner or (mode=="overlay_and_page" and not _target(catalog,project_id,b)):
            return None
        db.execute("DELETE FROM install_grants WHERE expires_at<=?", (int(time.time()),))
        db.execute("INSERT INTO install_grants VALUES(?,?,?,?,?,?)", (hashlib.sha256(raw.encode()).hexdigest(),project_id,b["epoch"],mode,fingerprint,int(time.time())+600))
    return raw

def consume(catalog, project_id, raw, plan):
    if not isinstance(raw,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",raw): return False
    with catalog._db() as db:
        db.execute("BEGIN IMMEDIATE")
        b=binding(db,project_id)
        if not b or plan["app_origin"]!=b["app"]:return False
        dual=plan["mode"]=="overlay_and_page"
        page=_target(catalog,project_id,b) if dual else None
        if dual and not page or plan.get("support_origin")!=page:return False
        used=db.execute("DELETE FROM install_grants WHERE digest=? AND project_id=? AND epoch=? AND mode=? AND fingerprint=? AND expires_at>?",
                     (hashlib.sha256(raw.encode()).hexdigest(),project_id,b["epoch"],plan["mode"],plan["fingerprint"],int(time.time()))).rowcount
        if not used:return False
        current=_host_row(db,project_id)
        target=page if dual and not b["page"] else None
        active=current["url"] if current and current["epoch"]==b["epoch"] else None
        if target!=active:
            # Rotate the audience even on disable/reenable of the same URL.
            epoch=b["epoch"]+1
            db.execute("INSERT INTO binding_epochs VALUES(?,?) ON CONFLICT(project_id) DO UPDATE SET epoch=excluded.epoch",(project_id,epoch))
            db.execute("CREATE TABLE IF NOT EXISTS hosted_support_pages(project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,url TEXT NOT NULL,epoch INTEGER NOT NULL)")
            if target:
                db.execute("INSERT INTO hosted_support_pages VALUES(?,?,?) ON CONFLICT(project_id) DO UPDATE SET url=excluded.url,epoch=excluded.epoch",(project_id,target,epoch))
            else:
                db.execute("DELETE FROM hosted_support_pages WHERE project_id=?",(project_id,))
        return True
