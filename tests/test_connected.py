import secrets
from fastapi.testclient import TestClient

from growthsent_workspace.main import create_app

BASE="http://127.0.0.1:8011"
HOST={"Origin":BASE}
P="/api/workspace"
F="http://127.0.0.1:3000"
OTHER="http://127.0.0.1:3001"
PASSWORD="Test-only GrowthSent sample 71"


def sign_in(c,email):
    r=c.post(P+"/login",json={"email":email,"password":PASSWORD},headers=HOST)
    assert r.status_code==200,r.text
    cookie=r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    return r.json()["user"]


def project(c,name,origin=F):
    r=c.post(P+"/projects",json={"name":name,"origin":origin},headers=HOST)
    assert r.status_code==201,r.text
    return r.json()["project"]["id"]


def request(c,pid,subject="Synthetic BOM issue"):
    r=c.post(f"/p/{pid}/api/requests",json={"name":"Sample visitor","space":"bugs",
        "subject":subject,"body":"The sample file displays an empty row.","source_path":"/dashboard"})
    assert r.status_code==201,r.text
    return r.json()["thread"]["id"],r.json()["access_token"]


def test_full_workspace_signed_in_projects_reply_privately_and_restart(tmp_path):
    from growthsent_workspace.storage import initialize
    initialize(tmp_path)
    app=create_app(data_dir=tmp_path)
    app.state.catalog.add_user("one@example.test",PASSWORD)
    app.state.catalog.add_user("two@example.test",PASSWORD)
    with TestClient(app,base_url=BASE) as founder, TestClient(app,base_url=BASE) as other, TestClient(app,base_url=BASE) as visitor:
        home=founder.get("/")
        assert "GrowthSent" in home.text
        assert founder.get("/app.js").status_code==200
        assert founder.get(P+"/projects").status_code==401
        sign_in(founder,"one@example.test")
        sign_in(other,"two@example.test")
        assert founder.post(P+"/projects",json={"name":"Cross-origin"},headers={"Origin":OTHER}).status_code==403
        alpha=project(founder,"Atlas")
        beta=project(founder,"Cedar",OTHER)
        separate=project(other,"Atlas")
        widget=visitor.get(f"/p/{alpha}/widget")
        assert widget.status_code==200
        assert f"frame-ancestors {F}" in widget.headers["Content-Security-Policy"]
        assert widget.headers.get("X-Frame-Options") is None
        assert "frame-ancestors "+OTHER in visitor.get(f"/p/{beta}/widget").headers["Content-Security-Policy"]
        script=visitor.get(f"/p/{alpha}/embed.js")
        assert script.status_code==200 and "javascript" in script.headers["content-type"]
        thread,token=request(visitor,alpha)
        t=f"{P}/projects/{alpha}/threads/{thread}"
        assert founder.get(f"{P}/projects/{alpha}/threads").json()["threads"][0]["id"]==thread
        assert founder.get(f"{P}/projects/{beta}/threads").json()["threads"]==[]
        assert founder.get(f"{P}/projects/{beta}/threads/{thread}").status_code==404
        assert other.get(t).status_code==404
        assert other.get(f"{P}/projects/{separate}/threads").json()["threads"]==[]
        assert visitor.get(f"/p/{alpha}/api/requests/{thread}").status_code==404
        bearer={"Authorization":"Bearer "+token}
        assert visitor.get(f"/p/{beta}/api/requests/{thread}",headers=bearer).status_code==404
        r=founder.post(t+"/replies",json={"body":"Thanks. We can reproduce this on sample data."},headers=HOST)
        assert r.status_code==201,r.text
        detail=visitor.get(f"/p/{alpha}/api/requests/{thread}",headers=bearer).json()
        assert [(m["author"],m["body"]) for m in detail["messages"]][-1]==("owner","Thanks. We can reproduce this on sample data.")
        assert founder.patch(t,json={"status":"closed"},headers=HOST).json()["status"]=="closed"
        assert visitor.post(f"/p/{alpha}/api/requests/{thread}/replies",json={"body":"Extra question"},headers=bearer).status_code==409
        assert not visitor.get(f"/p/{alpha}/api/owner/threads").is_success
        assert founder.post(P+"/logout",json={},headers=HOST).is_success
        assert founder.get(P+"/me").status_code==401
    with TestClient(create_app(data_dir=tmp_path),base_url=BASE) as api:
        sign_in(api,"one@example.test")
        saved=api.get(P+f"/projects/{alpha}/threads/{thread}").json()
        assert saved["status"]=="closed" and saved["messages"][-1]["author"]=="owner"


def test_project_install_uses_existing_inbox_not_a_new_mailbox(tmp_path):
    from growthsent_mcp.__main__ import configure, authorised_apply
    from growthsent_mcp.installer import plan_install
    from types import SimpleNamespace
    repo=tmp_path/"site"
    repo.mkdir()
    index=repo/"index.html"
    index.write_text("<html><body><h1>Demo</h1></body></html>")
    url=BASE+"/p/"+secrets.token_hex(16)
    data=tmp_path/"unused-data"
    cfg=configure(SimpleNamespace(repo=repo,service_origin=url,app_origin=F,data_home=data))
    plan=plan_install(repo,url)
    assert "+<script" in plan["diff"] and url+"/embed.js" in plan["diff"]
    import pytest
    before=index.read_bytes()
    with pytest.raises(ValueError):
        authorised_apply(cfg,plan["fingerprint"],"overlay")
    assert not data.exists() and index.read_bytes()==before
