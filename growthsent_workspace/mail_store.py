"""Durable, project-scoped webmail storage. No provider, DNS or network calls.

Only the trusted delivery adapter may call deliver_inbound. Only a trusted
operator/verifier may pass observed TXT records to verify_domain; possession
of the challenge returned to a project owner is NOT evidence of ownership.
The HTTP integration must authenticate the project owner first.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path
from uuid import uuid4
from .storage import checked, wsid

# Separate table preserves compatibility with backed-up v1 mail stores. Missing
# lease support in an old database never activates a public domain.
_DNS_LEASE_TABLE = """CREATE TABLE IF NOT EXISTS mail_dns_leases(
 project_id TEXT NOT NULL, domain TEXT NOT NULL, verified_until INTEGER NOT NULL,
 PRIMARY KEY(project_id,domain), FOREIGN KEY(project_id,domain) REFERENCES mail_domains(project_id,domain))"""
SCHEMA = """
CREATE TABLE IF NOT EXISTS mail_domains(
 project_id TEXT NOT NULL, domain TEXT NOT NULL, txt_value TEXT NOT NULL,
 verified INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
 PRIMARY KEY(project_id,domain));
CREATE UNIQUE INDEX IF NOT EXISTS mail_domain_owner ON mail_domains(domain) WHERE verified=1;
CREATE TABLE IF NOT EXISTS mail_addresses(
 address TEXT PRIMARY KEY, project_id TEXT NOT NULL, domain TEXT NOT NULL,
 mailbox TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('mailbox','alias')),
 created_at TEXT NOT NULL, FOREIGN KEY(project_id,domain) REFERENCES mail_domains(project_id,domain));
CREATE INDEX IF NOT EXISTS mail_addr_project ON mail_addresses(project_id,kind);
CREATE TABLE IF NOT EXISTS mail_messages(
 id TEXT PRIMARY KEY, project_id TEXT NOT NULL, mailbox TEXT NOT NULL,
 direction TEXT NOT NULL CHECK(direction IN ('inbound','outbound','draft')),
 folder TEXT NOT NULL, is_read INTEGER NOT NULL, starred INTEGER NOT NULL DEFAULT 0,
 created_at TEXT NOT NULL, updated_at TEXT NOT NULL, thread_id TEXT NOT NULL,
 subject TEXT NOT NULL, from_addr TEXT NOT NULL, body TEXT NOT NULL, meta TEXT NOT NULL,
 raw BLOB NOT NULL, byte_size INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS mail_folder ON mail_messages(project_id,mailbox,folder,created_at);
CREATE INDEX IF NOT EXISTS mail_project_folder ON mail_messages(project_id,folder,created_at);
CREATE INDEX IF NOT EXISTS mail_thread ON mail_messages(project_id,mailbox,thread_id);
CREATE TABLE IF NOT EXISTS mail_thread_refs(
 project_id TEXT NOT NULL, mailbox TEXT NOT NULL, ref TEXT NOT NULL, thread_id TEXT NOT NULL,
 PRIMARY KEY(project_id,mailbox,ref));
CREATE TABLE IF NOT EXISTS mail_attachments(
 message TEXT NOT NULL REFERENCES mail_messages(id) ON DELETE CASCADE, part INTEGER NOT NULL,
 filename TEXT NOT NULL, content_type TEXT NOT NULL, data BLOB NOT NULL, size INTEGER NOT NULL,
 PRIMARY KEY(message,part));
CREATE TABLE IF NOT EXISTS mail_receipts(
 project_id TEXT NOT NULL, mailbox TEXT NOT NULL, direction TEXT NOT NULL,
 delivery_key TEXT NOT NULL, msg TEXT NOT NULL, digest TEXT NOT NULL,
 PRIMARY KEY(project_id,mailbox,direction,delivery_key));
"""
SCHEMA += "\n"+_DNS_LEASE_TABLE+";\n"
NATIVE_FOLDERS = ("inbox","sent","drafts","archive","spam","trash")
FOLDERS = frozenset(NATIVE_FOLDERS)
MAX_RAW = 16 * 1024 * 1024
MAX_ATTACHMENTS = 48
MAX_TEXT = 2 * 1024 * 1024
MAX_QUOTA = 512 * 1024 * 1024  # per project, raw+body+decoded attachments etc.
_SAFE_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_ATOM = re.compile(r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*")
_REF = re.compile(r"<[^<>\s\x00-\x1f]{1,252}>")
def _now(): return datetime.now(timezone.utc).isoformat(timespec="microseconds")
def _id(): return uuid4().hex
def _domain(v):
    if not isinstance(v,str) or not v.isascii() or v != v.strip(): raise ValueError("Invalid domain")
    v = v.lower()
    if len(v)>253 or "." not in v or not all(_SAFE_LABEL.fullmatch(x) for x in v.split(".")):
        raise ValueError("Invalid domain")
    return v
def _address(v):
    if not isinstance(v,str) or v.count("@")!=1 or len(v)>254 or not v.isascii(): raise ValueError("Invalid address")
    local,dom=v.lower().split("@")
    if len(local)>64 or not _ATOM.fullmatch(local): raise ValueError("Invalid address")
    return local+"@"+_domain(dom)
def _delivery_address(value):
    # Keep the recipient's external local part exactly as supplied, while
    # using the canonical (case-insensitive) address only for hosted lookup.
    canonical=_address(value)
    return value.split("@",1)[0]+"@"+canonical.split("@",1)[1]

def _field(v, limit=998):
    if v is None: return ""
    if not isinstance(v,str) or len(v)>limit or any(ord(ch)<32 or ord(ch)==127 for ch in v):
        raise ValueError("Invalid mail field")
    return v
def _array(v):
    if v is None: return []
    if not isinstance(v,(list,tuple)) or len(v)>128: raise ValueError("Invalid field list")
    return [_field(s) for s in v]
def _bool(v):
    if not isinstance(v,bool): raise ValueError("Expected boolean")
    return int(v)
def _domain_dict(r):
    d=dict(r); d["verified"]=bool(d["verified"]); d["txt_name"]="_growthsent."+d["domain"]; return d
def _ref_list(v):
    if isinstance(v,str): v=_REF.findall(v)
    return [i for i in _array(v) if _REF.fullmatch(i)][-64:]
def _parts(v):
    if v is None: return []
    if not isinstance(v,(list,tuple)) or len(v)>MAX_ATTACHMENTS: raise ValueError("Too many attachments")
    result=[]; total=0
    for p in v:
        if not isinstance(p,dict) or not isinstance(p.get("data"),bytes): raise ValueError("Invalid attachment")
        data=p["data"]; total+=len(data)
        if total>MAX_RAW: raise ValueError("Attachments too large")
        filename=_field(p.get("filename"),255) or "attachment"
        # Never use a sender-provided filename as a filesystem path.
        filename=filename.replace("\\","/").rsplit("/",1)[-1].strip() or "attachment"
        ct=_field(p.get("content_type"),128).lower() or "application/octet-stream"
        if not re.fullmatch(r"[a-z0-9!#$&^_.+-]+/[a-z0-9!#$&^_.+-]+",ct): ct="application/octet-stream"
        result.append((filename,ct,data))
    return result

class MailStore:
    def __init__(self,data_dir):
        root=Path(data_dir).expanduser().resolve()
        self.path=root/"mail.sqlite3"
        self.identity=(wsid(root),"mail","")
        checked(self.path,self.identity).close()

    @contextmanager
    def _db(self,write=False):
        conn=checked(self.path,self.identity,timeout=10,isolation_level=None)
        try:
            conn.row_factory=sqlite3.Row; conn.execute("PRAGMA foreign_keys=ON")
            if write: conn.execute("BEGIN IMMEDIATE")
            yield conn
            if write: conn.commit()
        except BaseException:
            if write: conn.rollback()
            raise
        finally: conn.close()

    def create_domain(self,project,domain):
        d=_domain(domain)
        with self._db(True) as db:
            holder=db.execute("SELECT project_id FROM mail_domains WHERE domain=? AND verified=1 AND project_id<>?",(d,project)).fetchone()
            if holder and self._domain_active(db,holder[0],d): raise ValueError("Domain unavailable")
            db.execute("INSERT OR IGNORE INTO mail_domains VALUES(?,?,?,0,?)",(project,d,"growthsent-verify="+secrets.token_urlsafe(32),_now()))
            return self._domain_view(db,db.execute("SELECT * FROM mail_domains WHERE project_id=? AND domain=?",(project,d)).fetchone())

    def verify_domain(self,project,domain,observed_txt):
        """Offline fixture/operator path. Public domains require independent DNS observation."""
        d=_domain(domain)
        if not d.endswith(".test"): raise ValueError("Use authoritative DNS verification")
        with self._db(True) as db:
            row=db.execute("SELECT * FROM mail_domains WHERE project_id=? AND domain=?",(project,d)).fetchone()
            if not row: raise KeyError("Domain not found")
            if not isinstance(observed_txt,str) or not observed_txt.isascii() or not hmac.compare_digest(row["txt_value"],observed_txt):
                raise ValueError("TXT record does not match")
            try: db.execute("UPDATE mail_domains SET verified=1 WHERE project_id=? AND domain=?",(project,d))
            except sqlite3.IntegrityError: raise ValueError("Domain unavailable") from None
            return _domain_dict(dict(row,verified=1))

    @staticmethod
    def _lease(db,project,domain):
        exists=db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mail_dns_leases'").fetchone()
        if not exists: return None
        r=db.execute("SELECT verified_until FROM mail_dns_leases WHERE project_id=? AND domain=?",(project,domain)).fetchone()
        return int(r[0]) if r else None

    @classmethod
    def _domain_active(cls,db,project,domain):
        # Callers have established the verified bit. A local .test fixture is
        # the sole legacy exception, and is not a routable public domain.
        expiry=cls._lease(db,project,domain)
        return expiry>int(time.time()) if expiry is not None else domain.endswith(".test")

    @classmethod
    def _domain_view(cls,db,row):
        d=_domain_dict(row)
        expiry=cls._lease(db,d["project_id"],d["domain"])
        d["verified_until"]=expiry
        d["verified"]=d["verified"] and (expiry>int(time.time()) if expiry is not None else d["domain"].endswith(".test"))
        return d

    def observe_domain(self,project,domain,expected_token,matched):
        from .mail_dns import LEASE_SECONDS
        domain=_domain(domain)
        if type(matched) is not bool: raise ValueError("Invalid observation")
        with self._db(True) as db:
            q="SELECT * FROM mail_domains WHERE project_id=? AND domain=?"
            row=db.execute(q,(project,domain)).fetchone()
            if not row: raise KeyError("Domain not found")
            if not isinstance(expected_token,str) or not expected_token.isascii() or not hmac.compare_digest(row["txt_value"],expected_token):
                raise ValueError("Challenge superseded")
            db.execute(_DNS_LEASE_TABLE)
            if matched:
                holder=db.execute("SELECT project_id FROM mail_domains WHERE domain=? AND verified=1 AND project_id<>?",(domain,project)).fetchone()
                if holder:
                    if self._domain_active(db,holder[0],domain): raise ValueError("Domain unavailable")
                    # Reassign expired proof only after the *new* owner independently proves DNS.
                    # Old messages, attachments and mailbox IDs never move between projects.
                    db.execute("UPDATE mail_domains SET verified=0,txt_value=? WHERE project_id=? AND domain=?",
                               ("growthsent-verify="+secrets.token_urlsafe(32),holder[0],domain))
                    db.execute("DELETE FROM mail_dns_leases WHERE project_id=? AND domain=?",(holder[0],domain))
                try: db.execute("UPDATE mail_domains SET verified=1 WHERE project_id=? AND domain=?",(project,domain))
                except sqlite3.IntegrityError: raise ValueError("Domain unavailable") from None
                expiry=int(time.time())+LEASE_SECONDS
                db.execute("INSERT INTO mail_dns_leases(project_id,domain,verified_until) VALUES(?,?,?) ON CONFLICT(project_id,domain) DO UPDATE SET verified_until=excluded.verified_until",(project,domain,expiry))
            elif row["verified"]:
                # Rotate on loss so an overlapping stale positive cannot restore the old owner.
                new_token="growthsent-verify="+secrets.token_urlsafe(32)
                db.execute("UPDATE mail_domains SET verified=0,txt_value=? WHERE project_id=? AND domain=?",(new_token,project,domain))
                db.execute("DELETE FROM mail_dns_leases WHERE project_id=? AND domain=?",(project,domain))
            return self._domain_view(db,db.execute(q,(project,domain)).fetchone())

    def list_domains(self,project):
        with self._db() as db: return [self._domain_view(db,r) for r in db.execute("SELECT * FROM mail_domains WHERE project_id=? ORDER BY domain",(project,))]

    def _create_address(self,project,address,mailbox,kind):
        a=_address(address); m=_address(mailbox); d=a.split("@")[1]
        with self._db(True) as db:
            if not db.execute("SELECT 1 FROM mail_domains WHERE project_id=? AND domain=? AND verified=1",(project,d)).fetchone() or not self._domain_active(db,project,d):
                raise ValueError("Verify the address domain first")
            if kind=="alias":
                r=self._resolve(db,m)
                if not r or r["project_id"]!=project or r["kind"]!="mailbox": raise KeyError("Target mailbox not found")
            try: db.execute("INSERT INTO mail_addresses VALUES(?,?,?,?,?,?)",(a,project,d,m,kind,_now()))
            except sqlite3.IntegrityError: raise ValueError("Address unavailable") from None
            return self._resolve(db,a)

    def create_mailbox(self,project,address): return self._create_address(project,address,address,"mailbox")
    def create_alias(self,project,address,target): return self._create_address(project,address,target,"alias")

    def disable_alias(self,project,address):
        """Remove only the route; previously received mail remains in its mailbox."""
        a=_address(address)
        with self._db(True) as db:
            cursor=db.execute("DELETE FROM mail_addresses WHERE address=? AND project_id=? AND kind='alias'",(a,project))
            if cursor.rowcount!=1: raise KeyError("Alias not found")
            return {"address":a,"disabled":True}

    def _addresses(self,project,kind):
        with self._db() as db: return [dict(r) for r in db.execute("SELECT * FROM mail_addresses WHERE project_id=? AND kind=? ORDER BY address",(project,kind))]
    def list_aliases(self,project): return self._addresses(project,"alias")
    def list_mailboxes(self,project): return self._addresses(project,"mailbox")
    @staticmethod
    def _resolve(db,address):
        q="""SELECT a.*,md.domain AS target_domain FROM mail_addresses a JOIN mail_domains d USING(project_id,domain)
        JOIN mail_addresses m ON m.address=a.mailbox AND m.project_id=a.project_id AND m.kind='mailbox'
        JOIN mail_domains md ON md.domain=m.domain AND md.project_id=m.project_id
        WHERE a.address=? AND d.verified=1 AND md.verified=1"""
        row=db.execute(q,(address,)).fetchone()
        if not row or not all(MailStore._domain_active(db,row["project_id"],d) for d in {row["domain"],row["target_domain"]}): return None
        out=dict(row); out.pop("target_domain"); return out
    def resolve(self,address):
        try: a=_address(address)
        except ValueError: return None
        with self._db() as db: return self._resolve(db,a)

    def _owned_sender(self,db,project,mailbox,sender):
        r=self._resolve(db,_address(sender))
        if not r or r["project_id"]!=project or r["mailbox"]!=_address(mailbox): raise KeyError("Sender mailbox not found")
        return r["mailbox"]
    @staticmethod
    def _thread(db,project,mailbox,refs,preferred=None):
        ids=list(dict.fromkeys(refs))
        thread=preferred
        for ref in ids:
            if thread: break
            row=db.execute("SELECT thread_id FROM mail_thread_refs WHERE project_id=? AND mailbox=? AND ref=?",(project,mailbox,ref)).fetchone()
            if row: thread=row[0]; break
        thread=thread or _id()
        for ref in ids: db.execute("INSERT OR IGNORE INTO mail_thread_refs VALUES(?,?,?,?)",(project,mailbox,ref,thread))
        return thread
    def _insert(self,db,project,mailbox,folder,direction,sender,recipients,raw,parsed,delivery_key=None,draft_id=None):
        if not isinstance(raw,bytes) or len(raw)>MAX_RAW: raise ValueError("Message too large")
        if delivery_key is not None:
            key=_field(delivery_key,512)
            if not key: raise ValueError("Missing delivery key")
            digest=hashlib.sha256(raw).hexdigest()
            receipt=db.execute("SELECT msg,digest FROM mail_receipts WHERE project_id=? AND mailbox=? AND direction=? AND delivery_key=?",(project,mailbox,direction,key)).fetchone()
            if receipt:
                if receipt["digest"]!=digest: raise ValueError("Delivery key conflict")
                return {"id":receipt["msg"],"project_id":project,"mailbox":mailbox,"duplicate":True}
        subject=_field(parsed.get("subject"),4096); author=_field(parsed.get("from_addr",parsed.get("from","")))
        text=parsed.get("text","")
        if not isinstance(text,str) or len(text.encode("utf8"))>MAX_TEXT: raise ValueError("Text body too large")
        ats=_parts(parsed.get("attachments"))
        refs=_ref_list(parsed.get("references")); in_reply_to=_field(parsed.get("in_reply_to")); mid=_field(parsed.get("message_id"))
        meta={"reply_to":_field(parsed.get("reply_to"),254),"message_id":mid,"in_reply_to":in_reply_to,"references":refs,
              "to":_array(parsed.get("to")),"cc":_array(parsed.get("cc")),"bcc":_array(parsed.get("bcc")) if direction!="inbound" else [],
              "auth_verdict":parsed.get("auth_verdict","unknown") if direction=="inbound" else "unknown",
              "envelope_from":_field(sender),"envelope_to":list(recipients),"sent_at":_field(parsed.get("sent_at"))}
        j=json.dumps(meta,ensure_ascii=False)
        size=len(raw)+len(text.encode())+len(j.encode())+sum(len(x[2])+len(x[0].encode())+len(x[1]) for x in ats)+len(subject.encode())+len(author.encode())+300
        now=_now()
        preferred=None
        requested_thread=parsed.get("thread_id")
        if direction=="outbound" and isinstance(requested_thread,str):
            prior=db.execute("SELECT thread_id FROM mail_messages WHERE project_id=? AND mailbox=? AND thread_id=? LIMIT 1",(project,mailbox,requested_thread)).fetchone()
            if prior: preferred=prior["thread_id"]
        if draft_id:
            old=db.execute("SELECT created_at,thread_id FROM mail_messages WHERE project_id=? AND id=? AND mailbox=? AND direction='draft' AND folder='drafts'",(project,draft_id,mailbox)).fetchone()
            if not old: raise KeyError("Draft not found")
            db.execute("DELETE FROM mail_messages WHERE project_id=? AND id=?",(project,draft_id))
            created=old["created_at"]; preferred=old["thread_id"]
        else: created=now
        used=db.execute("SELECT COALESCE(SUM(byte_size),0) FROM mail_messages WHERE project_id=?",(project,)).fetchone()[0]
        if used+size>MAX_QUOTA: raise ValueError("Mailbox storage limit exceeded")
        thread=self._thread(db,project,mailbox,refs+_ref_list(in_reply_to)+_ref_list(mid),preferred)
        msg=draft_id or _id()
        db.execute("INSERT INTO mail_messages VALUES(?,?,?,?,?,?,0,?,?,?,?,?,?,?,?,?)",(msg,project,mailbox,direction,folder,int(direction!="inbound"),created,now,thread,subject,author,text,j,raw,size))
        for i,(fn,typ,data) in enumerate(ats): db.execute("INSERT INTO mail_attachments VALUES(?,?,?,?,?,?)",(msg,i,fn,typ,data,len(data)))
        if delivery_key is not None: db.execute("INSERT INTO mail_receipts VALUES(?,?,?,?,?,?)",(project,mailbox,direction,key,msg,digest))
        return {"id":msg,"project_id":project,"mailbox":mailbox,"thread_id":thread,"folder":folder,"duplicate":False}
    def deliver_inbound(self,*,rcpt_to,envelope_from,raw,parsed,delivery_key,spam=False):
        if not isinstance(rcpt_to,(tuple,list)) or not 1<=len(rcpt_to)<=100: raise ValueError("Invalid recipient count")
        if not delivery_key: raise ValueError("Missing delivery key")
        if parsed.get("auth_verdict","unknown") not in ("unknown","pass","fail","neutral"):
            raise ValueError("Invalid trusted authentication verdict")
        with self._db(True) as db:
            dest={}
            for address in rcpt_to:
                addr=_address(address); route=self._resolve(db,addr)
                if not route: raise KeyError("Unknown recipient")
                dest.setdefault((route["project_id"],route["mailbox"]),set()).add(addr)
            msgs=[self._insert(db,p,m,"spam" if spam else "inbox","inbound",envelope_from,sorted(addrs),raw,parsed,delivery_key) for (p,m),addrs in dest.items()]
            return {"messages":msgs,"count":len(msgs)}
    def save_sent(self,project,mailbox,envelope_from,recipients,raw,parsed,delivery_key):
        with self._db(True) as db:
            m=self._owned_sender(db,project,mailbox,envelope_from)
            if not delivery_key: raise ValueError("Missing delivery key")
            return self._insert(db,project,m,"sent","outbound",envelope_from,_array(recipients),raw,parsed,delivery_key)
    def save_draft(self,project,mailbox,fields,draft_id=None):
        if not isinstance(fields,dict): raise ValueError("Invalid draft")
        sender=fields.get("from_addr") or mailbox
        with self._db(True) as db:
            m=self._owned_sender(db,project,mailbox,sender)
            # Normalize endpoint input before serializing; drafts may have no recipients.
            p=dict(fields,from_addr=_address(sender)); mail=EmailMessage(policy=SMTP)
            mail["From"]=p["from_addr"]; mail["Subject"]=_field(p.get("subject"),4096)
            for name,k in (("To","to"),("Cc","cc"),("Bcc","bcc")):
                addrs=[_delivery_address(x) for x in _array(p.get(k))]
                if addrs: mail[name]=", ".join(addrs)
                p[k]=addrs
            for head,k in (("In-Reply-To","in_reply_to"),("Message-ID","message_id")):
                val=_field(p.get(k))
                if val: mail[head]=val
            refs=_ref_list(p.get("references")); p["references"]=refs
            if refs: mail["References"]=" ".join(refs)
            body=p.get("text","")
            if not isinstance(body,str) or len(body.encode("utf8"))>MAX_TEXT: raise ValueError("Text body too large")
            mail.set_content(body)
            for fn,typ,data in _parts(p.get("attachments")):
                main,sub=typ.split("/",1); mail.add_attachment(data,maintype=main,subtype=sub,filename=fn)
            item=self._insert(db,project,m,"drafts","draft",sender,p["to"]+p["cc"]+p["bcc"],mail.as_bytes(),p,draft_id=draft_id)
            return self._get(db,project,item["id"])
    @staticmethod
    def _view(row):
        d=dict(row); meta=json.loads(d.pop("meta")); d.update(meta)
        d["is_read"]=bool(d["is_read"]); d["starred"]=bool(d["starred"]); return d
    _COLUMNS="id,project_id,mailbox,direction,folder,is_read,starred,created_at,updated_at,thread_id,subject,from_addr,byte_size,meta"
    def _get(self,db,project,id):
        row=db.execute("SELECT "+self._COLUMNS+",body AS text FROM mail_messages WHERE project_id=? AND id=?",(project,id)).fetchone()
        if not row: raise KeyError("Message not found")
        d=self._view(row)
        d["attachments"]=[dict(r) for r in db.execute('SELECT part AS "index",filename,content_type,size FROM mail_attachments WHERE message=? ORDER BY part',(id,))]
        return d
    def get_message(self,project,id):
        with self._db() as db: return self._get(db,project,id)
    def get_raw(self,project,id):
        with self._db() as db:
            row=db.execute("SELECT raw FROM mail_messages WHERE project_id=? AND id=?",(project,id)).fetchone()
            if row is None: raise KeyError("Message not found")
            return row["raw"]
    def get_attachment(self,project,id,index):
        with self._db() as db:
            row=db.execute("SELECT a.filename,a.content_type,a.data FROM mail_attachments a JOIN mail_messages m ON a.message=m.id WHERE m.project_id=? AND m.id=? AND a.part=?",(project,id,index)).fetchone()
            if not row: raise KeyError("Attachment not found")
            return dict(row)
    def list_messages(self,project,mailbox=None,folder="inbox",q="",limit=50,offset=0,thread_id=None,*,sender=None,subject=None,after=None,before=None,has_attachments=None,unread=None,starred=None):
        where=["project_id=?"]; args=[project]
        if mailbox: where.append("mailbox=?"); args.append(_address(mailbox))
        if folder is not None:
            if folder not in FOLDERS: raise ValueError("Unknown folder")
            where.append("folder=?"); args.append(folder)
        if thread_id: where.append("thread_id=?"); args.append(_field(thread_id))
        if q:
            q=_field(q,200).lower()
            where.append("(instr(lower(subject),?)>0 OR instr(lower(from_addr),?)>0 OR instr(lower(body),?)>0)")
            args += [q]*3
        for field, value in (("from_addr",sender),("subject",subject)):
            if value:
                where.append(f"instr(lower({field}),?)>0")
                args.append(_field(value,200).lower())
        if after:
            where.append("created_at>=?"); args.append(_field(after,32))
        if before:
            where.append("created_at<?"); args.append(_field(before,32))
        if has_attachments is not None:
            _bool(has_attachments)
            exists="EXISTS (SELECT 1 FROM mail_attachments a WHERE a.message=mail_messages.id)"
            where.append(exists if has_attachments else "NOT "+exists)
        if unread is not None:
            where.append("is_read=?"); args.append(0 if _bool(unread) else 1)
        if starred is not None:
            where.append("starred=?"); args.append(_bool(starred))
        if not 1<=limit<=200 or offset<0: raise ValueError("Invalid pagination")
        with self._db() as db:
            return [self._view(r) for r in db.execute("SELECT "+self._COLUMNS+",substr(body,1,160) AS preview FROM mail_messages WHERE "+" AND ".join(where)+" ORDER BY created_at DESC,id DESC LIMIT ? OFFSET ?",(*args,limit,offset))]
    def folder_counts(self,project):
        with self._db() as db:
            rows=db.execute(
                "SELECT folder,COUNT(*),COALESCE(SUM(CASE WHEN is_read=0 THEN 1 ELSE 0 END),0) "
                "FROM mail_messages WHERE project_id=? GROUP BY folder",
                (project,),
            ).fetchall()
        counts={name:{"total":0,"unread":0} for name in NATIVE_FOLDERS}
        for folder,total,unread in rows:
            if folder in counts:
                counts[folder]={"total":int(total),"unread":int(unread)}
        return counts
    def thread_messages(self,project,thread_id,limit=50,offset=0):
        """List one mailbox-local thread in chronological order across folders."""
        if not 1<=limit<=200 or offset<0: raise ValueError("Invalid pagination")
        with self._db() as db:
            params=(project,thread_id)
            if not db.execute("SELECT 1 FROM mail_messages WHERE project_id=? AND thread_id=? LIMIT 1",params).fetchone():
                raise KeyError("Thread not found")
            rows=db.execute("SELECT "+self._COLUMNS+",substr(body,1,160) AS preview FROM mail_messages WHERE project_id=? AND thread_id=? ORDER BY created_at,id LIMIT ? OFFSET ?",(*params,limit,offset))
            return [self._view(r) for r in rows]

    def update_message(self,project,id,folder=None,is_read=None,starred=None):
        with self._db(True) as db:
            msg=self._get(db,project,id); args=[]; updates=[]
            if folder is not None:
                if folder not in FOLDERS: raise ValueError("Unknown folder")
                direction=msg["direction"]
                if folder in ("drafts","sent","inbox") and folder!={"draft":"drafts","outbound":"sent","inbound":"inbox"}[direction]:
                    raise ValueError("Invalid destination folder")
                updates.append("folder=?"); args.append(folder)
            if is_read is not None: updates.append("is_read=?"); args.append(_bool(is_read))
            if starred is not None: updates.append("starred=?"); args.append(_bool(starred))
            if updates:
                db.execute("UPDATE mail_messages SET "+",".join(updates)+",updated_at=? WHERE project_id=? AND id=?",(*args,_now(),project,id))
            return self._get(db,project,id)
    def draft_for_send(self,project,id):
        # Read metadata and all decoded attachments from one consistent snapshot.
        with self._db() as db:
            db.execute("BEGIN")
            msg=self._get(db,project,id)
            if msg["direction"]!="draft" or msg["folder"]!="drafts": raise KeyError("Draft not found")
            msg["attachments"]=[dict(row) for row in db.execute(
                "SELECT filename,content_type,data FROM mail_attachments WHERE message=? ORDER BY part",(id,))]
            return msg

    def purge_message(self,project,id):
        with self._db(True) as db:
            r=db.execute("SELECT folder FROM mail_messages WHERE project_id=? AND id=?",(project,id)).fetchone()
            if not r: raise KeyError("Message not found")
            if r["folder"]!="trash": raise ValueError("Only items in Trash may be purged")
            db.execute("DELETE FROM mail_messages WHERE project_id=? AND id=?",(project,id))
            return {"id":id,"deleted":True}

    def delete_message(self,project,id):
        # Retry-safe soft deletion. Only explicit purge_message is irreversible.
        return self.update_message(project,id,folder="trash")
