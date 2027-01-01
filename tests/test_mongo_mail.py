"""Offline mail contract tests; mongomock does NOT model transaction isolation."""
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from email.policy import SMTP
import os
from urllib.parse import urlsplit
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
pytest.importorskip("pymongo")
from growthsent_workspace.mongo_storage import MongoStorage, MongoCatalog, IDENTITY, SUPPORT_COLLECTIONS, SUPPORT_INDEXES
from growthsent_workspace.mongo_mail import MongoMailStore, CHUNK
from growthsent_workspace.storage import StorageUnavailable
from growthsent_workspace.main import create_app
from growthsent_workspace import mail_inbound as incoming, mail_outbound as out

W="http://127.0.0.1:8011"; A="hi@alpha.test"; B="support@alpha.test"; ORIGIN="http://127.0.0.1:3000"
@pytest.fixture
def native(monkeypatch):
    mock=pytest.importorskip("mongomock")
    monkeypatch.setattr("growthsent_workspace.mongo_storage.MongoClient",mock.MongoClient)
    db=MongoStorage("mongodb://localhost:27017","gs_test_"+uuid4().hex,require_initialized=False)
    db.transaction=lambda cb:cb(None);db.initialize()
    yield db
    db.close()

def provision(store,p,domain="alpha.test",address=A):
    d=store.create_domain(p,domain)
    store.verify_domain(p,domain,d["txt_value"]);store.create_mailbox(p,address)
    return d

def blob(attachment=b"abc"):
    msg=EmailMessage(policy=SMTP);msg["From"]="tester@elsewhere.test";msg["To"]=B
    msg["Subject"]="Grant [Q1]";msg["Message-ID"]="<t1@elsewhere.test>";msg.set_content("Evaluation notes")
    msg.add_attachment(attachment,maintype="application",subtype="pdf",filename="document.pdf")
    return msg.as_bytes()

def test_http_owner_mail_journey(native,tmp_path):
    app=create_app(mongo_storage=native,base_origin=W);s=app.state.mail_store;c=app.state.catalog
    pwd="Synthetic-testing-only-3613"; user=c.add_user("alpha@owner.test",pwd);other=c.add_user("beta@owner.test",pwd)
    p=c.create_project(user["id"],"one",ORIGIN)["id"];b=c.create_project(other["id"],"two",ORIGIN)["id"]
    base="/api/workspace/projects/"+p+"/mail"
    with TestClient(app,base_url=W) as client,TestClient(app,base_url=W) as foreign:
        assert client.post("/api/workspace/login",json={"email":user["email"],"password":pwd}).status_code==200
        assert foreign.post("/api/workspace/login",json={"email":other["email"],"password":pwd}).status_code==200
        assert client.get("/api/workspace/capabilities").json()["external_delivery"] is False
        d=client.post(base+"/domains",json={"domain":"alpha.test"}).json()["domain"]
        s.verify_domain(p,"alpha.test",d["txt_value"])
        assert client.post(base+"/mailboxes",json={"address":A}).status_code==201
        assert client.post(base+"/aliases",json={"address":B,"target":A}).status_code==201
        raw=blob(b"x"*(CHUNK+7))
        def deliver():
            return incoming.ingest(s,rcpt_to=[A,B],envelope_from="sender@elsewhere.test",raw=raw,delivery_id="m1")
        r=deliver();assert r["count"]==1;mid=r["messages"][0]["id"];assert deliver()["messages"][0]["duplicate"]
        assert client.get(base+"/messages").json()["messages"][0]["id"]==mid
        assert client.get(base+"/messages/"+mid).json()["message"]["text"].strip()=="Evaluation notes"
        assert s.get_raw(p,mid)==raw
        assert s.get_attachment(p,mid,0)["data"]==b"x"*(CHUNK+7)
        assert s.list_messages(p,sender="TESTER",subject="[Q1]",has_attachments=True)[0]["id"]==mid
        assert s.list_messages(p,subject="literal.*") == []
        assert [m["id"] for m in s.list_messages(p,unread=True,starred=False)]==[mid]
        assert s.list_messages(p,unread=False)==[] and s.list_messages(p,starred=True)==[]
        s.update_message(p,mid,is_read=True,starred=True)
        assert [m["id"] for m in s.list_messages(p,unread=False,starred=True)]==[mid]
        assert s.list_messages(p,unread=True)==[] and s.list_messages(b,unread=False,starred=True)==[]
        s.update_message(p,mid,is_read=False,starred=False)
        assert foreign.get(base+"/messages/"+mid).status_code in (403,404)
        with pytest.raises(KeyError):s.get_attachment(b,mid,0)
        drafted=client.post(base+"/drafts",json={"mailbox":A,"from_address":B,"to":["Receiver@example.test"],"body":"Reply",
            "subject":"Thanks","attachments":[{"filename":"note.txt","content_type":"text/plain","data_base64":"ZGF0YQ=="}]})
        assert drafted.status_code==201,drafted.text
        draft=drafted.json()["message"]
        edit=client.put(base+"/drafts/"+draft["id"],json={"mailbox":A,"from_address":B,"to":["Receiver@example.test"],
            "body":"Reply again","subject":"Thanks"})
        assert edit.status_code==200,edit.text
        assert edit.json()["message"]["attachments"]==[]
        qurl=base+"/drafts/"+draft["id"]+"/send"; payload={"idempotency_key":"stable","reply_to_id":mid}
        queued=client.post(qurl,json=payload);assert queued.status_code==202,queued.text
        qid=queued.json()["delivery"]["id"];assert client.post(qurl,json=payload).json()["delivery"]["id"]==qid
        assert s.storage_usage(p)["queued_bytes"]>0
        with pytest.raises(ValueError):out.drain_one(s)
        done=out.drain_one(s,out.LocalSpool(tmp_path));assert done["status"]=="sent";assert (tmp_path/(qid+".eml")).exists()
        assert s.storage_usage(p)["queued_bytes"]==0
        assert s.thread_messages(p,draft["thread_id"])[0]["id"]==draft["id"]
        sent=s.get_message(p,done["sent_item"]);assert sent["thread_id"]==r["messages"][0]["thread_id"]
        assert s.delete_message(p,mid)["folder"]=="trash"
        assert s.purge_message(p,mid)["deleted"];assert deliver()["messages"][0]["duplicate"]
        assert client.get(base+"/messages/"+mid).status_code==404
        assert native.db.mail_blobs.count_documents({"project_id":p,"mid":mid})==0

def test_verified_domain_lease_and_reclaim(native):
    s=MongoMailStore(native);d="tenant.example";addr="desk@tenant.example"
    token=s.create_domain("p",d)["txt_value"]
    with pytest.raises(ValueError):s.verify_domain("p",d,token)
    assert s.observe_domain("p",d,token,True)["verified"];s.create_mailbox("p",addr)
    assert s.resolve(addr)["project_id"]=="p"
    assert not s.observe_domain("p",d,token,False)["verified"]
    assert not s.resolve(addr)
    with pytest.raises(ValueError):s.observe_domain("p",d,token,True)
    token=s.list_domains("p")[0]["txt_value"];s.observe_domain("p",d,token,True)
    native.db.mail_domains.update_one({"project_id":"p","domain":d},{"$set":{"verified_until":1}})
    assert not s.list_domains("p")[0]["verified"] and s.resolve(addr) is None
    token2=s.create_domain("q",d)["txt_value"];s.observe_domain("q",d,token2,True)
    s.create_mailbox("q",addr);assert s.resolve(addr)["project_id"]=="q"
    assert not s.list_domains("p")[0]["verified"]
    assert not s.list_messages("q")

def test_quota_local_queue_conflicts_and_worker_ambiguity(native,monkeypatch,tmp_path):
    import growthsent_workspace.mail_store as m
    s=MongoMailStore(native);provision(s,"p")
    args=dict(from_address=A,to=["r@example.test"],subject="test",body="hi",idempotency_key="a")
    first=out.submit(s,"p",**args); qid=first["id"]
    with pytest.raises(out.ConflictError):out.submit(s,"p",**dict(args,body="changed"))
    with pytest.raises(KeyError):out.get_status(s,"q",qid)
    assert out.cancel(s,"p",qid)["status"]=="cancelled" and s.storage_usage("p")["queued_bytes"]==0
    assert out.cancel(s,"p",qid)["status"]=="cancelled"
    monkeypatch.setattr(out,"MAX_DAILY_ENVELOPES",1)
    with pytest.raises(out.QuotaError):out.submit(s,"p",**dict(args,idempotency_key="b"))
    monkeypatch.setattr(out,"MAX_DAILY_ENVELOPES",200)
    second=out.submit(s,"p",**dict(args,idempotency_key="b"))
    claim=s.queue_claim(second["available"],"spool")
    assert claim["status"]=="sending"
    assert s.queue_claim(claim["lease_end"]+1,"spool") is None
    assert out.get_status(s,"p",second["id"])["status"]=="uncertain"
    with pytest.raises(out.ConflictError):out.cancel(s,"p",second["id"])
    assert out.drain_one(s,out.LocalSpool(tmp_path)) is None
    monkeypatch.setattr(m,"MAX_QUOTA",3)
    with pytest.raises(ValueError,match="storage limit"):s.save_draft("p",A,{"text":"full"})
    assert not s.list_messages("p",folder="drafts")

def test_folder_counts_transitions_isolation_and_outbox(native):
    s=MongoMailStore(native);provision(s,"p");provision(s,"q","beta.test","hi@beta.test")
    keys=("inbox","sent","drafts","archive","spam","trash")
    zero={k:{"total":0,"unread":0} for k in keys}
    assert tuple(s.folder_counts("p").keys())==keys
    assert s.folder_counts("p")==zero and s.folder_counts("q")==zero
    inbound=incoming.ingest(s,rcpt_to=[A],envelope_from="sender@elsewhere.test",raw=blob(),delivery_id="fc-in")["messages"][0]["id"]
    s.deliver_inbound(rcpt_to=[A],envelope_from="spam@elsewhere.test",raw=b"Subject: spam\r\n\r\nbody",
        parsed={"subject":"Spam","text":"spam"},delivery_key="fc-spam",spam=True)
    s.save_draft("p",A,{"from_addr":A,"to":["r@example.test"],"subject":"Draft","text":"d"})
    s.save_sent("p",A,A,["r@example.test"],b"sent",{"subject":"Sent","text":"s"},"fc-sent")
    out.submit(s,"p",from_address=A,to=["r@example.test"],subject="Queued",body="q",idempotency_key="fc-q1")
    counts=s.folder_counts("p")
    assert "outbox" not in counts
    assert counts=={"inbox":{"total":1,"unread":1},"sent":{"total":1,"unread":0},
                    "drafts":{"total":1,"unread":0},"archive":{"total":0,"unread":0},
                    "spam":{"total":1,"unread":1},"trash":{"total":0,"unread":0}}
    assert s.folder_counts("q")==zero
    s.update_message("p",inbound,is_read=True)
    assert s.folder_counts("p")["inbox"]=={"total":1,"unread":0}
    s.update_message("p",inbound,is_read=False)
    assert s.folder_counts("p")["inbox"]=={"total":1,"unread":1}
    s.update_message("p",inbound,folder="archive")
    c=s.folder_counts("p")
    assert c["inbox"]=={"total":0,"unread":0} and c["archive"]=={"total":1,"unread":1}
    s.delete_message("p",inbound)
    c=s.folder_counts("p")
    assert c["archive"]=={"total":0,"unread":0} and c["trash"]=={"total":1,"unread":1}
    s.update_message("p",inbound,folder="inbox")
    c=s.folder_counts("p")
    assert c["trash"]=={"total":0,"unread":0} and c["inbox"]=={"total":1,"unread":1}
    s.delete_message("p",inbound);s.purge_message("p",inbound)
    assert s.folder_counts("p")["trash"]=={"total":0,"unread":0}
    native.db.mail_items.insert_one({"_id":"legacy1","id":"legacy1","project_id":"p","mailbox":A,
        "direction":"inbound","folder":"custom_legacy","is_read":False})
    assert tuple(s.folder_counts("p").keys())==keys

def test_folder_counts_pymongo_error_sanitized(native,monkeypatch):
    from pymongo.errors import PyMongoError
    s=MongoMailStore(native)
    def fail_aggregate(*args,**kwargs):
        raise PyMongoError("mongodb://secret-host.test")
    monkeypatch.setattr(native.db.mail_items,"aggregate",fail_aggregate)
    with pytest.raises(StorageUnavailable,match="Mail storage is unavailable") as exc:
        s.folder_counts("p")
    assert "secret-host.test" not in str(exc.value)

def test_schema_upgrade_and_readiness(native):
    d=native.db
    for name in set(d.list_collection_names())-set(SUPPORT_COLLECTIONS):d.drop_collection(name)
    d.workspace_identity.update_one({"_id":IDENTITY},{"$set":{"version":1}})
    d.users.insert_one({"_id":"sentinel","email":"kept@owner.test"})
    with pytest.raises(StorageUnavailable):native.readiness(verify_indexes=True)
    d.create_collection("mail_items")
    with pytest.raises(StorageUnavailable,match="adoption"):native.upgrade_mail()
    d.drop_collection("mail_items");native.upgrade_mail();native.upgrade_mail()
    assert d.users.find_one({"_id":"sentinel"}) is not None;native.readiness(verify_indexes=True)
    d.mail_tools_labels.drop_indexes()
    with pytest.raises(StorageUnavailable):native.readiness(verify_indexes=True)

def test_real_local_replica_parallel_replay_and_rollback(tmp_path):
    """Opt in only a disposable local replica set, never a remote/Atlas endpoint."""
    uri=os.environ.get("GROWTHSENT_LOCAL_REPLICA_TEST_URI","")
    if not uri:pytest.skip("No disposable local replica set supplied")
    parsed=urlsplit(uri)
    if parsed.scheme!="mongodb" or parsed.hostname not in ("localhost","127.0.0.1","::1") or "," in parsed.netloc:
        pytest.fail("Local disposable replica set URI required")
    name="gs_test_"+uuid4().hex;db=MongoStorage(uri,name,require_initialized=False)
    try:
        db.initialize();s=MongoMailStore(db);provision(s,"p");raw=blob()
        def send(_):return incoming.ingest(s,rcpt_to=[A],envelope_from="sender@elsewhere.test",raw=raw,delivery_id="one")
        with ThreadPoolExecutor(max_workers=4) as ex:results=list(ex.map(send,range(4)))
        assert len({r["messages"][0]["id"] for r in results})==1
        assert len(s.list_messages("p"))==1
        # Four clients submitting the same op create one durable queue record.
        args=dict(from_address=A,to=["r@example.test"],subject="qa",body="hello",idempotency_key="batch")
        with ThreadPoolExecutor(max_workers=4) as ex:
            receipts=list(ex.map(lambda _:out.submit(s,"p",**args),range(4)))
        assert len({r["id"] for r in receipts})==1
        done=out.drain_one(s,out.LocalSpool(tmp_path))
        assert done["status"]=="sent" and len(s.list_messages("p",folder="sent"))==1
        assert s.storage_usage("p")["queued_bytes"]==0
        fresh=MongoStorage(uri,name)
        try:
            assert MongoMailStore(fresh).get_message("p",done["sent_item"])["subject"]=="qa"
        finally:fresh.close()
        original=s._put_blob
        def fail_after_write(*a):
            original(*a);raise RuntimeError("synthetic failure")
        s._put_blob=fail_after_write
        with pytest.raises(RuntimeError):s.save_draft("p",A,{"text":"rollback me"})
        assert not s.list_messages("p",folder="drafts")
    finally:
        assert name.startswith("gs_test_");db.client.drop_database(name);db.close()
