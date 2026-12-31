"""Project-private productivity settings and message labels (no network or send)."""
from __future__ import annotations

import argparse
import csv
import io
import json
import sqlite3
from uuid import uuid4

from .mail_store import MailStore, _address, _delivery_address, _field, _now
from .storage import StorageUnavailable

DDL = (
    """CREATE TABLE IF NOT EXISTS mail_tools_settings(
       project_id TEXT PRIMARY KEY, data TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS mail_tools_labels(
       project_id TEXT NOT NULL, label_id TEXT NOT NULL,
       mid TEXT NOT NULL REFERENCES mail_messages(id) ON DELETE CASCADE,
       added_at TEXT NOT NULL, PRIMARY KEY(project_id,label_id,mid))""",
    """CREATE INDEX IF NOT EXISTS mail_tools_label_page
       ON mail_tools_labels(project_id,label_id,added_at DESC,mid DESC)""",
)
SQL_SCHEMA = ";\n".join(DDL) + ";\n"
LIMITS = {"contacts": 1000, "signatures": 40, "templates": 64, "labels": 50}


class CollectionLimit(ValueError):
    pass


IMPORT_ROWS = 100


def contact_rows(text):
    """Parse a bounded CSV without interpreting values as spreadsheet formulas."""
    if len(text.encode("utf-8")) > 65536:
        raise ValueError("CSV too large")
    reader = csv.reader(io.StringIO(text.removeprefix("\ufeff"), newline=""), strict=True)
    try:
        header = [cell.strip().lower() for cell in next(reader, [])]
        if sorted(header) != ["email", "name"]:
            raise ValueError("Expected name and email")
        rows = []
        for row in reader:
            if not row:
                continue
            if len(rows) >= IMPORT_ROWS:
                raise ValueError("Too many contacts")
            rows.append(dict(zip(header, row)) if len(row) == 2 else {})
    except csv.Error as exc:
        raise ValueError("Malformed CSV") from exc
    if not rows:
        raise ValueError("No contacts")
    return rows


def migrate_sqlite(path):
    """Offline idempotent migration; refuses missing/wrong workspace identity."""
    from .recovery import lease
    with lease(path, exclusive=True):
        with MailStore(path)._db(True) as db:
            for sql in DDL:
                db.execute(sql)


def _title(value, limit):
    clean = _field(value, limit).strip()
    if not clean:
        raise ValueError("Empty name")
    return clean


def _contact(fields):
    return {"name": _title(fields["name"], 120), "email": _delivery_address(fields["email"])}


def _text(value, limit):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("Invalid text")
    value = value.replace("\r\n", "\n")
    if any(ord(c) == 127 or (ord(c) < 32 and c not in "\t\n") for c in value):
        raise ValueError("Invalid control character")
    return value


class ProductivityStore:
    def __init__(self, mail, mongo_storage=None):
        self.mail = mail
        self.mongo = mongo_storage

    def _run(self, pid, write, callback):
        # Settings writes (including label assignment and deletion) serialize
        # against one small document per project. No cross-store fallback.
        if self.mongo is not None:
            def run(session):
                c = self.mongo.db.mail_tools_settings
                if write:
                    doc = c.find_one_and_update(
                        {"_id": pid}, {"$inc": {"rev": 1}}, upsert=True,
                        return_document=True, session=session)
                else:
                    doc = c.find_one({"_id": pid}, session=session)
                data = (doc or {}).get("data", {})
                result = callback(data, session)
                if write:
                    c.update_one({"_id": pid}, {"$set": {"data": data}}, session=session)
                return result
            if not write:
                return run(None)
            # A first settings-document upsert can race before the project has
            # preferences. Every callback here has only transactional effects.
            from pymongo.errors import DuplicateKeyError
            for attempt in range(3):
                try:
                    return self.mongo.transaction(run)
                except DuplicateKeyError:
                    if attempt == 2:
                        raise StorageUnavailable("Concurrent preference update; retry.") from None
        try:
            with self.mail._db(write) as db:
                row = db.execute("SELECT data FROM mail_tools_settings WHERE project_id=?", (pid,)).fetchone()
                data = json.loads(row[0]) if row else {}
                result = callback(data, db)
                if write:
                    db.execute("INSERT INTO mail_tools_settings VALUES(?,?) ON CONFLICT(project_id) "
                               "DO UPDATE SET data=excluded.data", (pid, json.dumps(data, ensure_ascii=False)))
                return result
        except sqlite3.OperationalError as exc:
            raise StorageUnavailable("Mailbox productivity storage is unavailable.") from exc

    def items(self, pid, kind, query=""):
        key = "address" if kind == "signatures" else "name"
        query = _field(query, 160).strip().casefold()
        def run(data, tx):
            items = data.get(kind, [])
            if query:
                items = [r for r in items if any(query in str(r.get(k, "")).casefold()
                                                 for k in ("email", "name"))]
            return sorted(items, key=lambda r: (r[key].casefold(), r.get("id", "")))
        return self._run(pid, False, run)

    def import_contacts(self, pid, rows, *, confirm=False):
        # Recheck membership and capacity inside the same transaction as insertion.
        def run(data, tx):
            contacts = data.get("contacts", [])
            seen = {item["email"] for item in contacts}
            results = []
            for fields in rows:
                try:
                    entry = _contact(fields)
                except (KeyError, ValueError):
                    results.append({**fields, "status": "invalid"})
                    continue
                if entry["email"] in seen:
                    status = "duplicate"
                elif len(seen) >= LIMITS["contacts"]:
                    status = "limit"
                else:
                    seen.add(entry["email"])
                    status = "added" if confirm else "ready"
                    if confirm:
                        contacts.append({**entry, "id": uuid4().hex})
                results.append({**entry, "status": status})
            if confirm:
                data["contacts"] = contacts
            return {"rows": results}
        return self._run(pid, confirm, run)

    def save(self, pid, kind, fields, identifier=None):
        if kind not in LIMITS: raise ValueError("Unknown setting")
        if kind == "contacts":
            entry = _contact(fields)
            unique = "email"
        elif kind == "signatures":
            addr = _address(fields["address"])
            owner = self.mail.resolve(addr)
            if not owner or owner["project_id"] != pid: raise PermissionError("Inactive sender")
            entry = {"address": addr, "text": _text(fields["text"], 4000)}
            unique = "address"
        elif kind == "templates":
            entry = {"name": _title(fields["name"], 80), "subject": _field(fields["subject"], 512),
                     "body": _text(fields["body"], 16000)}
            unique = "name"
        else:
            entry = {"name": _title(fields["name"], 48)}
            unique = "name"
        if kind != "signatures":
            entry["id"] = identifier or uuid4().hex
        def run(data, tx):
            rows = data.setdefault(kind, [])
            key = "address" if kind == "signatures" else "id"
            found = next((i for i, r in enumerate(rows) if r[key] == entry[key]), None)
            if identifier is not None and found is None: raise KeyError(identifier)
            # External local parts can be case-sensitive: preserve exact
            # external local part for contact uniqueness, normalize domain only.
            cmp = (lambda v:v) if kind == "contacts" else (lambda v:v.casefold())
            if any(i != found and cmp(r[unique]) == cmp(entry[unique]) for i,r in enumerate(rows)):
                raise ValueError("Duplicate")
            if found is None:
                if len(rows) >= LIMITS[kind]: raise CollectionLimit("Limit reached")
                rows.append(entry)
            else:
                rows[found] = entry
            return entry
        return self._run(pid, True, run)

    def delete(self, pid, kind, identifier):
        key = "address" if kind == "signatures" else "id"
        if kind == "signatures": identifier = _address(identifier)
        def run(data, tx):
            rows = data.get(kind, [])
            kept = [r for r in rows if r[key] != identifier]
            if len(rows) == len(kept): raise KeyError(identifier)
            data[kind] = kept
            if kind == "labels":
                if self.mongo is not None:
                    self.mongo.db.mail_tools_labels.delete_many(
                        {"project_id":pid, "label_id":identifier}, session=tx)
                else:
                    tx.execute("DELETE FROM mail_tools_labels WHERE project_id=? AND label_id=?", (pid,identifier))
            return {}
        return self._run(pid, True, run)

    @staticmethod
    def _require_label(data, lid):
        if not any(r["id"] == lid for r in data.get("labels", [])):
            raise KeyError("Label not found")

    def label_ids(self, pid, lid, limit, offset):
        if not (1 <= limit <= 100 and 0 <= offset <= 100000): raise ValueError("Invalid pagination")
        def run(data, tx):
            self._require_label(data, lid)
            if self.mongo is not None:
                q = self.mongo.db.mail_tools_labels.find(
                    {"project_id":pid, "label_id":lid}, {"mid":1}, session=tx)
                return [r["mid"] for r in q.sort([("added_at",-1), ("mid",-1)]).skip(offset).limit(limit)]
            return [r[0] for r in tx.execute("SELECT mid FROM mail_tools_labels WHERE project_id=? AND label_id=? "
                        "ORDER BY added_at DESC,mid DESC LIMIT ? OFFSET ?", (pid,lid,limit,offset))]
        return self._run(pid, False, run)

    def label_messages(self, pid, lid, limit, offset):
        ids = self.label_ids(pid, lid, limit, offset)
        if not ids: return []
        if self.mongo is not None:
            docs = self.mongo.db.mail_items.find(
                {"project_id":pid, "_id":{"$in":ids}},
                {"text":0, "_id":0, "attachments":0, "raw_size":0})
            by_id = {r["id"]:r for r in docs}
        else:
            # Bounded page, same summary shape as native folder listings.
            # Never load an attachment or full message body for the list view.
            marks = ",".join("?" for _ in ids)
            with self.mail._db() as db:
                rows = db.execute(f"SELECT {self.mail._COLUMNS},substr(body,1,160) AS preview "
                                  f"FROM mail_messages WHERE project_id=? AND id IN ({marks})", (pid,*ids))
                by_id = {r["id"]:self.mail._view(r) for r in rows}
        return [by_id[mid] for mid in ids if mid in by_id]

    def set_membership(self, pid, lid, mids, add):
        def run(data, tx):
            self._require_label(data,lid)
            if self.mongo is not None:
                # Same project mail revision document as MongoMailStore.purge_message.
                # Prevent a concurrent purge from committing before a new assignment.
                self.mongo.db.mail_quota.update_one({"_id":pid}, {"$inc":{"revision":1},
                    "$setOnInsert":{"used_bytes":0}}, upsert=True, session=tx)
            updated, failed = [], []
            for mid in mids:
                if self.mongo is not None:
                    db = self.mongo.db
                    active = db.mail_items.find_one(
                        {"project_id":pid, "_id":mid}, {"_id":1}, session=tx)
                    if active:
                        k = {"project_id":pid, "label_id":lid, "mid":mid}
                        if add:
                            db.mail_tools_labels.update_one(k, {"$setOnInsert":{"added_at":_now()}},
                                                            upsert=True, session=tx)
                        else:
                            db.mail_tools_labels.delete_one(k, session=tx)
                else:
                    active = tx.execute("SELECT 1 FROM mail_messages WHERE project_id=? AND id=?", (pid,mid)).fetchone()
                    if active:
                        if add:
                            tx.execute("INSERT OR IGNORE INTO mail_tools_labels VALUES(?,?,?,?)", (pid,lid,mid,_now()))
                        else:
                            tx.execute("DELETE FROM mail_tools_labels WHERE project_id=? AND label_id=? AND mid=?",
                                       (pid,lid,mid))
                if active: updated.append(mid)
                else: failed.append({"id":mid, "reason":"not_found"})
            return {"updated":updated, "failed":failed}
        return self._run(pid, True, run)

    def bulk(self, pid, ids, action, lid=None):
        if not 1 <= len(ids) <= 100: raise ValueError("Invalid selection")
        mids = list(dict.fromkeys(ids))
        if action in ("add_label", "remove_label"):
            if not lid: raise ValueError("A label is required")
            return self.set_membership(pid,lid,mids,action=="add_label")
        if lid: raise ValueError("Unexpected label")
        changes = {"read":{"is_read":True}, "unread":{"is_read":False}, "star":{"starred":True},
                   "unstar":{"starred":False}, **{k:{"folder":k} for k in ("archive","trash","inbox")}}
        if action not in changes: raise ValueError("Invalid action")
        updated, failed = [], []
        for mid in mids:
            try:
                self.mail.update_message(pid, mid, **changes[action])
            except (KeyError, ValueError) as exc:
                failed.append({"id":mid, "reason":"not_found" if isinstance(exc,KeyError) else "invalid_move"})
            else:
                updated.append(mid)
        return {"updated":updated, "failed":failed}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Offline idempotent upgrade of an existing SQLite workspace")
    parser.add_argument("--data", required=True)
    migrate_sqlite(parser.parse_args().data)
