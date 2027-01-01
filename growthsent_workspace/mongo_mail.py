"""Native replica-set mailbox store. No cloud provisioning, public SMTP or SQLite fallback."""
import hashlib
import hmac
import json
import re
import secrets
import time
from email.message import EmailMessage
from email.policy import SMTP
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError
from . import mail_store as m
from . import mail_outbound as out
from .storage import StorageUnavailable

# Bound BSON documents well below 16 MiB even for a maximum sized accepted message.
CHUNK = 512 * 1024
COLLECTIONS = ("mail_domains", "mail_addresses", "mail_items", "mail_refs", "mail_blobs",
               "mail_receipts", "mail_outbox", "mail_quota", "mail_tools_settings", "mail_tools_labels")
INDEXES = [
    ("mail_domains",[("project_id",1),("domain",1)],{"unique":True}),
    ("mail_domains",[("domain",1)],{"unique":True,"partialFilterExpression":{"verified": True}}),
    ("mail_addresses",[("project_id",1),("kind",1),("address",1)],{}),
    ("mail_items",[("project_id",1),("folder",1),("created_at",-1),("id",-1)],{}),
    ("mail_items",[("project_id",1),("mailbox",1),("folder",1),("created_at",-1),("id",-1)],{}),
    ("mail_items",[("project_id",1),("thread_id",1),("created_at",1),("id",1)],{}),
    ("mail_refs",[("project_id",1),("mailbox",1),("ref",1)],{"unique":True}),
    ("mail_blobs",[("project_id",1),("mid",1),("part",1),("chunk",1)],{"unique":True}),
    ("mail_receipts",[("project_id",1),("mailbox",1),("direction",1),("delivery_key",1)],{"unique":True}),
    ("mail_outbox",[("project",1),("idem",1)],{"unique":True}),
    ("mail_outbox",[("project",1),("created",-1),("id",-1)],{}),
    ("mail_outbox",[("status",1),("available",1),("created",1),("id",1)],{}),
    ("mail_tools_labels",[("project_id",1),("label_id",1),("mid",1)],{"unique":True}),
]

def _public(row):
    return {k:v for k,v in row.items() if k not in ("_id","routing_revision")} if row else None

def _page(limit,offset,max_limit=200):
    if type(limit)!=int or type(offset)!=int or not 1<=limit<=max_limit or offset<0:
        raise ValueError("Invalid pagination")

class MongoMailStore:
    def __init__(self,storage):
        self.storage=storage
        self.db=storage.db

    def _tx(self, fn):
        # First concurrent upserts/receipt creation can race on unique indexes.
        # Retry the whole unit, never replay external effects inside callbacks.
        for i in range(3):
            try:return self.storage.transaction(fn)
            except DuplicateKeyError:
                if i==2: raise ValueError("Concurrent mail update; retry the request") from None

    def _lock(self,p,s):
        return self.db.mail_quota.find_one_and_update({"_id":p},
            {"$inc":{"revision":1},"$setOnInsert":{"used_bytes":0}},upsert=True,
            return_document=ReturnDocument.AFTER,session=s)

    def storage_usage(self,project):
        q=self.db.mail_quota.find_one({"_id":project},{"used_bytes":1,"queued_bytes":1}) or {}
        return {"used_bytes":q.get("used_bytes",0),"limit_bytes":m.MAX_QUOTA,
                "queued_bytes":q.get("queued_bytes",0),"queued_limit_bytes":out.MAX_PENDING_BYTES}

    @staticmethod
    def _active(row):
        return bool(row and row.get("verified") and (row.get("verified_until",0)>int(time.time())
            or (row.get("fixture") is True and row.get("domain","").endswith(".test"))))

    def _domain_view(self,row):
        return m._domain_dict({**_public(row),"verified":self._active(row)})

    def create_domain(self,project,domain):
        d=m._domain(domain); key={"project_id":project,"domain":d}
        def run(s):
            if self._active(self.db.mail_domains.find_one({"domain":d,"verified":True,"project_id":{"$ne":project}},session=s)):
                raise ValueError("Domain unavailable")
            row=self.db.mail_domains.find_one_and_update(key,{"$setOnInsert":{**key,"verified":False,
                "txt_value":"growthsent-verify="+secrets.token_urlsafe(32),"created_at":m._now()}},
                upsert=True,return_document=ReturnDocument.AFTER,session=s)
            return self._domain_view(row)
        return self._tx(run)

    def verify_domain(self,project,domain,observed_txt):
        """Trusted DNS verifier/operator entry, never user-submitted observations."""
        d=m._domain(domain)
        if not d.endswith(".test"):raise ValueError("Use a trusted DNS lookup for a real domain")
        return self._observe(project,d,observed_txt,True,fixture=True)

    def observe_domain(self,project,domain,expected_token,matched):
        if type(matched)!=bool:raise ValueError("Invalid DNS observation")
        return self._observe(project,m._domain(domain),expected_token,matched,fixture=False)

    def _observe(self,p,d,token,matched,fixture):
        def run(s):
            key={"project_id":p,"domain":d}
            row=self.db.mail_domains.find_one(key,session=s)
            if not row:raise KeyError("Domain not found")
            if not isinstance(token,str) or not token.isascii() or not hmac.compare_digest(row["txt_value"],token):
                raise ValueError("TXT challenge changed or does not match")
            if matched:
                other=self.db.mail_domains.find_one({"domain":d,"verified":True,"project_id":{"$ne":p}},session=s)
                if self._active(other):raise ValueError("Domain unavailable")
                if other:self.db.mail_domains.update_one({"_id":other["_id"]},{"$set":{"verified":False,"fixture":False,
                    "verified_until":0,"txt_value":"growthsent-verify="+secrets.token_urlsafe(32)}},session=s)
                patch={"verified":True,"verified_until":int(time.time())+86400,"fixture":fixture}
            else:
                patch={"verified":False,"verified_until":0,"fixture":False}
                if row.get("verified"):patch["txt_value"]="growthsent-verify="+secrets.token_urlsafe(32)
            self.db.mail_domains.update_one({**key,"txt_value":token},{"$set":patch},session=s)
            return self._domain_view({**row,**patch})
        return self._tx(run)

    def list_domains(self,project):
        return [self._domain_view(r) for r in self.db.mail_domains.find({"project_id":project}).sort("domain")]

    @staticmethod
    def _read_route(collection,key,s,fence):
        if fence:
            # A snapshot read alone could commit after the domain changed hands
            # or an alias was disabled. Write the same documents those operations
            # mutate, so concurrent changes conflict and retry with a fresh view.
            return collection.find_one_and_update(key,{"$inc":{"routing_revision":1}},
                return_document=ReturnDocument.AFTER,session=s)
        return collection.find_one(key,session=s)

    def _resolve(self,a,s=None,*,fence=False):
        row=self._read_route(self.db.mail_addresses,{"_id":a},s,fence)
        if not row:return None
        pid=row["project_id"]; mb=row["mailbox"]
        if mb==a and row["kind"]=="mailbox":target=row
        else:target=self._read_route(self.db.mail_addresses,{"_id":mb,"kind":"mailbox","project_id":pid},s,fence)
        if not target:return None
        for domain in sorted({row["domain"],target["domain"]}):
            if not self._active(self._read_route(self.db.mail_domains,{"project_id":pid,"domain":domain},s,fence)):
                return None
        return _public(row)

    def resolve(self,address):
        try:return self._resolve(m._address(address))
        except ValueError:return None

    def _owned_sender(self,s,p,mailbox,sender):
        row=self._resolve(m._address(sender),s,fence=True)
        if not row or row["project_id"]!=p or row["mailbox"]!=m._address(mailbox):raise KeyError("Sender mailbox not found")
        return row["mailbox"]

    def _create_address(self,p,address,mailbox,kind):
        a=m._address(address); mb=m._address(mailbox); domain=a.split("@")[1]
        def run(s):
            if not self._active(self._read_route(self.db.mail_domains,{"project_id":p,"domain":domain},s,True)):
                raise ValueError("Verify the address domain first")
            if kind=="alias":
                r=self._resolve(mb,s,fence=True)
                if not r or r["project_id"]!=p or r["kind"]!="mailbox":raise KeyError("Target mailbox not found")
            row={"address":a,"mailbox":mb,"kind":kind,"project_id":p,"domain":domain,"created_at":m._now()}
            # A newly verified owner may reclaim an address left behind by an expired
            # tenant. Historical messages always retain their original tenant ID.
            stale=self.db.mail_addresses.find_one({"_id":a,"project_id":{"$ne":p}},session=s)
            if stale:self.db.mail_addresses.delete_one({"_id":a,"project_id":stale["project_id"]},session=s)
            try:self.db.mail_addresses.insert_one({"_id":a,**row},session=s)
            except DuplicateKeyError:raise ValueError("Address unavailable") from None
            return row
        return self._tx(run)

    def create_mailbox(self,project,address):return self._create_address(project,address,address,"mailbox")
    def create_alias(self,project,address,target):return self._create_address(project,address,target,"alias")
    def _addresses(self,p,k):return [_public(r) for r in self.db.mail_addresses.find({"project_id":p,"kind":k}).sort("address")]
    def list_mailboxes(self,project):return self._addresses(project,"mailbox")
    def list_aliases(self,project):return self._addresses(project,"alias")
    def disable_alias(self,project,address):
        a=m._address(address)
        def run(s):
            if not self.db.mail_addresses.delete_one({"_id":a,"kind":"alias","project_id":project},session=s).deleted_count:
                raise KeyError("Alias not found")
            return {"address":a,"disabled":True}
        return self._tx(run)

    def _thread(self,p,mb,refs,preferred,s):
        base={"project_id":p,"mailbox":mb}; refs=list(dict.fromkeys(refs)); thread=preferred
        for ref in refs:
            if thread:break
            r=self.db.mail_refs.find_one({**base,"ref":ref},session=s)
            if r:thread=r["thread_id"]
        thread=thread or m._id()
        for ref in refs:
            self.db.mail_refs.update_one({**base,"ref":ref},{"$setOnInsert":{"thread_id":thread}},upsert=True,session=s)
        return thread

    def _put_blob(self,p,mid,part,data,s):
        if data:
            self.db.mail_blobs.insert_many([{"project_id":p,"mid":mid,"part":part,"chunk":i//CHUNK,"data":data[i:i+CHUNK]}
                for i in range(0,len(data),CHUNK)],session=s)

    def _blob(self,p,mid,part,expected,s):
        rows=self.db.mail_blobs.find({"project_id":p,"mid":mid,"part":part},session=s).sort("chunk")
        data=bytearray()
        for i,r in enumerate(rows):
            if r["chunk"]!=i or len(data)+len(r["data"])>expected:raise StorageUnavailable("Mail bytes inconsistent")
            data.extend(r["data"])
        if len(data)!=expected:raise StorageUnavailable("Mail bytes unavailable")
        return bytes(data)

    def _insert(self,s,p,mb,folder,direction,sender,recipients,raw,parsed,delivery_key=None,draft_id=None):
        if not isinstance(raw,bytes) or len(raw)>m.MAX_RAW:raise ValueError("Message too large")
        base={"project_id":p,"mailbox":mb}; rec=None
        quota=self._lock(p,s)
        if delivery_key is not None:
            key=m._field(delivery_key,512)
            if not key:raise ValueError("Missing delivery key")
            rec={**base,"direction":direction,"delivery_key":key}; digest=hashlib.sha256(raw).hexdigest()
            old=self.db.mail_receipts.find_one(rec,session=s)
            if old:
                if old["digest"]!=digest:raise ValueError("Delivery key conflict")
                return {"id":old["msg"],**base,"duplicate":True}
        text=parsed.get("text","")
        if not isinstance(text,str) or len(text.encode())>m.MAX_TEXT:raise ValueError("Text body too large")
        ats=m._parts(parsed.get("attachments")); refs=m._ref_list(parsed.get("references"))
        mid=m._field(parsed.get("message_id")); parent=m._field(parsed.get("in_reply_to"))
        subject=m._field(parsed.get("subject"),4096); author=m._field(parsed.get("from_addr",parsed.get("from","")))
        meta={"reply_to":m._field(parsed.get("reply_to"),254),"message_id":mid,"in_reply_to":parent,"references":refs,"to":m._array(parsed.get("to")),
            "cc":m._array(parsed.get("cc")),"bcc":m._array(parsed.get("bcc")) if direction!="inbound" else [],
            "auth_verdict":parsed.get("auth_verdict","unknown") if direction=="inbound" else "unknown",
            "envelope_from":m._field(sender),"envelope_to":m._array(recipients),"sent_at":m._field(parsed.get("sent_at"))}
        size=len(raw)+len(text.encode())+len(json.dumps(meta,ensure_ascii=False).encode())+sum(len(data)+len(fn.encode())+len(ct) for fn,ct,data in ats)+len(subject.encode())+len(author.encode())+300
        old_size=0; now=m._now(); created=now; preferred=None
        wanted=parsed.get("thread_id")
        if direction=="outbound" and isinstance(wanted,str) and self.db.mail_items.find_one({**base,"thread_id":wanted},{"_id":1},session=s):
            preferred=wanted
        if draft_id:
            old=self.db.mail_items.find_one({**base,"_id":draft_id,"direction":"draft","folder":"drafts"},session=s)
            if not old:raise KeyError("Draft not found")
            old_size,created,preferred=old["byte_size"],old["created_at"],old["thread_id"]
        if quota["used_bytes"]+size-old_size>m.MAX_QUOTA:raise ValueError("Mailbox storage limit exceeded")
        thread=self._thread(p,mb,refs+m._ref_list(parent)+m._ref_list(mid),preferred,s)
        item_id=draft_id or m._id()
        row={"_id":item_id,"id":item_id,**base,"direction":direction,"folder":folder,
             "is_read":direction!="inbound","starred":False,"created_at":created,"updated_at":now,"thread_id":thread,
             "subject":subject,"from_addr":author,"text":text,"preview":text[:160],"raw_size":len(raw),"byte_size":size,**meta,
             "attachments":[{"index":i,"filename":fn,"content_type":ct,"size":len(data)} for i,(fn,ct,data) in enumerate(ats)]}
        if draft_id:
            self.db.mail_items.replace_one({"_id":item_id,"project_id":p},row,session=s)
            self.db.mail_blobs.delete_many({"mid":item_id,"project_id":p},session=s)
        else:self.db.mail_items.insert_one(row,session=s)
        self._put_blob(p,item_id,-1,raw,s)
        for i,(_,_,data) in enumerate(ats):self._put_blob(p,item_id,i,data,s)
        self.db.mail_quota.update_one({"_id":p},{"$inc":{"used_bytes":size-old_size}},session=s)
        if rec:self.db.mail_receipts.insert_one({**rec,"msg":item_id,"digest":digest},session=s)
        return {"id":item_id,**base,"thread_id":thread,"folder":folder,"duplicate":False}

    def deliver_inbound(self,*,rcpt_to,envelope_from,raw,parsed,delivery_key,spam=False):
        if not isinstance(rcpt_to,(tuple,list)) or not 1<=len(rcpt_to)<=100:raise ValueError("Invalid recipient count")
        if not delivery_key:raise ValueError("Missing delivery key")
        if parsed.get("auth_verdict","unknown") not in ("unknown","pass","fail","neutral"):raise ValueError("Invalid trusted authentication verdict")
        def run(s):
            dest={}
            for address in rcpt_to:
                addr=m._address(address); route=self._resolve(addr,s,fence=True)
                if not route:raise KeyError("Unknown recipient")
                dest.setdefault((route["project_id"],route["mailbox"]),set()).add(addr)
            msgs=[self._insert(s,p,mb,"spam" if spam else "inbox","inbound",envelope_from,sorted(dest[(p,mb)]),raw,parsed,delivery_key) for p,mb in sorted(dest)]
            return {"messages":msgs,"count":len(msgs)}
        return self._tx(run)

    def save_sent(self,project,mailbox,envelope_from,recipients,raw,parsed,delivery_key):
        if not delivery_key:raise ValueError("Missing delivery key")
        def run(s):
            mb=self._owned_sender(s,project,mailbox,envelope_from)
            return self._insert(s,project,mb,"sent","outbound",envelope_from,m._array(recipients),raw,parsed,delivery_key)
        return self._tx(run)

    def save_draft(self,project,mailbox,fields,draft_id=None):
        if not isinstance(fields,dict):raise ValueError("Invalid draft")
        sender=fields.get("from_addr") or mailbox
        fields=dict(fields,from_addr=m._address(sender)); msg=EmailMessage(policy=SMTP)
        msg["From"]=fields["from_addr"];msg["Subject"]=m._field(fields.get("subject"),4096)
        for key,head in (("to","To"),("cc","Cc"),("bcc","Bcc")):
            fields[key]=[m._delivery_address(a) for a in m._array(fields.get(key))]
            if fields[key]:msg[head]=", ".join(fields[key])
        for key,head in (("in_reply_to","In-Reply-To"),("message_id","Message-ID")):
            val=m._field(fields.get(key))
            if val:msg[head]=val
        refs=m._ref_list(fields.get("references"));fields["references"]=refs
        if refs:msg["References"]=" ".join(refs)
        body=fields.get("text","")
        if not isinstance(body,str) or len(body.encode())>m.MAX_TEXT:raise ValueError("Text body too large")
        msg.set_content(body)
        for name,ct,data in m._parts(fields.get("attachments")):
            major,minor=ct.split("/");msg.add_attachment(data,maintype=major,subtype=minor,filename=name)
        raw=msg.as_bytes()
        def run(s):
            mb=self._owned_sender(s,project,mailbox,sender)
            item=self._insert(s,project,mb,"drafts","draft",sender,fields["to"]+fields["cc"]+fields["bcc"],raw,fields,draft_id=draft_id)
            return self._get(project,item["id"],s)
        return self._tx(run)

    def _item(self,p,mid,s=None,projection=None):
        r=self.db.mail_items.find_one({"project_id":p,"_id":mid},projection,session=s)
        if not r:raise KeyError("Message not found")
        return r
    def _get(self,p,mid,s=None):
        return self._item(p,mid,s,{"_id":0,"raw_size":0,"preview":0})
    def get_message(self,project,id):return self._get(project,id)
    def get_raw(self,project,id):
        return self._tx(lambda s:self._blob(project,id,-1,self._item(project,id,s,{"raw_size":1})["raw_size"],s))
    def _part(self,p,mid,index,s):
        row=self._item(p,mid,s,{"attachments":1})
        if type(index)!=int or not 0<=index<len(row["attachments"]):raise KeyError("Attachment not found")
        a=row["attachments"][index];return {"filename":a["filename"],"content_type":a["content_type"],"data":self._blob(p,mid,index,a["size"],s)}
    def get_attachment(self,project,id,index):return self._tx(lambda s:self._part(project,id,index,s))

    def _listing(self,query,sign,limit,offset):
        return list(self.db.mail_items.find(query,{"text":0,"_id":0,"attachments":0,"raw_size":0}).sort(
            [("created_at",sign),("id",sign)]).skip(offset).limit(limit))
    def list_messages(self,project,mailbox=None,folder="inbox",q="",limit=50,offset=0,thread_id=None,*,sender=None,subject=None,after=None,before=None,has_attachments=None,unread=None,starred=None):
        _page(limit,offset);query={"project_id":project}
        if mailbox:query["mailbox"]=m._address(mailbox)
        if folder is not None:
            if folder not in m.FOLDERS:raise ValueError("Unknown folder")
            query["folder"]=folder
        if thread_id:query["thread_id"]=m._field(thread_id)
        if after or before:
            query["created_at"]={}
            if after:query["created_at"]["$gte"]=m._field(after,64)
            if before:query["created_at"]["$lt"]=m._field(before,64)
        if has_attachments is not None:
            query["attachments.0"]={"$exists":bool(m._bool(has_attachments))}
        if unread is not None:
            query["is_read"]=not bool(m._bool(unread))
        if starred is not None:
            query["starred"]=bool(m._bool(starred))
        if self.storage.search_mode == "atlas" and any((q,sender,subject)):
            from .atlas_search import ranked_mail
            # The API's validated project and mailbox IDs remain server-controlled.
            return ranked_mail(self.storage,query,q=m._field(q,200),
                               sender=m._field(sender,200) if sender else None,
                               subject=m._field(subject,200) if subject else None,
                               limit=limit,offset=offset)
        if q:
            term=re.escape(m._field(q,200))
            query["$or"]=[{k:{"$regex":term,"$options":"i"}} for k in ("subject","from_addr","text")]
        for field,value in (("from_addr",sender),("subject",subject)):
            if value:query[field]={"$regex":re.escape(m._field(value,200)),"$options":"i"}
        return self._listing(query,-1,limit,offset)
    def folder_counts(self,project):
        try:
            rows=list(self.db.mail_items.aggregate([
                {"$match":{"project_id":project}},
                {"$group":{"_id":"$folder","total":{"$sum":1},
                           "unread":{"$sum":{"$cond":[{"$eq":["$is_read",False]},1,0]}}}},
            ]))
        except PyMongoError:
            raise StorageUnavailable("Mail storage is unavailable") from None
        counts={name:{"total":0,"unread":0} for name in m.NATIVE_FOLDERS}
        for row in rows:
            folder=row.get("_id")
            if folder in counts:
                counts[folder]={"total":int(row["total"]),"unread":int(row["unread"])}
        return counts
    def thread_messages(self,project,thread_id,limit=50,offset=0):
        _page(limit,offset);query={"project_id":project,"thread_id":thread_id}
        if not self.db.mail_items.find_one(query,{"_id":1}):raise KeyError("Thread not found")
        return self._listing(query,1,limit,offset)
    def update_message(self,project,id,folder=None,is_read=None,starred=None):
        def run(s):
            r=self._get(project,id,s); patch={}
            if folder is not None:
                if folder not in m.FOLDERS:raise ValueError("Unknown folder")
                if folder in ("drafts","sent","inbox") and folder!={"draft":"drafts","outbound":"sent","inbound":"inbox"}[r["direction"]]:
                    raise ValueError("Invalid destination folder")
                patch["folder"]=folder
            for k,v in (("is_read",is_read),("starred",starred)):
                if v is not None:patch[k]=bool(m._bool(v))
            if patch:
                patch["updated_at"]=m._now()
                self.db.mail_items.update_one({"project_id":project,"_id":id},{"$set":patch},session=s)
            return {**r,**patch}
        return self._tx(run)
    def draft_for_send(self,project,id):
        def run(s):
            r=self._get(project,id,s)
            if r["direction"]!="draft" or r["folder"]!="drafts":raise KeyError("Draft not found")
            r["attachments"]=[self._part(project,id,a["index"],s) for a in r["attachments"]]
            return r
        return self._tx(run)
    def delete_message(self,project,id):return self.update_message(project,id,folder="trash")
    def purge_message(self,project,id):
        def run(s):
            self._lock(project,s);row=self._item(project,id,s,{"folder":1,"byte_size":1})
            if row["folder"]!="trash":raise ValueError("Only items in Trash may be purged")
            self.db.mail_items.delete_one({"project_id":project,"_id":id},session=s)
            self.db.mail_blobs.delete_many({"project_id":project,"mid":id},session=s)
            self.db.mail_tools_labels.delete_many({"project_id":project,"mid":id},session=s)
            self.db.mail_quota.update_one({"_id":project},{"$inc":{"used_bytes":-row["byte_size"]}},session=s)
            return {"id":id,"deleted":True}
        return self._tx(run)

    # Queue metadata persists independently of message deletion. Transport
    # confirmation is local only; no external effects occur in transactions.
    def queue_existing(self,p,key,fingerprint,s=None):
        r=self.db.mail_outbox.find_one({"project":p,"idem":key},{"raw":0},session=s)
        if not r:return None
        if r["fingerprint"]!=fingerprint:raise out.ConflictError("Different request for idempotency key")
        return out._summary(r)

    def queue_add(self,*,project,idem,fingerprint,id,mailbox,sender,metadata,raw,recipient_count,message_id,now):
        def run(s):
            quota=self._lock(project,s)
            prior=self.queue_existing(project,idem,fingerprint,s)
            if prior:return prior
            self._owned_sender(s,project,mailbox,sender)
            used=next(self.db.mail_outbox.aggregate([{"$match":{"project":project,"created":{"$gt":now-86400}}},
                {"$group":{"_id":None,"count":{"$sum":"$recipient_count"}}}],session=s),{"count":0})["count"]
            if used+recipient_count>out.MAX_DAILY_ENVELOPES:raise out.QuotaError("Daily envelope limit reached")
            if quota.get("queued_bytes",0)+len(raw)>out.MAX_PENDING_BYTES:raise out.QuotaError("Pending mailbox storage limit reached")
            r={"_id":id,"id":id,"project":project,"idem":idem,"fingerprint":fingerprint,"mailbox":mailbox,
                "sender":sender,"metadata":metadata,"raw":raw,"raw_bytes":len(raw),"recipient_count":recipient_count,
                "message_id":message_id,"status":"queued","transport":None,"attempts":0,"created":now,"updated":now,
                "available":now,"lease_end":0,"worker":None,"last_error":None,"sent_item":None}
            self.db.mail_outbox.insert_one(r,session=s)
            self.db.mail_quota.update_one({"_id":project},{"$inc":{"queued_bytes":len(raw)}},session=s)
            return out._summary(r)
        return self._tx(run)

    def queue_status(self,p,qid):
        r=self.db.mail_outbox.find_one({"project":p,"_id":qid},{"raw":0})
        if not r:raise KeyError("Submission not found")
        return out._summary(r)

    def queue_list(self,p,limit,offset):
        return [out._summary(r) for r in self.db.mail_outbox.find({"project":p},{"raw":0})
            .sort([("created",-1),("id",-1)]).skip(offset).limit(limit)]

    def queue_cancel(self,p,qid):
        def run(s):
            self._lock(p,s); key={"project":p,"_id":qid}; r=self.db.mail_outbox.find_one(key,{"raw":0},session=s)
            if not r:raise KeyError("Submission not found")
            if r["status"]=="cancelled":return out._summary(r)
            if r["status"] not in {"queued","retry"}:raise out.ConflictError("Submission already in progress or final")
            self.db.mail_quota.update_one({"_id":p},{"$inc":{"queued_bytes":-r["raw_bytes"]}},session=s)
            q={"status":"cancelled","updated":int(time.time()),"raw":None,"raw_bytes":0,"last_error":None}
            self.db.mail_outbox.update_one(key,{"$set":q},session=s)
            return out._summary({**r,**q})
        return self._tx(run)

    def queue_claim(self,now,transport):
        def run(s):
            c=self.db.mail_outbox
            c.update_many({"status":"sending","lease_end":{"$lte":now}},{"$set":{"status":"uncertain","worker":None,"updated":now,
                "last_error":"Worker stopped before acceptance was recorded"}},session=s)
            c.update_many({"status":"mirroring","lease_end":{"$lte":now}},{"$set":{"status":"accepted","worker":None,"updated":now}},session=s)
            r=c.find_one({"available":{"$lte":now},"$or":[{"status":"accepted"},
                {"status":{"$in":["queued","retry"]},"transport":{"$in":[None,transport]}}]},
                sort=[("available",1),("created",1),("id",1)],session=s)
            if not r:return None
            mirror=r["status"]=="accepted"; patch={"status":"mirroring" if mirror else "sending",
                "attempts":r["attempts"]+(0 if mirror else 1),"updated":now,"worker":m._id(),
                "lease_end":now+out.LEASE,"transport":r["transport"] or transport}
            c.update_one({"_id":r["_id"]},{"$set":patch},session=s)
            return {**r,**patch}
        return self._tx(run)

    def queue_set(self,row,status,delay,error,sent_id,keep):
        now=int(time.time()); key={"_id":row["id"],"worker":row["worker"],"project":row["project"]}
        def run(s):
            patch={"status":status,"updated":now,"available":now+delay,"last_error":error,"sent_item":sent_id,
                   "worker":row["worker"] if keep else None,"lease_end":now+out.LEASE if keep else 0}
            if status in ("sent","failed"):patch.update(raw=None,raw_bytes=0)
            r=self.db.mail_outbox.find_one_and_update(key,{"$set":patch},projection={"raw_bytes":1},session=s)
            if not r:raise RuntimeError("Lost mail worker lease")
            if "raw_bytes" in patch:self.db.mail_quota.update_one({"_id":row["project"]},{"$inc":{"queued_bytes":-r["raw_bytes"]}},session=s)
        self._tx(run)
