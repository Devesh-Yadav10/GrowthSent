"""Route-contract tests using mongomock. Not a transaction/concurrency test.

Run real tests only with an explicitly supplied test deployment:
GROWTHSENT_MONGO_TEST_URI=... pytest tests/test_mongo_support.py
Each test runs in a unique gs_test_* DB. Never reuse production credentials.
"""
import os
import secrets
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("pymongo")
from growthsent_workspace.mongo_storage import MongoStorage
from growthsent_workspace.main import create_app
from growthsent_workspace.embed import StandaloneSupport
from relaydesk import operations as op

W="http://127.0.0.1:8011"; F="http://127.0.0.1:3000"; Q="http://127.0.0.1:8013"
P="/api/workspace"; PASS="Synthetic Mongo test only"
PAYLOAD={"space":"bugs","subject":"Example","name":"Tester","body":"Synthetic request"}

@pytest.fixture(params=["mock","real"])
def storage(request,monkeypatch):
    uri=os.environ.get("GROWTHSENT_MONGO_TEST_URI")
    if request.param=="real":
        if not uri:pytest.skip("No explicitly configured test-only replica set")
        s=MongoStorage(uri,"gs_test_"+uuid4().hex,require_initialized=False)
    else:
        mock=pytest.importorskip("mongomock")
        monkeypatch.setattr("growthsent_workspace.mongo_storage.MongoClient",mock.MongoClient)
        s=MongoStorage("mongodb://localhost:27017","gs_test_"+uuid4().hex,require_initialized=False)
        # Mongomock doesn't implement sessions/transactions. Keep explicit,
        # sequential behavioral verification separate from real server tests.
        s.transaction=lambda cb:cb(None)
    s.initialize()
    yield s
    # Unique test database only; never drop GrowthSent or a provided DB name.
    if request.param=="real":
        cleanup=MongoStorage(uri,s.db.name,require_initialized=False)
        assert cleanup.db.name.startswith("gs_test_")
        cleanup.client.drop_database(cleanup.db.name)
        cleanup.close()
    s.close()


def test_support_workflow(storage, monkeypatch):
    app=create_app(mongo_storage=storage,base_origin=W)
    cat=app.state.catalog
    a=cat.add_user("one@example.test",PASS)
    b=cat.add_user("two@example.test",PASS)
    alpha=cat.create_project(a["id"],"Alpha",F)["id"]
    beta=cat.create_project(b["id"],"Beta",F)["id"]
    cat.register_support_page(alpha,Q)
    with TestClient(app,base_url=W) as founder, TestClient(app,base_url=W) as other, TestClient(app,base_url=W) as visitor:
        assert founder.get("/healthz").json()=={"status":"ok"}
        assert founder.get(P+"/capabilities").json()["mail"] is True
        assert founder.get(P+"/projects").status_code==401
        assert founder.post(P+"/login",json={"email":"one@example.test","password":PASS}).status_code==200
        assert other.post(P+"/login",json={"email":"two@example.test","password":PASS}).status_code==200
        assert founder.get(P+"/me").json()["capabilities"]["mail"] is True
        assert [x["id"] for x in founder.get(P+"/projects").json()["projects"]]==[alpha]
        assert founder.get(P+f"/projects/{alpha}/mail/messages").json()=={"messages":[]}
        assert visitor.get(f"/p/{alpha}/widget").status_code==200
        base=f"/p/{alpha}/api/requests"
        key=secrets.token_hex(16); proof=secrets.token_urlsafe(32)
        headers={"Idempotency-Key":key,"X-GrowthSent-Recovery":proof}
        r=visitor.post(base,json=PAYLOAD,headers=headers);assert r.status_code==201,r.text
        payload=r.json();tid=payload["thread"]["id"];bearer={"Authorization":"Bearer "+payload["access_token"]}
        assert visitor.post(base,json=PAYLOAD,headers=headers).json()==payload
        assert visitor.post(base,json={**PAYLOAD,"subject":"changed"},headers=headers).status_code==409
        assert visitor.get(f"/p/{beta}/api/requests/{tid}",headers=bearer).status_code==404
        owner=P+f"/projects/{alpha}/threads/{tid}"
        assert other.get(owner).status_code==404
        h={"Idempotency-Key":secrets.token_hex(16)}
        assert founder.post(owner+"/replies",json={"body":"Owner reply"},headers=h).status_code==201
        assert founder.post(owner+"/replies",json={"body":"Owner reply"},headers=h).status_code==201
        assert len(visitor.get(base+"/"+tid,headers=bearer).json()["messages"])==2
        assert founder.post(owner+"/notes",json={"body":"No"},headers=h).status_code==409
        assert founder.patch(owner,json={"status":"closed"}).status_code==200
        assert visitor.post(base+"/"+tid+"/replies",json={"body":"Late"},headers=bearer).status_code==409
        assert founder.patch(owner,json={"status":"open"}).status_code==200
        code=visitor.post(base+"/"+tid+"/handoff",json={"origin":Q},headers=bearer).json()["code"]
        with TestClient(StandaloneSupport(cat,alpha),base_url=Q) as support:
            r=support.post("/api/requests/"+tid+"/redeem",json={"code":code});assert r.status_code==200,r.text
            bh={"Authorization":"Bearer "+r.json()["access_token"]}
            assert support.get("/api/requests/"+tid,headers=bh).status_code==200
            assert support.post("/api/requests/"+tid+"/redeem",json={"code":code}).status_code==404
            assert founder.post(owner+"/revoke-access",json={}).status_code==200
            assert support.get("/api/requests/"+tid,headers=bh).status_code==404
        assert visitor.get(base+"/"+tid,headers=bearer).status_code==404
        assert visitor.post(base,json=PAYLOAD,headers=headers).status_code==404
        assert founder.get(owner).status_code==200
        assert founder.post(P+"/logout",json={}).status_code==200
        assert founder.get(P+"/me").status_code==401
        # no auth secrets in thread payload
        assert "digest" not in str(payload["thread"])

def test_install_grants_and_readiness(storage, monkeypatch):
    from growthsent_workspace.storage import StorageUnavailable
    from datetime import datetime,timezone
    cat=__import__("growthsent_workspace.mongo_storage",fromlist=["MongoCatalog"]).MongoCatalog(storage)
    owner=cat.add_user("owner@example.test",PASS)
    other=cat.add_user("other@example.test",PASS)
    pid=cat.create_project(owner["id"],"One",F)["id"]
    fp="b"*64
    plan={"mode":"overlay","fingerprint":fp,"app_origin":F}
    assert cat.issue_install_grant(other["id"],pid,"overlay",fp) is None
    raw=cat.issue_install_grant(owner["id"],pid,"overlay",fp)
    assert not cat.consume_install_grant(pid,raw,{**plan,"fingerprint":"c"*64})
    assert cat.consume_install_grant(pid,raw,plan)
    assert not cat.consume_install_grant(pid,raw,plan)
    stale=cat.issue_install_grant(owner["id"],pid,"overlay",fp)
    cat.update_project(owner["id"],pid,"One",Q)
    cat.update_project(owner["id"],pid,"One",F)
    assert not cat.consume_install_grant(pid,stale,plan)
    expired=cat.issue_install_grant(owner["id"],pid,"overlay",fp)
    storage.db.install_grants.update_many({},{"$set":{"expires":datetime.fromtimestamp(0,timezone.utc)}})
    assert not cat.consume_install_grant(pid,expired,plan)
    with pytest.raises(StorageUnavailable):
        storage.initialize()
    storage.db.workspace_identity.delete_one({"_id":"growthsent-support-v1"})
    with pytest.raises(StorageUnavailable):
        storage.readiness()

def test_real_native_concurrent_reply_and_restart(storage):
    if not os.environ.get("GROWTHSENT_MONGO_TEST_URI") or storage.client.__class__.__module__.startswith("mongomock"):
        pytest.skip("Real replica set required for transaction and restart evidence")
    from concurrent.futures import ThreadPoolExecutor
    from growthsent_workspace.mongo_storage import MongoCatalog
    from relaydesk.security import token_hash
    cat=MongoCatalog(storage)
    owner=cat.add_user("realtest@example.test",PASS)
    pid=cat.create_project(owner["id"],"One",F)["id"]
    s=cat.thread_store(pid); digest=token_hash(secrets.token_urlsafe(32)); key=secrets.token_hex(16)
    def create(_):
        return s.create_thread("bugs","subject","V","one",None,digest,operation_key=key)["id"]
    with ThreadPoolExecutor(max_workers=6) as pool:
        ids=list(pool.map(create,range(12)))
        assert len(set(ids))==1
        tid=ids[0]
        def reply(_):return len(s.add_message(tid,"visitor","two",digest,operation_key=key)["messages"])
        assert set(pool.map(reply,range(12)))=={2}
    assert s.list_threads(query="two")[0]["id"]==tid
    restarted=MongoStorage(os.environ["GROWTHSENT_MONGO_TEST_URI"],storage.db.name)
    assert len(MongoCatalog(restarted).thread_store(pid).get_thread(tid,digest)["messages"])==2
    restarted.close()
