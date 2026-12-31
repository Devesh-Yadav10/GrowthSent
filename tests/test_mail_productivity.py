"""Offline original router + persisted SQLite tests; separate sequential Mongo double."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from growthsent_workspace.main import create_app
from growthsent_workspace.mail_productivity import LIMITS,ProductivityStore, migrate_sqlite
from growthsent_workspace.mail_productivity_api import configure_productivity
from growthsent_workspace.storage import initialize

BASE="http://127.0.0.1:8011"
P="/api/workspace"
PASSWORD="Only for local tests 123"
BOX="founder@startup.test"
ALIAS="grants@startup.test"


def req(c,method,path,obj):
    return c.request(method,path,json=obj,headers={"Origin":BASE})


def ok(r):
    assert r.is_success, (r.status_code,r.text)
    return r.json()


@pytest.fixture
def setup(tmp_path):
    initialize(tmp_path)
    app=create_app(data_dir=tmp_path)
    # Source package may be assembled independently of main.py; mount the
    # actual product router ahead of the existing catch-all static mount.
    if not getattr(app.state,"mail_tools",None):
        mount=app.router.routes.pop()
        configure_productivity(app)
        app.router.routes.append(mount)
    for email in ("alpha@example.test","beta@example.test"):
        app.state.catalog.add_user(email,PASSWORD)
    with TestClient(app,base_url=BASE) as a, TestClient(app,base_url=BASE) as b:
        for c,email in ((a,"alpha@example.test"),(b,"beta@example.test")):
            ok(req(c,"POST",P+"/login",{"email":email,"password":PASSWORD}))
        p=ok(req(a,"POST",P+"/projects",{"name":"Test workspace"}))["project"]["id"]
        p2=ok(req(b,"POST",P+"/projects",{"name":"Other workspace"}))["project"]["id"]
        mail=app.state.mail_store
        domain=mail.create_domain(p,"startup.test")
        mail.verify_domain(p,"startup.test",domain["txt_value"])
        mail.create_mailbox(p,BOX)
        mail.create_alias(p,ALIAS,BOX)
        yield tmp_path,app,a,b,p,p2,mail


def test_csv_preview_and_confirm(setup, monkeypatch):
    _, app, a, b, p, p2, _ = setup
    path = P + f"/projects/{p}/mail/tools/contacts"
    existing = {"name": "Original", "email": "a@fixture.test"}
    ok(req(a, "POST", path, existing))
    body = {"text": '\ufeffemail,name\r\na@Fixture.TEST,Other\r\nA@fixture.test,"Zoë, QA"\r\n'
                    'A@fixture.test,Repeat\r\nbad,Invalid\r\nwrong\r\nb@fixture.test,B\r\nc@fixture.test,C'}
    assert req(b, "POST", path + "/preview", body).status_code == 404
    rows = ok(req(a, "POST", path + "/preview", body))["rows"]
    assert [r["status"] for r in rows] == [
        "duplicate", "ready", "duplicate", "invalid", "invalid", "ready", "ready"]
    assert rows[1]["name"] == "Zoë, QA"
    assert len(ok(a.get(path))["contacts"]) == 1
    batch = {"contacts": [{"name": r["name"], "email": r["email"]}
                          for r in rows if r["status"] == "ready"]}
    assert req(a, "POST", path + "/import", batch).status_code == 422
    batch["confirm"] = False
    assert req(a, "POST", path + "/import", batch).status_code == 422
    batch["confirm"] = True
    assert req(b, "POST", path + "/import", batch).status_code == 404
    # Another editor saves one of the proposed addresses before confirmation.
    ok(req(a, "POST", path, {"name": "Concurrent", "email": "b@fixture.test"}))
    monkeypatch.setitem(LIMITS, "contacts", 3)
    result = ok(req(a, "POST", path + "/import", batch))
    assert [r["status"] for r in result["rows"]] == ["added", "duplicate", "limit"]
    assert [r["status"] for r in ok(req(a, "POST", path + "/import", batch))["rows"]] == [
        "duplicate", "duplicate", "limit"]
    assert {r["name"] for r in ok(a.get(path))["contacts"]} == {"Original", "Concurrent", "Zoë, QA"}
    assert not ok(b.get(P + f"/projects/{p2}/mail/tools/contacts"))["contacts"]


def test_contact_csv_bounds_and_validation(setup):
    _, _, a, _, p, _, _ = setup
    path = P + f"/projects/{p}/mail/tools/contacts"
    for text in ["email,name", "name,name\na,b", 'name,email\n"unfinished',
                 "name,email\n" + "a,a@b.test\n" * 101, "name,email\n" + "é" * 33000]:
        assert req(a, "POST", path + "/preview", {"text": text}).status_code == 422
    result = ok(req(a, "POST", path + "/import", {
        "confirm": True, "contacts": [{"name": " ", "email": "bad@fixture.test"},
                                       {"name": "A", "email": "broken"}]}))
    assert [r["status"] for r in result["rows"]] == ["invalid", "invalid"]
    assert not ok(a.get(path))["contacts"]


def test_project_contacts_templates_signatures(setup):
    root,app,a,b,p,p2,mail=setup
    base=P+f"/projects/{p}/mail/tools"
    other=P+f"/projects/{p2}/mail/tools"
    assert b.get(base+"/contacts").status_code==404
    assert ok(a.get(base+"/contacts"))=={"contacts":[]}
    c={"name":"  Grant team ","email":"Team@External.TEST"}
    created=ok(req(a,"POST",base+"/contacts",c))["contact"]
    assert created["name"]=="Grant team" and created["email"]=="Team@external.test"
    assert req(a,"POST",base+"/contacts",c).status_code==422
    assert ok(a.get(base+"/contacts?q=external"))["contacts"]==[created]
    assert ok(b.get(other+"/contacts"))["contacts"]==[]
    c["name"]="Grant office"
    assert ok(req(a,"PUT",base+"/contacts/"+created["id"],c))["contact"]["name"]=="Grant office"
    assert req(b,"DELETE",other+"/contacts/"+created["id"],{}).status_code==404
    assert req(a,"PUT",base+"/signatures",{"address":"somebody@other.test","text":"No"}).status_code==403
    s={"address":ALIAS,"text":"Kunal\nStartup"}
    assert ok(req(a,"PUT",base+"/signatures",s))["signature"]==s
    assert ok(a.get(base+"/signatures"))["signatures"]==[s]
    t={"name":"Follow up","subject":"Application","body":"Thanks for the update."}
    template=ok(req(a,"POST",base+"/templates",t))["template"]
    assert ok(req(a,"PUT",base+"/templates/"+template["id"],dict(t,body="Thank you.")))["template"]["body"]=="Thank you."
    assert req(a,"PUT",base+"/templates/"+template["id"],dict(t,subject="Bad\nheader")).status_code==422
    # Reopen a new SQLite client to check these aren't per-process settings.
    from growthsent_workspace.mail_store import MailStore
    assert ProductivityStore(MailStore(root)).items(p,"signatures")==[s]
    assert ok(req(a,"DELETE",base+"/templates/"+template["id"],{}))=={}
    assert ok(req(a,"DELETE",base+"/signatures",{"address":ALIAS}))=={}
    assert ok(req(a,"DELETE",base+"/contacts/"+created["id"],{}))=={}
    assert not ok(a.get(base+"/contacts"))["contacts"]


def test_contact_search_and_alphabetical_sorting(setup):
    _,_,a,_,p,_,_=setup
    base=P+f"/projects/{p}/mail/tools/contacts"
    synthetic=[
        {"name":"Zora Lind","email":"zora@northwind.test"},
        {"name":"Straße Support","email":"desk@berlin-ops.test"},
        {"name":"alpha Desk","email":"info@NorthWind.TEST"},
        {"name":"Bram Vance","email":"bram@meridian-lab.test"},
    ]
    for entry in synthetic:
        ok(req(a,"POST",base,entry))

    expected_order=["alpha Desk","Bram Vance","Straße Support","Zora Lind"]
    for params in ({},{"q":""},{"q":"   "}):
        found=ok(a.get(base,params=params))["contacts"]
        assert [c["name"] for c in found]==expected_order

    strasse=ok(a.get(base,params={"q":"  STRASSE  "}))["contacts"]
    assert [c["name"] for c in strasse]==["Straße Support"]

    domain_hits=ok(a.get(base,params={"q":"NoRtHwInD"}))["contacts"]
    assert [c["name"] for c in domain_hits]==["alpha Desk","Zora Lind"]

    single_domain=ok(a.get(base,params={"q":"MERIDIAN-LAB.TEST"}))["contacts"]
    assert [c["name"] for c in single_domain]==["Bram Vance"]

    assert ok(a.get(base,params={"q":"no-such-contact"}))["contacts"]==[]

@pytest.mark.parametrize("kind,extra",[
    ("contacts",{"email":"{}@example.test"}),
    ("templates",{"subject":"Synthetic","body":"Synthetic body"}),
    ("labels",{}),
])
def test_organizer_item_limits(setup,monkeypatch,kind,extra):
    _,_,a,b,p,p2,_=setup
    # monkeypatch restores the real limit after the test, even if it fails.
    monkeypatch.setitem(LIMITS,kind,2)
    base=P+f"/projects/{p}/mail/tools/{kind}"
    other=P+f"/projects/{p2}/mail/tools/{kind}"

    def item(name):
        return {"name":name,**{k:v.format(name) for k,v in extra.items()}}

    def add(client,url,name):
        return ok(req(client,"POST",url,item(name)))[kind[:-1]]

    def listed():
        return ok(a.get(base))[kind]

    first,second=add(a,base,"first"),add(a,base,"second")
    assert listed()==[first,second]

    assert req(a,"POST",base,item("third")).status_code==409
    assert listed()==[first,second]

    edited=ok(req(a,"PUT",base+"/"+first["id"],item("edited")))[kind[:-1]]
    assert edited["id"]==first["id"] and edited["name"]=="edited"
    assert listed()==[edited,second]

    # A full project must not use up another project's quota.
    others=[add(b,other,"first"),add(b,other,"second")]
    assert listed()==[edited,second]

    assert ok(req(a,"DELETE",base+"/"+second["id"],{}))=={}
    third=add(a,base,"third")
    assert listed()==[edited,third]
    assert req(a,"POST",base,item("fourth")).status_code==409
    assert ok(b.get(other))[kind]==others


def test_bulk_labels_guard_partial_move_and_purge(setup):
    _,_,a,b,p,p2,mail=setup
    base=P+f"/projects/{p}/mail/tools"
    other=P+f"/projects/{p2}/mail/tools"
    d1,d2=[mail.save_draft(p,BOX,{"subject":name,"text":"Synthetic preview"})["id"] for name in ("One","Two")]
    l=ok(req(a,"POST",base+"/labels",{"name":"Grants"}))["label"]["id"]
    assert req(a,"POST",base+"/labels",{"name":"grants"}).status_code==422
    missing=uuid4().hex
    def bulk(action,ids,**kw):
        return ok(req(a,"POST",base+"/bulk",dict(action=action,ids=ids,**kw)))
    assert bulk("add_label",[d1,d2,d1,missing],label_id=l)=={"updated":[d1,d2],"failed":[{"id":missing,"reason":"not_found"}]}
    assert bulk("add_label",[d1],label_id=l)["updated"]==[d1]
    msgs=ok(a.get(base+"/labels/"+l+"/messages"))["messages"]
    assert [m["id"] for m in msgs]==[d2,d1]
    assert msgs[0]["preview"]=="Synthetic preview" and "text" not in msgs[0]
    assert ok(a.get(base+"/labels/"+l+"/messages?limit=1&offset=1"))["messages"][0]["id"]==d1
    assert b.get(other+"/labels/"+l+"/messages").status_code==404
    assert bulk("inbox",[d1])["failed"]==[{"id":d1,"reason":"invalid_move"}]
    assert bulk("star",[d1,d2])["updated"]==[d1,d2]
    assert mail.get_message(p,d1)["starred"]
    assert bulk("trash",[d1])["updated"]==[d1]
    mail.purge_message(p,d1)
    assert [m["id"] for m in ok(a.get(base+"/labels/"+l+"/messages"))["messages"]]==[d2]
    assert bulk("remove_label",[d2],label_id=l)["updated"]==[d2]
    assert not ok(a.get(base+"/labels/"+l+"/messages"))["messages"]
    assert ok(req(a,"PUT",base+"/labels/"+l,{"name":"Applications"}))["label"]["name"]=="Applications"
    assert ok(req(a,"DELETE",base+"/labels/"+l,{}))=={}
    assert req(a,"POST",base+"/bulk",{"action":"add_label","ids":[d2],"label_id":l}).status_code==404


def test_offline_upgrade_idempotent_and_no_silent_repair(tmp_path):
    initialize(tmp_path)
    from growthsent_workspace.mail_store import MailStore
    from growthsent_workspace.storage import StorageUnavailable
    mail=MailStore(tmp_path)
    with mail._db(True) as db:
        db.execute("DROP TABLE mail_tools_labels")
        db.execute("DROP TABLE mail_tools_settings")
    with pytest.raises(StorageUnavailable):
        ProductivityStore(mail).items("p","contacts")
    migrate_sqlite(tmp_path); migrate_sqlite(tmp_path)
    assert ProductivityStore(mail).items("p","contacts")==[]


def test_native_settings_and_memberships_sequential_mongo_double():
    # No live URI; deliberately does not assert replica-set transaction behavior.
    mock=pytest.importorskip("mongomock")
    class Storage:
        db=mock.MongoClient().test_db
        def transaction(self,cb): return cb(None)
    class Mail:
        def resolve(self,addr): return {"project_id":"one"} if addr==BOX else None
        def get_message(self,pid,mid):
            d=Storage.db.mail_items.find_one({"_id":mid,"project_id":pid})
            if not d:raise KeyError
            return {"id":mid,"text":"preview","folder":"inbox","attachments":[]}
    tools=ProductivityStore(Mail(),Storage())
    rows = [{"name": "Ada", "email": "ada@fixture.test"}]
    assert tools.import_contacts("one", rows)["rows"][0]["status"] == "ready"
    assert not tools.items("one", "contacts")
    assert tools.import_contacts("one", rows, confirm=True)["rows"][0]["status"] == "added"
    assert tools.import_contacts("one", rows, confirm=True)["rows"][0]["status"] == "duplicate"
    assert not tools.items("two", "contacts")
    mid=uuid4().hex
    Storage.db.mail_items.insert_one({"_id":mid,"id":mid,"project_id":"one","folder":"inbox","preview":"preview","text":"full","attachments":[]})
    label=tools.save("one","labels",{"name":"Investors"})["id"]
    label2=tools.save("two","labels",{"name":"Customers"})["id"]
    assert tools.bulk("two",[mid],"add_label",label2)["failed"][0]["reason"]=="not_found"
    assert tools.bulk("one",[mid],"add_label",label)["updated"]==[mid]
    assert tools.label_messages("one",label,50,0)==[{"id":mid,"project_id":"one","preview":"preview","folder":"inbox"}]
    with pytest.raises(KeyError): tools.label_messages("two",label,50,0)
    tools.delete("one","labels",label)
    assert Storage.db.mail_tools_labels.count_documents({"project_id":"one"})==0
    assert tools.save("one","signatures",{"address":BOX,"text":"Kunal"})["text"]=="Kunal"
    assert tools.items("two","signatures")==[]


def test_sqlite_productivity_restore(tmp_path):
    from growthsent_workspace.catalog import Catalog
    from growthsent_workspace.mail_store import MailStore
    from growthsent_workspace.recovery import backup,restore
    root=tmp_path/"source"
    initialize(root)
    catalog=Catalog(root)
    uid=catalog.add_user("backup@example.test",PASSWORD)["id"]
    p=catalog.create_project(uid,"Synthetic project","http://127.0.0.1:3000")["id"]
    mailbox=MailStore(root)
    domain=mailbox.create_domain(p,"startup.test")
    mailbox.verify_domain(p,"startup.test",domain["txt_value"]);mailbox.create_mailbox(p,BOX)
    d=mailbox.save_draft(p,BOX,{"subject":"Keep me"})["id"]
    tools=ProductivityStore(mailbox)
    l=tools.save(p,"labels",{"name":"Keep"})["id"]
    tools.bulk(p,[d],"add_label",l)
    tools.save(p,"contacts",{"name":"Grant team","email":"team@example.test"})
    snapshot=tmp_path/"backup"; target=tmp_path/"restored"
    backup(root,snapshot); restore(snapshot,target)
    persisted=ProductivityStore(MailStore(target))
    assert persisted.items(p,"contacts")[0]["name"]=="Grant team"
    assert [x["id"] for x in persisted.label_messages(p,l,1,0)]==[d]


def test_mongo_productivity_real_router_with_test_double(monkeypatch):
    # Runs once native mail and productivity are assembled in the same build.
    pytest.importorskip("growthsent_workspace.mongo_mail")
    from growthsent_workspace.mongo_storage import MongoStorage
    mock=pytest.importorskip("mongomock")
    monkeypatch.setattr("growthsent_workspace.mongo_storage.MongoClient",mock.MongoClient)
    storage=MongoStorage("mongodb://localhost:27017","gs_test_"+uuid4().hex,require_initialized=False)
    storage.transaction=lambda cb:cb(None)
    try:
        storage.initialize()
        app=create_app(mongo_storage=storage)
        if not getattr(app.state,"mail_tools",None):
            mount=app.router.routes.pop()
            configure_productivity(app,storage)
            app.router.routes.append(mount)
        app.state.catalog.add_user("owner@example.test",PASSWORD)
        with TestClient(app,base_url=BASE) as c:
            ok(req(c,"POST",P+"/login",{"email":"owner@example.test","password":PASSWORD}))
            pid=ok(req(c,"POST",P+"/projects",{"name":"Mongo Test"}))["project"]["id"]
            b=P+f"/projects/{pid}/mail/tools"
            mail=app.state.mail_store
            token=mail.create_domain(pid,"startup.test")["txt_value"]
            mail.verify_domain(pid,"startup.test",token);mail.create_mailbox(pid,BOX)
            ok(req(c,"PUT",b+"/signatures",{"address":BOX,"text":"Regards"}))
            lid=ok(req(c,"POST",b+"/labels",{"name":"Grants"}))["label"]["id"]
            mid=mail.save_draft(pid,BOX,{"subject":"Question","text":"Hello"})["id"]
            assert ok(req(c,"POST",b+"/bulk",{"ids":[mid],"action":"add_label","label_id":lid}))["updated"]==[mid]
            assert ok(c.get(b+f"/labels/{lid}/messages"))["messages"][0]["preview"]=="Hello"
            assert ok(req(c,"POST",b+"/bulk",{"ids":[mid],"action":"trash"}))["updated"]==[mid]
            mail.purge_message(pid,mid)
            assert storage.db.mail_tools_labels.count_documents({"mid":mid})==0
    finally:
        storage.close()
