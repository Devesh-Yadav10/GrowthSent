"""Cross-feature Mongo route test. Sequential test double only, not ACID evidence."""
from email.message import EmailMessage
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient

def test_mongo_search_safety_contacts_and_usage(monkeypatch):
    mock=pytest.importorskip("mongomock")
    pytest.importorskip("pymongo")
    from growthsent_workspace.mongo_storage import MongoStorage
    from growthsent_workspace.main import create_app
    from growthsent_workspace.mail_inbound import ingest
    monkeypatch.setattr("growthsent_workspace.mongo_storage.MongoClient",mock.MongoClient)
    s=MongoStorage("mongodb://127.0.0.1:27017","gs_test_"+uuid4().hex,require_initialized=False)
    s.transaction=lambda callback:callback(None)
    s.initialize()
    app=create_app(mongo_storage=s)
    c=app.state.catalog
    password="Synthetic test account 012"
    u=c.add_user("operator@example.test",password)
    other=c.add_user("someone@example.test",password)
    pid=c.create_project(u["id"],"Project","http://127.0.0.1:3000")["id"]
    mail=app.state.mail_store
    dom=mail.create_domain(pid,"project.test")
    mail.verify_domain(pid,"project.test",dom["txt_value"])
    addr="hello@project.test"
    mail.create_mailbox(pid,addr)
    msg=EmailMessage();msg["From"]="sender@elsewhere.test";msg["Reply-To"]="friendly@elsewhere.test"
    msg["To"]=addr;msg["Subject"]="Grant confirmation";msg.set_content("Synthetic grant response")
    msg.add_attachment(b"test document",maintype="text",subtype="plain",filename="note.txt")
    msg.add_attachment(b"not executable",maintype="application",subtype="octet-stream",filename="test.exe")
    mid=ingest(mail,rcpt_to=[addr],envelope_from="sender@elsewhere.test",raw=msg.as_bytes(),delivery_id="synthetic")["messages"][0]["id"]
    base=f"/api/workspace/projects/{pid}/mail"
    with TestClient(app,base_url="http://127.0.0.1:8011") as a, TestClient(app,base_url="http://127.0.0.1:8011") as b:
        for client,email in ((a,u["email"]),(b,other["email"])):
            assert client.post("/api/workspace/login",json={"email":email,"password":password}).status_code==200
        found=a.get(base+"/search",params={"subject":"Grant","sender":"sender","has_attachments":"true"}).json()["messages"]
        assert [m["id"] for m in found]==[mid]
        info=a.get(base+"/messages/"+mid).json()["message"]
        assert info["folder"]=="spam" and info["reply_to"]=="friendly@elsewhere.test"
        assert info["raw_download_allowed"] is False
        assert a.get(base+"/messages/"+mid+"/attachments/0/preview").json()["text"]=="test document"
        assert a.get(base+"/messages/"+mid+"/attachments/1").status_code==403
        assert a.get(base+"/messages/"+mid+"/raw").status_code==403
        assert b.get(base+"/messages/"+mid).status_code==404
        assert a.get(base+"/storage").json()["used_bytes"]>0
        tools=base+"/tools"
        contact=a.post(tools+"/contacts",json={"name":"Grant team","email":"friendly@elsewhere.test"})
        assert contact.status_code==201,contact.text
        label=a.post(tools+"/labels",json={"name":"Grants"}).json()["label"]["id"]
        assert a.post(tools+"/bulk",json={"ids":[mid],"action":"add_label","label_id":label}).json()["updated"]==[mid]
        assert a.get(tools+"/labels/"+label+"/messages").json()["messages"][0]["id"]==mid
        assert b.get(tools+"/contacts").status_code==404
