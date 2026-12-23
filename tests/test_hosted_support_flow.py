"""Project-scoped hosted visitor surface: owner chooses dual mode; no custom DNS."""
from fastapi.testclient import TestClient
from growthsent_workspace.storage import initialize
from growthsent_workspace.main import create_app

W = "http://127.0.0.1:8011"
APP = "http://127.0.0.1:8022"
P = "/api/workspace"

def install(client, pid, priority, page):
    path = f"{P}/projects/{pid}/install-approvals"
    plan = {"mode":priority, "fingerprint":"f"*64}
    issued = client.post(path,json=plan,headers={"Origin":W})
    assert issued.status_code==201,issued.text
    check = client.post(P+"/install-check/"+pid,json={**plan,"app_origin":APP,"support_origin":page},
        headers={"Authorization":"Bearer "+issued.json()["grant"]})
    assert check.status_code==200,check.text

def test_opt_in_and_revoke_hosted_conversation(tmp_path):
    initialize(tmp_path)
    app=create_app(data_dir=tmp_path,base_origin=W,hosted_support_page=True)
    c=app.state.catalog
    user=c.add_user("test@example.test","synthetic-test-password")
    pid=c.create_project(user["id"],"Demo",APP)["id"]; path="/p/"+pid; page=W+path+"/full/"
    req={"name":"Visitor","space":"billing","subject":"A question","body":"Synthetic request"}
    with TestClient(app,base_url=W) as client:
        assert client.post(P+"/login",json={"email":user["email"],"password":"synthetic-test-password"},headers={"Origin":W}).is_success
        assert client.get(path+"/install-options").json()["support_page_url"]==page
        assert client.get(path+"/full/").status_code==404
        install(client,pid,"overlay_and_page",page)
        full=client.get(path+"/full/")
        assert full.is_success and "frame-ancestors 'none'" in full.headers["Content-Security-Policy"]
        assert 'data-expand-origin=""' in full.text
        assert f'data-expand-origin="{page}"' in client.get(path+"/widget?mode=overlay_and_page").text
        assert 'data-expand-origin=""' in client.get(path+"/widget?mode=overlay").text
        assert client.get(path+"/launcher.css").headers["content-type"].startswith("text/css")
        r=client.post(path+"/api/requests",json=req)
        assert r.status_code==201
        tid=r.json()["thread"]["id"]; h={"Authorization":"Bearer "+r.json()["access_token"]}
        api="/api/requests/"+tid
        handoff=client.post(path+api+"/handoff",headers=h,json={"origin":page})
        assert handoff.status_code==200,handoff.text
        code={"code":handoff.json()["code"]}
        x=client.post(path+"/full"+api+"/redeem",json=code)
        assert x.status_code==200,x.text
        fh={"Authorization":"Bearer "+x.json()["access_token"]}
        assert client.get(path+"/full"+api,headers=h).status_code==404
        assert client.get(path+api,headers=fh).status_code==404
        assert client.get(path+"/full"+api,headers=fh).is_success
        assert client.post(path+"/full"+api+"/redeem",json=code).status_code==404
        status=client.post(path+"/full"+api+"/replies",headers=fh,json={"body":"New details"})
        assert status.status_code==201 and status.json()["messages"][-1]["body"]=="New details"
        owner_thread=f"{P}/projects/{pid}/threads/{tid}"
        assert client.post(owner_thread+"/private-notes",headers={"Origin":W},json={"body":"Internal triage"}).status_code==201
        assert "Internal triage" not in client.get(path+"/full"+api,headers=fh).text
        assert client.post(owner_thread+"/replies",headers={"Origin":W},json={"body":"A public reply"}).status_code==201
        assert "A public reply" in client.get(path+"/full"+api,headers=fh).text
        assert client.patch(owner_thread,headers={"Origin":W},json={"status":"closed"}).is_success
        assert client.get(path+"/full"+api,headers=fh).json()["status"]=="closed"
        assert client.post(path+"/full"+api+"/replies",headers=fh,json={"body":"Follow-up"}).status_code==409
        assert client.patch(owner_thread,headers={"Origin":W},json={"status":"open"}).is_success
        assert client.post(path+"/full"+api+"/replies",headers=fh,json={"body":"Follow-up"}).status_code==201
        install(client,pid,"overlay",None)
        assert client.get(path+"/full"+api,headers=fh).status_code==404
        install(client,pid,"overlay_and_page",page)
        assert client.get(path+"/full"+api,headers=fh).status_code==404
        assert client.get(path+api,headers=h).is_success
