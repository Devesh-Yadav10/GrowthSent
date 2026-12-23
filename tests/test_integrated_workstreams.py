"""Cross-workstream smoke: a restored copy must not resurrect access or queue a note."""
from fastapi.testclient import TestClient
from growthsent_workspace.storage import initialize
from growthsent_workspace.main import create_app
from growthsent_workspace.recovery import backup, restore

BASE = "http://127.0.0.1:8011"
P = "/api/workspace"
PASS = "Only a synthetic test password"

def test_note_dedup_and_restore_credentials(tmp_path):
    src, snap, restored = (tmp_path/k for k in ("source","backup","restored"))
    initialize(src)
    app = create_app(data_dir=src)
    cat = app.state.catalog
    u = cat.add_user("demo@example.test",PASS)
    pid = cat.create_project(u["id"],"Test project","http://127.0.0.1:3000")["id"]
    site = f"/p/{pid}/api/requests"
    ticket,_ = cat.thread_store(pid).create_mail_ticket("synthetic-message",space="billing",subject="Imported",sender="sample@example.invalid",body="Synthetic content")
    fp = "a"*64
    with TestClient(app,base_url=BASE) as c:
        assert c.post(P+"/login",json={"email":"demo@example.test","password":PASS}).is_success
        project=f"{P}/projects/{pid}"
        note=project+"/threads/"+ticket["id"]+"/notes"
        key={"Idempotency-Key":"test-note-stable-0001"}
        for _ in range(2):
            r=c.post(note,json={"body":"Keep private"},headers=key)
            assert r.status_code==201,r.text
            assert len(r.json()["messages"])==2
        assert c.post(note,json={"body":"Changed"},headers=key).status_code==409
        assert c.post(note.replace("/notes","/replies"),json={"body":"Keep private"},headers=key).status_code==409
        assert c.get(project+"/mail/outbox").json()["deliveries"]==[]
        tok=c.post(project+"/install-approvals",json={"mode":"overlay","fingerprint":fp}).json()["grant"]
        response=c.post(site,json={"space":"bugs","subject":"Test","name":"Visitor","body":"Visitor message"})
        assert response.status_code==201,response.text
        guest=response.json()
    backup(src,snap); restore(snap,restored)
    app2=create_app(data_dir=restored)
    with TestClient(app2,base_url=BASE) as c:
        assert c.post(P+"/login",json={"email":"demo@example.test","password":PASS}).is_success
        assert c.get(project+"/threads/"+ticket["id"]).json()["messages"][-1]["body"]=="Keep private"
        assert c.post(note,json={"body":"Keep private"},headers=key).status_code==201
        assert len(c.get(project+"/threads/"+ticket["id"]).json()["messages"])==2
        assert c.get(project+"/mail/outbox").json()["deliveries"]==[]
        assert c.get(site+"/"+guest["thread"]["id"],headers={"Authorization":"Bearer "+guest["access_token"]}).status_code==404
        assert c.post(P+"/install-check/"+pid,json={"mode":"overlay","fingerprint":fp,"app_origin":"http://127.0.0.1:3000"},headers={"Authorization":"Bearer "+tok}).status_code==403
