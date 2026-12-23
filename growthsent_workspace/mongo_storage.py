"""Native MongoDB support repositories. No local SQLite fallback in Atlas mode."""
from __future__ import annotations

import hashlib
import os
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from uuid import uuid4
from urllib.parse import urlsplit

from fastapi import HTTPException
from pymongo import MongoClient, ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from relaydesk import operations as op
from relaydesk.security import make_token, token_hash
from relaydesk.store import SourceActionConflict, _now, _MAIL_COPY_LIMIT, _SUPPORT_SPACES
from .catalog import SESSION_SECONDS, _email, _derive, _digest, _ITERATIONS, _project_fields, _ID
from .storage import StorageUnavailable
from growthsent_mcp.service import _origin

from . import mongo_mail, grants

VERSION = 2
IDENTITY = "growthsent-support-v1"
COLLECTIONS = ("workspace_identity", "users", "sessions", "projects", "install_grants", "threads",
               "messages", "guest_access", "guest_handoffs", "operation_receipts")
PROJECT_FIELDS = ("id", "name", "origin", "created_at")
THREAD_FIELDS = ("id", "space", "subject", "name", "source_path", "status", "created_at", "updated_at", "source_kind")
MESSAGE_FIELDS = ("id", "author", "body", "created_at", "kind")

INDEXES = [
    ("users",[("email",1)],{"unique":True}),
    ("sessions",[("digest",1)],{"unique":True}),
    ("sessions",[("expires",1)],{"expireAfterSeconds":0}),
    ("projects",[("owner_id",1),("name_key",1)],{"unique":True}),
    ("projects",[("owner_id",1),("created_at",-1),("id",-1)],{}),
    ("projects",[("support_origin",1)],{"unique":True,"partialFilterExpression":{"support_origin":{"$type":"string"}}}),
    ("install_grants",[("digest",1)],{"unique":True}),
    ("install_grants",[("expires",1)],{"expireAfterSeconds":0}),
    ("threads",[("project_id",1),("id",1)],{"unique":True}),
    ("threads",[("project_id",1),("updated_at",-1),("id",-1)],{}),
    ("threads",[("project_id",1),("space",1),("updated_at",-1),("id",-1)],{}),
    ("threads",[("project_id",1),("status",1),("updated_at",-1),("id",-1)],{}),
    ("threads",[("project_id",1),("mail_message_id",1)],{"unique":True,"partialFilterExpression":{"mail_message_id":{"$type":"string"}}}),
    ("messages",[("project_id",1),("thread_id",1),("sequence",1)],{"unique":True}),
    ("guest_access",[("project_id",1),("thread_id",1),("digest",1)],{"unique":True}),
    ("guest_access",[("expires",1)],{"expireAfterSeconds":0}),
    ("guest_handoffs",[("digest",1)],{"unique":True}),
    ("guest_handoffs",[("project_id",1),("thread_id",1)],{}),
    ("guest_handoffs",[("expires",1)],{"expireAfterSeconds":0}),
    ("operation_receipts",[("project_id",1),("scope",1),("operation",1)],{"unique":True}),
]


SUPPORT_COLLECTIONS=COLLECTIONS
SUPPORT_INDEXES=INDEXES
COLLECTIONS=SUPPORT_COLLECTIONS+mongo_mail.COLLECTIONS
INDEXES=SUPPORT_INDEXES+mongo_mail.INDEXES

def _pick(row, fields):
    return {k:row[k] for k in fields} if row else None


def _deadline(seconds):
    return datetime.now(timezone.utc) + timedelta(seconds=seconds)


def _timestamp(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc)


class MongoStorage:
    """One shared client per FastAPI process; explicit initialization only."""
    def __init__(self, uri, database="GrowthSent", *, require_initialized=True, search_mode=None):
        self.search_mode = search_mode if search_mode is not None else os.environ.get("GROWTHSENT_SEARCH_MODE", "local")
        if self.search_mode not in ("local", "atlas"):
            raise ValueError("Invalid GrowthSent search mode.")
        if not uri or not uri.startswith(("mongodb://","mongodb+srv://")):
            raise ValueError("Set a MongoDB URI using protected environment configuration.")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,62}", database) or database in {"admin","local","config"}:
            raise ValueError("Choose a dedicated application database.")
        # Small initial pilot, a single long-lived process. Bound server
        # selection time to avoid requests hanging when Atlas is unreachable.
        self.client = MongoClient(uri, serverSelectionTimeoutMS=5000, tz_aware=True)
        self.db = self.client.get_database(database, write_concern=WriteConcern("majority"))
        try:
            if require_initialized:
                self.readiness(verify_indexes=True)
        except Exception:
            self.client.close()
            raise

    def close(self):
        self.client.close()

    def readiness(self, *, verify_indexes=False):
        try:
            self.client.admin.command("ping")
            meta = self.db.workspace_identity.find_one({"_id": IDENTITY})
            if not meta or meta.get("version") != VERSION or not meta.get("ready"):
                raise StorageUnavailable("Mongo workspace has not been explicitly initialized.")
            if not set(COLLECTIONS).issubset(self.db.list_collection_names()):
                raise StorageUnavailable("Mongo workspace collection inventory is incomplete.")
            if verify_indexes:
                for name, keys, options in INDEXES:
                    indexes=self.db[name].index_information().values()
                    if not any(list(x["key"]) == keys and all(x.get(k)==v for k,v in options.items()) for x in indexes):
                        raise StorageUnavailable("Required Mongo index is missing or has incorrect options.")
        except PyMongoError:
            raise StorageUnavailable("Mongo workspace unavailable.") from None

    def initialize(self, *, allowed_existing=frozenset()):
        # Reject an existing application namespace; no silent adoption or destructive reset.
        if set(self.db.list_collection_names()) - set(allowed_existing) or set(allowed_existing).intersection(COLLECTIONS):
            raise StorageUnavailable("Initialization requires an empty Mongo database, excluding explicitly preserved unrelated collections.")
        for name in COLLECTIONS:
            self.db.create_collection(name)
        d=self.db
        for name, keys, options in INDEXES:
            d[name].create_index(keys, **options)
        d.workspace_identity.insert_one({"_id":IDENTITY,"version":VERSION,"ready":True})
        self.readiness(verify_indexes=True)

    def upgrade_mail(self):
        """Non-destructive/resumable v1->v2 DDL. Run offline, after a backup."""
        d=self.db; meta=d.workspace_identity.find_one({"_id":IDENTITY})
        if meta and meta.get("version")==VERSION:
            return self.readiness(verify_indexes=True)
        if not meta or meta.get("version")!=1 or not meta.get("ready"):
            raise StorageUnavailable("Expected a ready v1 support workspace")
        names=set(d.list_collection_names())
        if not set(SUPPORT_COLLECTIONS).issubset(names):
            raise StorageUnavailable("Original support collection inventory incomplete")
        for name,keys,opts in SUPPORT_INDEXES:
            if not any(list(x["key"])==keys and all(x.get(k)==v for k,v in opts.items()) for x in d[name].index_information().values()):
                raise StorageUnavailable("Original support indexes incomplete")
        if not meta.get("mail_migration"):
            if names.intersection(mongo_mail.COLLECTIONS):
                raise StorageUnavailable("Unexpected mail collections; refusing adoption")
            d.workspace_identity.update_one({"_id":IDENTITY,"version":1},{"$set":{"mail_migration":"v2"}})
        elif meta["mail_migration"]!="v2":
            raise StorageUnavailable("Unexpected migration marker")
        for name in mongo_mail.COLLECTIONS:
            if name not in names:d.create_collection(name)
        for name,keys,opts in mongo_mail.INDEXES:d[name].create_index(keys,**opts)
        d.workspace_identity.update_one({"_id":IDENTITY,"version":1,"mail_migration":"v2"},
            {"$set":{"version":VERSION},"$unset":{"mail_migration":""}})
        self.readiness(verify_indexes=True)

    def transaction(self, callback):
        # Every state mutation uses a replica-set transaction and majority
        # commit. Retry only using PyMongo's transaction error handling.
        try:
            with self.client.start_session() as session:
                return session.with_transaction(callback, read_concern=ReadConcern("snapshot"),
                                                write_concern=WriteConcern("majority"))
        except DuplicateKeyError:
            raise
        except PyMongoError:
            raise StorageUnavailable("Mongo transaction unavailable.") from None


class MongoCatalog:
    def __init__(self, storage):
        self.storage=storage
        self.db=storage.db

    def add_user(self,email,password):
        address=_email(email)
        if not isinstance(password,str) or not 12<=len(password)<=1024:
            raise ValueError("Use a password of 12 to 1024 characters.")
        uid=uuid4().hex; salt=secrets.token_bytes(16)
        try:
            self.db.users.insert_one({"_id":uid,"id":uid,"email":address,"salt":salt,"iterations":_ITERATIONS,
                                      "password_hash":_derive(password,salt,_ITERATIONS)})
        except DuplicateKeyError:
            raise ValueError("An account with that email already exists.") from None
        return {"id":uid,"email":address}

    def enroll_clerk(self, issuer, subject):
        # Never link by email or mutable profile data. Each issuer/subject
        # receives a deterministic internal identity and private workspace.
        uid=hashlib.sha256(("growthsent-clerk-v1\x00"+issuer+"\x00"+subject).encode()).hexdigest()[:32]
        identity={"_id":uid,"external_issuer":issuer,"external_subject":subject}
        try:
            self.db.users.update_one(identity,{"$setOnInsert":{"id":uid,"email":uid+"@identity.invalid",
                "salt":secrets.token_bytes(16),"iterations":_ITERATIONS,"password_hash":secrets.token_bytes(32)}},upsert=True)
        except DuplicateKeyError:
            # A competing valid enrollment may win; a conflicting preexisting
            # local account or different issuer/subject must never be adopted.
            pass
        row=self.db.users.find_one(identity,{"id":1,"email":1})
        if not row:
            raise HTTPException(409,"Founder identity conflict.")
        return _pick(row,("id","email"))

    def login(self,email,password):
        try: address=_email(email)
        except ValueError: return None
        if not isinstance(password,str) or not 1<=len(password)<=1024: return None
        row=self.db.users.find_one({"email":address})
        digest=_derive(password,row["salt"] if row else bytes(16),row["iterations"] if row else _ITERATIONS)
        if not hmac.compare_digest(digest,row["password_hash"] if row else bytes(32)) or not row or row.get("external_issuer"): return None
        token=secrets.token_urlsafe(32)
        self.db.sessions.insert_one({"digest":_digest(token),"user_id":row["id"],"expires":_deadline(SESSION_SECONDS)})
        return {"user":_pick(row,("id","email")),"token":token}

    def user_by_id(self, user_id):
        return _pick(self.db.users.find_one({"_id":user_id}, {"id":1,"email":1}), ("id","email"))

    def session_user(self,token):
        digest=_digest(token)
        if digest is None: return None
        row=self.db.sessions.find_one({"digest":digest,"expires":{"$gt":_deadline(0)}})
        return _pick(self.db.users.find_one({"_id":row["user_id"]}),("id","email")) if row else None

    def logout(self,token):
        digest=_digest(token)
        if digest is not None: self.db.sessions.delete_one({"digest":digest})

    def list_projects(self,user_id):
        return [_pick(r,PROJECT_FIELDS) for r in self.db.projects.find({"owner_id":user_id}).sort([("created_at",-1),("id",-1)])]

    def create_project(self,user_id,name,origin):
        name,key,origin=_project_fields(name,origin)
        if not self.db.users.find_one({"_id":user_id},{"_id":1}): raise ValueError("Unknown founder account.")
        uid=uuid4().hex
        row={"_id":uid,"id":uid,"owner_id":user_id,"name":name,"name_key":key,"origin":origin,
             "created_at":_now(),"epoch":0,"write_version":0}
        try: self.db.projects.insert_one(row)
        except DuplicateKeyError: raise ValueError("A project with that name already exists.") from None
        return _pick(row,PROJECT_FIELDS)

    def get_project(self,user_id,project_id):
        return _pick(self.db.projects.find_one({"_id":project_id,"owner_id":user_id}),PROJECT_FIELDS)

    def public_project(self,project_id):
        if not isinstance(project_id,str) or not _ID.fullmatch(project_id):return None
        return _pick(self.db.projects.find_one({"_id":project_id}),PROJECT_FIELDS)

    def update_project(self,user_id,project_id,name,origin):
        name,key,origin=_project_fields(name,origin)
        def change(s):
            q={"_id":project_id,"owner_id":user_id}
            row=self.db.projects.find_one(q,session=s)
            if not row: return None
            update={"$set":{"name":name,"name_key":key,"origin":origin},"$inc":{"write_version":1,"epoch":int(row["origin"]!=origin)}}
            return _pick(self.db.projects.find_one_and_update(q,update,return_document=ReturnDocument.AFTER,session=s),PROJECT_FIELDS)
        try:return self.storage.transaction(change)
        except DuplicateKeyError:raise ValueError("A project with that name already exists.") from None

    def register_support_page(self,project_id,origin):
        if not isinstance(project_id,str) or not _ID.fullmatch(project_id):raise ValueError("Use the project's canonical ID.")
        origin=_origin(origin); u=urlsplit(origin)
        if u.scheme=="https":
            if u.port is not None or not re.fullmatch(r"qa\.(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}",u.hostname or ""):
                raise ValueError("Use a verified HTTPS qa.example.com origin with no port.")
        elif u.hostname!="127.0.0.1" or not u.port:raise ValueError("Local preview uses an explicit 127.0.0.1 port.")
        def change(s):
            row=self.db.projects.find_one({"_id":project_id},session=s)
            if not row or row["origin"]==origin:raise ValueError("Choose an existing project and a separate support origin.")
            self.db.projects.update_one({"_id":project_id},{"$set":{"support_origin":origin},
                "$inc":{"write_version":1,"epoch":int(row.get("support_origin")!=origin)}},session=s)
        try:self.storage.transaction(change)
        except DuplicateKeyError:raise ValueError("That support origin is already assigned.") from None
        return origin

    def support_binding(self,project_id):
        row=self.db.projects.find_one({"_id":project_id})
        if not row or not row.get("support_origin") or row["origin"]==row["support_origin"]:return None
        return row["support_origin"],row["epoch"]

    def support_page(self,project_id):
        b=self.support_binding(project_id)
        return b[0] if b else None

    hosted_page_url = grants.hosted_page_url

    def hosted_binding(self,project_id):
        url=self.hosted_page_url(project_id)
        if not url:return None
        row=self.db.projects.find_one({"_id":project_id},{"hosted_url":1,"hosted_epoch":1,"epoch":1,"support_origin":1})
        if not row or row.get("support_origin") or row.get("hosted_url")!=url or row.get("hosted_epoch")!=row["epoch"]:
            return None
        return url,row["epoch"]

    def _support_target(self,row):
        custom=row.get("support_origin")
        if custom:return custom if custom!=row["origin"] else None
        return self.hosted_page_url(row["_id"])

    def issue_install_grant(self,owner,project_id,mode,fingerprint):
        if mode not in ("overlay","overlay_and_page") or not re.fullmatch("[a-f0-9]{64}",fingerprint):return None
        raw=secrets.token_urlsafe(32)
        def issue(s):
            row=self.db.projects.find_one({"_id":project_id,"owner_id":owner},session=s)
            if not row or (mode=="overlay_and_page" and not self._support_target(row)):return None
            self.db.projects.update_one({"_id":project_id},{"$inc":{"write_version":1}},session=s)
            self.db.install_grants.insert_one({"digest":hashlib.sha256(raw.encode()).hexdigest(),"project_id":project_id,
                   "epoch":row["epoch"],"mode":mode,"fingerprint":fingerprint,"expires":_deadline(600)},session=s)
            return raw
        return self.storage.transaction(issue)

    def consume_install_grant(self,project_id,raw,plan):
        if not isinstance(raw,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",raw):return False
        def consume(s):
            row=self.db.projects.find_one({"_id":project_id},session=s)
            if not row or plan["app_origin"]!=row["origin"]:return False
            dual=plan["mode"]=="overlay_and_page"
            page=self._support_target(row) if dual else None
            if (dual and not page) or plan.get("support_origin")!=page:return False
            used=self.db.install_grants.delete_one({"digest":hashlib.sha256(raw.encode()).hexdigest(),"project_id":project_id,
                "epoch":row["epoch"],"mode":plan["mode"],"fingerprint":plan["fingerprint"],"expires":{"$gt":_deadline(0)}},session=s).deleted_count
            if not used:return False
            active=row.get("hosted_url") if row.get("hosted_epoch")==row["epoch"] else None
            target=page if dual and not row.get("support_origin") else None
            update={"$inc":{"write_version":1}}
            if active!=target:
                update["$inc"]["epoch"]=1
                if target: update["$set"]={"hosted_url":target,"hosted_epoch":row["epoch"]+1}
                else: update["$unset"]={"hosted_url":"","hosted_epoch":""}
            self.db.projects.update_one({"_id":project_id},update,session=s)
            return True
        return self.storage.transaction(consume)

    def thread_store(self,project_id):
        if self.public_project(project_id) is None:raise ValueError("Unknown project.")
        return MongoThreadStore(self.storage,project_id)


class MongoThreadStore:
    """Every filter carries project_id. Replies/receipts/token revocation share transactions."""
    def __init__(self,storage,project_id):
        self.storage=storage; self.db=storage.db; self.project_id=project_id

    def _q(self,**kw):
        return {"project_id":self.project_id,**kw}

    def _guest(self,s,tid,digest,audience=""):
        return self.db.guest_access.find_one(self._q(thread_id=tid,digest=digest,audience=audience,
                                                    expires={"$gt":_timestamp(op.now())}),session=s)

    def _thread(self,s,tid,digest=None,audience=""):
        if digest is not None and not self._guest(s,tid,digest,audience):return None
        row=self.db.threads.find_one(self._q(id=tid),session=s)
        if digest is not None and row and row["source_kind"]!="widget":return None
        return row

    def _detail(self,s,row,*,owner=False):
        if row is None:return None
        detail=_pick(row,THREAD_FIELDS)
        # Keep annotation rows outside the visitor transcript, including when
        # rolling back to a release which didn't understand private notes.
        key = {"$in":[row["id"], "note:"+row["id"]]} if owner and row["source_kind"]=="widget" else row["id"]
        detail["messages"]=[_pick(m,MESSAGE_FIELDS) for m in self.db.messages.find(
            self._q(thread_id=key),session=s).sort("sequence",1)]
        if row["source_kind"]=="email":detail["email_source"]=row["email_source"]
        return detail

    def _lock_thread(self,s,tid):
        # Force same-document contention between concurrent reply/status/revoke/mint.
        return self.db.threads.find_one_and_update(self._q(id=tid),{"$inc":{"write_version":1}},
                                                  session=s,return_document=ReturnDocument.AFTER)

    def _receipt(self,s,scope,key,payload):
        if not key:return None
        row=self.db.operation_receipts.find_one(self._q(scope=scope,operation=key),session=s)
        if row and row["payload_hash"]!=op.fingerprint(payload):
            raise HTTPException(409,"This operation was already used with different content")
        return row["thread_id"] if row else None

    def _remember(self,s,scope,key,payload,tid):
        if key:self.db.operation_receipts.insert_one(self._q(scope=scope,operation=key,payload_hash=op.fingerprint(payload),thread_id=tid),session=s)

    def _message(self,s,tid,seq,author,body,stamp,kind):
        self.db.messages.insert_one(self._q(id=uuid4().hex,thread_id=tid,sequence=seq,
            author=author,body=body,created_at=stamp,kind=kind),session=s)

    def _new(self,s,tid,space,subject,name,source_path,stamp,**kw):
        self.db.threads.insert_one(self._q(id=tid,space=space,subject=subject,name=name,source_path=source_path,
                     status="open",created_at=stamp,updated_at=stamp,sequence=1,write_version=0,**kw),session=s)

    def create_thread(self,space,subject,name,body,source_path,token_hash,*,operation_key=None,audience=""):
        payload=[space,subject,name,body,source_path,token_hash,audience]; tid=uuid4().hex
        def create(s):
            # Serialize distinct intakes only when competing for same project.
            # Avoid duplicate receipt races without a cross-tenant global lock.
            self.db.projects.update_one({"_id":self.project_id},{"$inc":{"write_version":1}},session=s)
            previous=self._receipt(s,"intake",operation_key,payload)
            if previous:return self._detail(s,self._thread(s,previous,token_hash,audience))
            stamp=_now()
            today,tomorrow,retry=op.intake_window(stamp)
            # The project write above forces a transaction retry between concurrent
            # admissions. Bound the scan by project, the existing updated_at index and cap.
            q=self._q(source_kind="widget",created_at={"$gte":today,"$lt":tomorrow},updated_at={"$gte":today})
            if self.db.threads.count_documents(q,limit=op.DAILY_VISITOR_THREADS,session=s)>=op.DAILY_VISITOR_THREADS:
                raise op.intake_quota_exceeded(retry)
            self._new(s,tid,space,subject,name,source_path,stamp,source_kind="widget")
            self.db.guest_access.insert_one(self._q(thread_id=tid,digest=token_hash,
                expires=_timestamp(op.now()+op.GUEST_TTL),audience=audience),session=s)
            self._remember(s,"intake",operation_key,payload,tid)
            self._message(s,tid,1,"visitor",body,stamp,"reply")
            return self._detail(s,self._thread(s,tid,token_hash,audience))
        return self.storage.transaction(create)

    def create_mail_ticket(self,mail_message_id,*,space,subject,sender,body):
        if not mail_message_id or space not in ("apps","billing","privacy","bugs","general"):raise ValueError("Invalid email ticket")
        def create(s):
            self.db.projects.update_one({"_id":self.project_id},{"$inc":{"write_version":1}},session=s)
            existing=self.db.threads.find_one(self._q(mail_message_id=mail_message_id),session=s)
            if existing:
                if existing["space"]!=space:raise SourceActionConflict("Email was already filed in a different space")
                return self._detail(s,existing),False
            tid=uuid4().hex; stamp=_now(); original=body or ""; snapshot=original[:_MAIL_COPY_LIMIT]
            self._new(s,tid,space,subject,sender,None,stamp,source_kind="email",mail_message_id=mail_message_id,
                      email_source={"message_id":mail_message_id,"sender_verification":"unverified",
                        "attachments_copied":False,"original_text_chars":len(original),"copied_text_chars":len(snapshot),
                        "body_truncated":len(snapshot)<len(original)})
            self._message(s,tid,1,"visitor",snapshot or "(No plain-text body; see the original mail.)",stamp,"imported_email")
            return self._detail(s,self._thread(s,tid)),True
        return self.storage.transaction(create)

    def list_threads(self,space=None,status=None,query=None,limit=50,offset=0):
        if query and self.storage.search_mode == "atlas":
            from .atlas_search import ranked_support
            scope = self._q()
            if space is not None:scope["space"]=space
            if status is not None:scope["status"]=status
            if offset > 10000:raise HTTPException(422,"Refine your search to browse fewer than 10,000 results.")
            # Atlas Search and $unionWith cannot execute in snapshot transactions.
            hits=ranked_support(self.storage,scope,query,limit=max(1,min(int(limit),100)),offset=offset)
            return [_pick(row,THREAD_FIELDS) for row in hits if all(row.get(k)==v for k,v in scope.items())]
        def listing(s):
            q=self._q()
            if space is not None:q["space"]=space
            if status is not None:q["status"]=status
            if query:
                rx={"$regex":re.escape(query),"$options":"i"}
                # Native lookup avoids unbounded distinct ID arrays.
                pipeline=[{"$match":q},{"$lookup":{"from":"messages","let":{"tid":"$id","pid":"$project_id"},
                    "pipeline":[{"$match":{"$expr":{"$and":[{"$eq":["$thread_id","$$tid"]},{"$eq":["$project_id","$$pid"]}]},"body":rx}},
                                {"$limit":1},{"$project":{"_id":1}}],"as":"hit"}},
                    {"$match":{"$or":[{"subject":rx},{"name":rx},{"hit.0":{"$exists":True}}]}},
                    {"$sort":{"updated_at":-1,"id":-1}},{"$skip":max(0,int(offset))},{"$limit":max(1,min(int(limit),100))}]
                rows=self.db.threads.aggregate(pipeline,session=s)
            else:
                rows=self.db.threads.find(q,session=s).sort([("updated_at",-1),("id",-1)]).skip(max(0,int(offset))).limit(max(1,min(int(limit),100)))
            return [_pick(row,THREAD_FIELDS) for row in rows] if int(limit)>0 else []
        return self.storage.transaction(listing)

    def get_thread(self,thread_id,token_hash=None,*,audience=""):
        return self.storage.transaction(lambda s:self._detail(s,self._thread(s,thread_id,token_hash,audience),owner=token_hash is None))

    def add_message(self,thread_id,author,body,token_hash=None,*,internal_note=False,operation_key=None,audience=""):
        def add(s):
            # Check access before touching thread, then lock for a consistent decision.
            row=self._thread(s,thread_id,token_hash,audience)
            if row is None:return None
            row=self._lock_thread(s,thread_id)
            if (row["source_kind"]=="email")!=internal_note or (internal_note and (author!="owner" or token_hash is not None)):
                raise SourceActionConflict("Imported email accepts internal notes only; widget conversations accept replies only")
            scope=f"{'note' if internal_note else 'reply'}:{author}:{thread_id}:{token_hash or 'owner'}"
            if self._receipt(s,scope,operation_key,body):return self._detail(s,row,owner=token_hash is None)
            if row["status"]=="closed":raise ValueError("closed")
            if author not in ("visitor","owner") or (token_hash is not None and author!="visitor"):raise ValueError("invalid author")
            if author=="visitor" and self.db.messages.count_documents(
                    self._q(thread_id=thread_id,author="visitor"),limit=op.VISITOR_MESSAGES_PER_THREAD,
                    session=s)>=op.VISITOR_MESSAGES_PER_THREAD:
                raise op.reply_quota_exceeded()
            stamp=_now()
            self._remember(s,scope,operation_key,body,thread_id)
            self._message(s,thread_id,row["sequence"]+1,author,body,stamp,"internal_note" if internal_note else "reply")
            self.db.threads.update_one(self._q(id=thread_id),{"$inc":{"sequence":1},"$set":{"updated_at":stamp}},session=s)
            return self._detail(s,self._thread(s,thread_id,token_hash,audience),owner=token_hash is None)
        return self.storage.transaction(add)

    def add_private_note(self,thread_id,body,*,operation_key=None):
        def add(s):
            row=self._lock_thread(s,thread_id)
            if row is None:return None
            if row["source_kind"]!="widget":
                raise SourceActionConflict("Use the imported email note action for this conversation")
            scope="private-note:"+thread_id
            if not self._receipt(s,scope,operation_key,body):
                if row["status"]=="closed":raise ValueError("closed")
                self._remember(s,scope,operation_key,body,thread_id)
                self._message(s,"note:"+thread_id,row["sequence"]+1,"owner",body,_now(),"internal_note")
                self.db.threads.update_one(self._q(id=thread_id),{"$inc":{"sequence":1}},session=s)
            return self._detail(s,row,owner=True)
        return self.storage.transaction(add)

    def set_space(self,thread_id,space):
        if space not in _SUPPORT_SPACES:raise ValueError("invalid space")
        def change(s):
            row=self._lock_thread(s,thread_id)
            if row is None:return None
            if row["source_kind"]!="widget":raise SourceActionConflict("Imported email keeps its original filing space")
            if row["space"]!=space:
                self.db.threads.update_one(self._q(id=thread_id),{"$set":{"space":space,"updated_at":_now()}},session=s)
            return self._detail(s,self._thread(s,thread_id),owner=True)
        return self.storage.transaction(change)

    def set_status(self,thread_id,status):
        if status not in ("open","closed"):raise ValueError("invalid status")
        def update(s):
            row=self._lock_thread(s,thread_id)
            if row and row["status"]!=status:
                self.db.threads.update_one(self._q(id=thread_id),{"$set":{"status":status,"updated_at":_now()}},session=s)
            return self._detail(s,self._thread(s,thread_id),owner=True)
        return self.storage.transaction(update)

    def revoke_guest(self,thread_id):
        def revoke(s):
            if not self._lock_thread(s,thread_id):return None
            self.db.guest_access.delete_many(self._q(thread_id=thread_id),session=s)
            self.db.guest_handoffs.delete_many(self._q(thread_id=thread_id),session=s)
            return {"revoked":True}
        return self.storage.transaction(revoke)

    def mint_handoff(self,thread_id,issuer,audience):
        raw=make_token()
        def mint(s):
            if not self._thread(s,thread_id,issuer):return None
            self._lock_thread(s,thread_id)
            self.db.guest_handoffs.insert_one(self._q(digest=token_hash(raw),thread_id=thread_id,issuer=issuer,
                audience=audience,expires=_timestamp(op.now()+op.HANDOFF_TTL)),session=s)
            return raw
        return self.storage.transaction(mint)

    def redeem_handoff(self,thread_id,code,audience):
        raw=make_token()
        def redeem(s):
            q=self._q(thread_id=thread_id,digest=token_hash(code),audience=audience,expires={"$gt":_timestamp(op.now())})
            row=self.db.guest_handoffs.find_one(q,session=s)
            if not row:return None
            source=self._guest(s,thread_id,row["issuer"])
            if not source:return None
            self._lock_thread(s,thread_id)
            self.db.guest_handoffs.delete_one(q,session=s)
            self.db.guest_access.insert_one(self._q(thread_id=thread_id,digest=token_hash(raw),audience=audience,
                expires=min(source["expires"],_timestamp(op.now()+3600))),session=s)
            return raw
        return self.storage.transaction(redeem)
