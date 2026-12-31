"""Founder and visitor release contract; no real accounts, credential or cloud dependency."""
from contextlib import ExitStack
from importlib.util import find_spec
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from growthsent_workspace.main import create_app
from growthsent_workspace.storage import initialize

BASE = "http://127.0.0.1:8011"
APP = "http://127.0.0.1:3000"
PREFIX = "/api/workspace"

@pytest.fixture(params=["sqlite","mongo-mock"])
def workspace(request, tmp_path, monkeypatch):
    if request.param == "sqlite":
        initialize(tmp_path)
        app=create_app(data_dir=tmp_path,base_origin=BASE)
    else:
        pytest.importorskip("pymongo")
        from growthsent_workspace.mongo_storage import MongoStorage
        mongo=pytest.importorskip("mongomock")
        monkeypatch.setattr("growthsent_workspace.mongo_storage.MongoClient",mongo.MongoClient)
        db=MongoStorage("mongodb://localhost","gs_test_"+uuid4().hex,require_initialized=False)
        db.transaction=lambda cb:cb(None)  # route semantics, not evidence of replica-set concurrency
        db.initialize()
        app=create_app(mongo_storage=db,base_origin=BASE)
    app.state.catalog.hosted_support_base=BASE
    return app

def actor(stack,app,label):
    client=stack.enter_context(TestClient(app,base_url=BASE))
    email=label+"@example.test"
    password="Synthetic fixture password"
    app.state.catalog.add_user(email,password)
    assert client.post(PREFIX+"/login",json={"email":email,"password":password}).status_code==200
    project=client.post(PREFIX+"/projects",json={"name":label,"origin":APP})
    assert project.status_code==201
    return client,project.json()["project"]["id"]

def test_mixed_private_thread_controls(workspace):
    with ExitStack() as stack:
        founder,pid=actor(stack,workspace,"founder")
        other,other_pid=actor(stack,workspace,"other")
        visitor=stack.enter_context(TestClient(workspace,base_url=BASE))
        path=f"/p/{pid}/api/requests"
        name="Private fact only the founder should see."
        public={"space":"general","name":"Visitor","subject":"Receipt","body":"Billing question."}
        intake={"Idempotency-Key":"synthetic-intake-test01","X-GrowthSent-Recovery":"r"*43}
        got=visitor.post(path,json=public,headers=intake)
        assert got.status_code==201,got.text
        token=got.json()["access_token"]; tid=got.json()["thread"]["id"]
        auth={"Authorization":"Bearer "+token}
        owner=f"{PREFIX}/projects/{pid}/threads/{tid}"
        owner_list=owner.rsplit("/",1)[0]
        key={"Idempotency-Key":"synthetic-note-test0001"}
        for _ in range(2):
            note=founder.post(owner+"/private-notes",json={"body":name},headers=key)
            assert note.status_code==201,note.text
            assert [m["kind"] for m in note.json()["messages"]]==["reply","internal_note"]
        assert founder.post(owner+"/private-notes",json={"body":"changed"},headers=key).status_code==409
        assert visitor.post(owner+"/private-notes",json={"body":"unavailable"}).status_code==401
        assert other.post(owner+"/private-notes",json={"body":"unavailable"}).status_code==404
        assert name not in str(visitor.get(f"{path}/{tid}",headers=auth).json())
        assert name not in str(visitor.post(path,json=public,headers=intake).json())
        for _ in range(2):
            out=visitor.post(f"{path}/{tid}/replies",json={"body":"More context"},headers={**auth,"Idempotency-Key":"synthetic-visitor-test0001"})
            assert out.status_code==201,out.text
            assert [m["body"] for m in out.json()["messages"]]==["Billing question.","More context"]
        owned=founder.post(owner+"/replies",json={"body":"Here is your receipt."})
        assert [m["body"] for m in owned.json()["messages"]]==["Billing question.",name,"More context","Here is your receipt."]
        assert not other.patch(owner,json={"space":"bugs"}).is_success
        assert founder.patch(owner,json={"space":"not-a-space"}).status_code==422
        assert founder.patch(owner,json={"space":"billing","status":"open"}).status_code==422
        moved=founder.patch(owner,json={"space":"billing"})
        assert moved.status_code==200 and moved.json()["space"]=="billing"
        assert len(moved.json()["messages"])==4
        assert founder.get(owner_list+"?space=general").json()["threads"]==[]
        assert founder.get(owner_list+"?space=billing").json()["threads"][0]["id"]==tid
        assert other.get(f"{PREFIX}/projects/{other_pid}/threads").json()["threads"]==[]
        assert founder.patch(owner,json={"status":"closed"}).json()["status"]=="closed"
        assert founder.post(owner+"/private-notes",json={"body":"Later"}).status_code==409
        assert founder.patch(owner,json={"status":"open"}).json()["status"]=="open"
        assert founder.post(owner+"/revoke-access",json={}).is_success
        assert visitor.get(f"{path}/{tid}",headers=auth).status_code==404
        assert name in str(founder.get(owner).json()["messages"])

def test_hosted_grants_enable_only_on_exact_consumption(workspace):
    with ExitStack() as stack:
        founder,pid=actor(stack,workspace,"owner")
        other,_=actor(stack,workspace,"second")
        c=workspace.state.catalog; base=f"{PREFIX}/projects/{pid}"
        fp="c"*64
        plan={"mode":"overlay_and_page","fingerprint":fp}
        hosted=BASE+"/p/"+pid+"/full/"
        def approve():
            r=founder.post(base+"/install-approvals",json=plan)
            assert r.status_code==201,r.text
            return r.json()["grant"]
        def consume(grant, url=hosted):
            return founder.post(PREFIX+"/install-check/"+pid,
                headers={"Authorization":"Bearer "+grant},json={**plan,"app_origin":APP,"support_origin":url})
        assert c.hosted_page_url(pid)==hosted
        assert c.hosted_binding(pid) is None
        assert other.post(base+"/install-approvals",json=plan).status_code==404
        grant=approve()
        assert c.hosted_binding(pid) is None
        assert consume(grant,hosted.replace(pid,"0"*32)).status_code==403
        assert consume(grant).status_code==200
        first=c.hosted_binding(pid); assert first[0]==hosted
        assert consume(grant).status_code==403
        plan["mode"]="overlay"
        assert consume(approve(),None).status_code==200
        assert c.hosted_binding(pid) is None
        plan["mode"]="overlay_and_page"
        assert consume(approve()).status_code==200
        assert c.hosted_binding(pid)[1]>first[1]
        c.hosted_support_base="http://127.0.0.1:8901"
        assert c.hosted_binding(pid) is None
        c.hosted_support_base=BASE
        assert founder.patch(base,json={"name":"new name","origin":"http://127.0.0.1:3001"}).status_code==200
        assert c.hosted_binding(pid) is None

def test_durable_visitor_quota_routes(workspace,monkeypatch):
    from relaydesk import operations as op
    from datetime import timedelta, datetime, timezone
    monkeypatch.setattr(op,"DAILY_VISITOR_THREADS",1)
    monkeypatch.setattr(op,"VISITOR_MESSAGES_PER_THREAD",2)
    with ExitStack() as stack:
        owner,pid=actor(stack,workspace,"limits")
        _,second=actor(stack,workspace,"separate")
        guest=stack.enter_context(TestClient(workspace,base_url=BASE))
        path=f"/p/{pid}/api/requests"
        value={"space":"bugs","name":"test","subject":"Widget","body":"Opening"}
        initial={"Idempotency-Key":"synthetic-intake-test01","X-GrowthSent-Recovery":"r"*43}
        # Imported mail is not a visitor admission even if created today.
        workspace.state.catalog.thread_store(pid).create_mail_ticket("synthetic",space="bugs",subject="mail",sender="mail",body="mail")
        data=guest.post(path,json=value,headers=initial).json()
        tid=data["thread"]["id"]; token={"Authorization":"Bearer "+data["access_token"]}
        replay=guest.post(path,json=value,headers=initial)
        assert replay.status_code==201 and replay.json()["thread"]["id"]==tid
        assert guest.post(path,json={**value,"body":"other"},headers=initial).status_code==409
        limit=guest.post(path,json=value)
        assert limit.status_code==429 and 1<=int(limit.headers["Retry-After"])<=86400
        assert "daily" in limit.json()["detail"]
        assert guest.post(f"/p/{second}/api/requests",json=value).status_code==201
        uri=f"{path}/{tid}/replies"; turn={"Idempotency-Key":"synthetic-visitor-test0001",**token}
        assert guest.post(uri,json={"body":"Follow-up"},headers=turn).status_code==201
        limit=guest.post(uri,json={"body":"Third"},headers=token)
        assert limit.status_code==429 and "conversation" in limit.json()["detail"]
        assert guest.post(uri,json={"body":"Follow-up"},headers=turn).status_code==201
        assert guest.post(uri,json={"body":"Changed"},headers=turn).status_code==409
        own=f"{PREFIX}/projects/{pid}/threads/{tid}"
        assert owner.post(own+"/private-notes",json={"body":"Owner note"}).status_code==201
        assert owner.post(own+"/replies",json={"body":"Thanks"}).status_code==201
        assert len(guest.get(path+"/"+tid,headers=token).json()["messages"])==3
        # Boundary is next UTC calendar day, not 24 hours since last write.
        tomorrow=(datetime.now(timezone.utc)+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
        mods=["relaydesk.store"]
        if find_spec("pymongo"): mods.append("growthsent_workspace.mongo_storage")
        for mod in mods:
            monkeypatch.setattr(mod+"._now",lambda:tomorrow.isoformat(timespec="microseconds"))
        assert guest.post(path,json=value).status_code==201

def test_sqlite_parallel_last_slot_and_restart(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from fastapi import HTTPException
    from relaydesk import operations as op
    from relaydesk.store import Store
    path=tmp_path/"synthetic-quotas.sqlite"
    store=Store(path)
    monkeypatch.setattr(op,"DAILY_VISITOR_THREADS",1)
    monkeypatch.setattr(op,"VISITOR_MESSAGES_PER_THREAD",2)
    def result(fn):
        try: return fn()
        except HTTPException as exc:
            assert exc.status_code==429
            return None
    def create(_):
        return result(lambda:store.create_thread("bugs","Test","visitor","body",None,"synthetic-token"))
    with ThreadPoolExecutor(max_workers=4) as pool:
        winners=[x for x in pool.map(create,range(8)) if x]
        assert len(winners)==1
        tid=winners[0]["id"]
        def reply(_):
            return result(lambda:store.add_message(tid,"visitor","next","synthetic-token"))
        assert len([x for x in pool.map(reply,range(8)) if x])==1
    store.close()
    store=Store(path)
    assert create(0) is None and reply(0) is None and len(store.get_thread(tid)["messages"])==2
    store.close()
