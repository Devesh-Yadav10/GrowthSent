"""Search integration contract tests. No real cloud data or Search index writes."""
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

pytest.importorskip("pymongo")
from growthsent_workspace import atlas_search as search
from growthsent_workspace.mongo_storage import MongoStorage
from growthsent_workspace.main import create_app
from growthsent_workspace.storage import StorageUnavailable

def test_mail_pipeline_filters_boost_and_projection():
    scope={"project_id":"tenant-a","mailbox":"hello@example.test","folder":"inbox",
           "created_at":{"$gte":"2026-01-01"},"attachments.0":{"$exists":True},"is_read":False,"starred":True}
    p=search.mail_pipeline(scope,q="inovice",sender="alice",subject="grant",limit=21,offset=20)
    c=p[0]["$search"]["compound"]
    assert c["filter"]==[{"equals":{"path":k,"value":scope[k]}} for k in ("project_id","mailbox","folder")]
    assert c["must"][0]["compound"]["should"][0]["text"]["fuzzy"]["maxEdits"]==1
    assert "attachments.filename" in c["must"][0]["compound"]["should"][0]["text"]["path"]
    assert c["must"][0]["compound"]["should"][1]["text"]["score"]["boost"]["value"]==4
    assert c["must"][1]["compound"]["should"][0]["text"]["path"]=="from_addr"
    assert c["must"][2]["compound"]["should"][0]["text"]["path"]=="subject"
    assert c["must"][0]["compound"]["should"][2]["autocomplete"]["path"]=="subject"
    assert p[1]=={"$match":scope}
    assert p[-3: -1]==[{"$skip":20},{"$limit":21}]
    assert p[-1]["$project"]["text"]==0
    assert p[-1]["$project"]["_search_score"]==0
    assert "$search" in search.mail_pipeline({"project_id":"p"},subject="invoice")[0]
    assert "fuzzy" not in search.mail_pipeline({"project_id":"p"},q="a")[0]["$search"]["compound"]["must"][0]["compound"]["should"][0]["text"]
    with pytest.raises(ValueError):search.mail_pipeline(scope,q="xyz",offset=10001)

def test_support_both_sources_group_and_rescope():
    scope={"project_id":"p","space":"billing","status":"open"}
    p=search.support_pipeline(scope,"reciept",limit=2,offset=1)
    assert p[0]["$search"]["index"]==search.THREAD_INDEX
    assert p[1]["$match"]==scope
    union=p[3]["$unionWith"]
    assert union["coll"]=="messages"
    assert union["pipeline"][0]["$search"]["index"]==search.BODY_INDEX
    assert union["pipeline"][0]["$search"]["compound"]["filter"]==[{"equals":{"path":"project_id","value":"p"}}]
    assert union["pipeline"][1]["$match"]=={"project_id":"p"}
    assert p[4]["$group"]["_id"]=="$tid"
    assert p[5]["$lookup"]["pipeline"]==[{"$match":scope}]
    assert p[-1]["$match"]==scope
    assert p[-4:-2]==[{"$skip":1},{"$limit":2}]

def test_static_private_index_definitions():
    defs=search.index_plan()
    assert set(defs)=={"mail_items","threads","messages"}
    for data in defs.values():
        mapping=data["definition"]["mappings"]
        assert mapping["dynamic"] is False
        assert mapping["fields"]["project_id"]=={"type":"token","normalizer":"none"}
        assert "storedSource" not in data["definition"]
    assert set(defs["messages"]["definition"]["mappings"]["fields"])=={"project_id","body"}
    assert "bcc" not in defs["mail_items"]["definition"]["mappings"]["fields"]
    assert "raw" not in str(defs)
    # Copy is independent; callers cannot modify canonical index dictionaries.
    defs["messages"]["definition"]["mappings"]["fields"].clear()
    assert search.index_plan()["messages"]["definition"]["mappings"]["fields"]

def mock_db():
    db={c:MagicMock() for c in search.INDEXES}
    for c,(name,definition) in search.INDEXES.items():
        db[c].list_search_indexes.return_value=[{"name":name,"status":"READY",
              "queryable":True,"latestDefinition":deepcopy(definition)}]
    return db

def test_ready_index_check_and_no_silent_empty(monkeypatch):
    db=mock_db()
    storage=SimpleNamespace(db=db)
    db["mail_items"].aggregate.return_value=[]
    assert search.ranked_mail(storage,{"project_id":"p"},q="grant")==[]
    assert db["mail_items"].aggregate.call_count==1
    assert db["mail_items"].list_search_indexes.call_count==1
    search.ranked_mail(storage,{"project_id":"p"},q="grant")
    assert db["mail_items"].list_search_indexes.call_count==1
    storage._search_ready_until={}
    db["mail_items"].list_search_indexes.return_value=[]
    with pytest.raises(search.AtlasSearchUnavailable):search.ranked_mail(storage,{"project_id":"p"},q="grant")
    assert db["mail_items"].aggregate.call_count==2
    db["mail_items"].list_search_indexes.side_effect=search.PyMongoError("private database detail")
    with pytest.raises(StorageUnavailable,match="temporarily|unavailable"):search.ranked_mail(storage,{"project_id":"p"},q="grant")

def test_definition_inspection_refuses_mismatch():
    db=mock_db()
    row=db["threads"].list_search_indexes.return_value[0]
    row["latestDefinition"]["mappings"]["fields"]["subject"][0]["indexOptions"]="offsets"
    assert search.inspect_indexes(db)["threads"]["matches"]
    row["latestDefinition"]["mappings"]["fields"]["guest_token"]={"type":"string"}
    assert not search.inspect_indexes(db)["threads"]["matches"]

@pytest.fixture
def workspace(monkeypatch):
    mock=pytest.importorskip("mongomock")
    monkeypatch.setattr("growthsent_workspace.mongo_storage.MongoClient",mock.MongoClient)
    storage=MongoStorage("mongodb://localhost:27017","gs_test_"+uuid4().hex,
                         require_initialized=False,search_mode="atlas")
    storage.transaction=lambda cb:cb(None)
    storage.initialize()
    app=create_app(mongo_storage=storage)
    c=app.state.catalog
    user=c.add_user("a@example.test","Synthetic-password-123")
    other=c.add_user("b@example.test","Synthetic-password-123")
    p=c.create_project(user["id"],"Alpha","http://127.0.0.1:3000")["id"]
    p2=c.create_project(other["id"],"Beta","http://127.0.0.1:3000")["id"]
    yield storage,app,p,p2
    storage.close()

def test_real_http_routes_use_ranked_search_and_owner_filters(workspace,monkeypatch):
    s,app,p,p2=workspace
    seen=[]
    def mail(storage,scope,**kw):
        seen.append(("mail",scope,kw))
        return [{"id":"test","subject":"Invoice"}]
    def support(storage,scope,query,**kw):
        seen.append(("support",scope,{"query":query,**kw}))
        return []
    monkeypatch.setattr(search,"ranked_mail",mail)
    monkeypatch.setattr(search,"ranked_support",support)
    base="/api/workspace"
    with TestClient(app,base_url="http://127.0.0.1:8011") as c:
        assert c.post(base+"/login",json={"email":"a@example.test","password":"Synthetic-password-123"}).status_code==200
        assert c.get(base+"/me").json()["capabilities"]["search"]=="atlas"
        route=f"{base}/projects/{p}"
        assert c.get(route+"/mail/messages",params={"q":"inovice","folder":"inbox"}).json()["messages"][0]["id"]=="test"
        assert seen[-1][1]=={"project_id":p,"folder":"inbox"}
        r=c.get(route+"/mail/search",params={"q":"grant","folder":"all","sender":"alice","has_attachments":"true","after":"2026-01-01","unread":"true","starred":"false"})
        assert r.status_code==200,r.text
        assert seen[-1][1]=={"project_id":p,"created_at":{"$gte":"2026-01-01T00:00:00.000000+00:00"},"attachments.0":{"$exists":True},"is_read":False,"starred":False}
        assert seen[-1][2]["sender"]=="alice"
        assert c.get(route+"/threads",params={"q":"bililng","space":"billing","status":"open"}).status_code==200
        assert seen[-1][1]=={"project_id":p,"space":"billing","status":"open"}
        before=len(seen)
        assert c.get(f"{base}/projects/{p2}/mail/messages",params={"q":"grant"}).status_code==404
        assert c.get(f"{base}/projects/{p2}/threads",params={"q":"grant"}).status_code==404
        assert len(seen)==before
        assert c.get(route+"/mail/messages").status_code==200
        assert len(seen)==before
        def fail(*a,**kw):raise search.AtlasSearchUnavailable("private failure")
        monkeypatch.setattr(search,"ranked_mail",fail)
        r=c.get(route+"/mail/messages",params={"q":"grant"})
        assert r.status_code==503 and "browse your inbox" in r.json()["detail"]

def test_operator_only_create_missing_without_overwrite():
    class DB(dict):
        def list_collection_names(self):return list(self)
    db=DB(mock_db())
    db["mail_items"].list_search_indexes.return_value=[]
    search.create_missing_indexes(db)
    model=db["mail_items"].create_search_index.call_args.args[0]
    assert model.document["name"]==search.MAIL_INDEX
    assert model.document["definition"]==search.INDEXES["mail_items"][1]
    assert not db["threads"].create_search_index.called
    assert not db["messages"].create_search_index.called
    db["mail_items"].create_search_index.reset_mock()
    db["threads"].list_search_indexes.return_value[0]["latestDefinition"]["mappings"]["dynamic"]=True
    with pytest.raises(ValueError,match="conflict"):search.create_missing_indexes(db)
    assert not db["mail_items"].create_search_index.called
    db.pop("messages")
    with pytest.raises(ValueError,match="Initialize"):search.create_missing_indexes(db)
