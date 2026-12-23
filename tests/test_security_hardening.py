"""Local synthetic acceptance checks for approval, expiry, retry and handoff."""
from concurrent.futures import ThreadPoolExecutor
import secrets
from fastapi.testclient import TestClient
from growthsent_workspace.embed import StandaloneSupport
from growthsent_workspace.main import create_app
from relaydesk import operations as op
from relaydesk.security import token_hash
from relaydesk.store import Store

W="http://127.0.0.1:8011"; F="http://127.0.0.1:3000"; Q="http://127.0.0.1:8013"
P="/api/workspace"; PASS="Local synthetic passphrase"
PAYLOAD={"space":"bugs","subject":"Demo","name":"Tester","body":"Example request"}

def setup(tmp_path):
    from growthsent_workspace.storage import initialize
    initialize(tmp_path)
    app=create_app(data_dir=tmp_path,base_origin=W)
    cat=app.state.catalog
    a=cat.add_user("a@example.test",PASS)
    b=cat.add_user("b@example.test",PASS)
    pid=cat.create_project(a["id"],"Alpha",F)["id"]
    other=cat.create_project(b["id"],"Beta",F)["id"]
    return app,cat,pid,other

def sign(c,address):
    assert c.post(P+"/login",json={"email":address,"password":PASS}).status_code==200

def test_owner_grants_exact_one_time_expiry_binding(tmp_path,monkeypatch):
    app,cat,pid,other=setup(tmp_path)
    fp="b"*64
    plan={"mode":"overlay","fingerprint":fp}
    endpoint=P+f"/projects/{pid}/install-approvals"
    target=P+"/install-check/"
    check={**plan,"app_origin":F}
    with TestClient(app,base_url=W) as c:
        assert c.post(endpoint,json=plan).status_code==401
        sign(c,"b@example.test")
        assert c.post(endpoint,json=plan).status_code==404
        sign(c,"a@example.test")
        def issue():
            r=c.post(endpoint,json=plan); assert r.status_code==201, r.text
            return {"Authorization":"Bearer "+r.json()["grant"]}
        grant=issue()
        assert c.post(target+other, json=check, headers=grant).status_code==403
        assert c.post(target+pid, json={**check,"app_origin":Q},headers=grant).status_code==403
        assert c.post(target+pid, json={**check,"fingerprint":"a"*64},headers=grant).status_code==403
        assert c.post(target+pid, json={**check,"mode":"overlay_and_page"},headers=grant).status_code==403
        assert c.post(target+pid, json=check,headers=grant).status_code==200
        assert c.post(target+pid, json=check,headers=grant).status_code==403
        stale=issue()
        for origin in (Q,F):
            assert c.patch(P+f"/projects/{pid}",json={"name":"Alpha","origin":origin}).status_code==200
        assert c.post(target+pid, json=check,headers=stale).status_code==403
        expired=issue()
        with cat._db() as db: db.execute("UPDATE install_grants SET expires_at=0")
        assert c.post(target+pid,json=check,headers=expired).status_code==403

def test_visitor_recovery_retry_revocation_and_expiry(tmp_path,monkeypatch):
    app,cat,pid,other=setup(tmp_path)
    base=f"/p/{pid}/api/requests"
    key=secrets.token_hex(16); proof=secrets.token_urlsafe(32)
    headers={"Idempotency-Key":key,"X-GrowthSent-Recovery":proof}
    with TestClient(app,base_url=W) as c:
        r=c.post(base,json=PAYLOAD,headers=headers); assert r.status_code==201,r.text
        first=r.json();tid=first["thread"]["id"]; bearer={"Authorization":"Bearer "+first["access_token"]}
        again=c.post(base,json=PAYLOAD,headers=headers)
        assert again.json()==first
        assert c.post(base,json=PAYLOAD,headers={"Idempotency-Key":key}).status_code==422
        assert c.post(base,json=PAYLOAD,headers={**headers,"X-GrowthSent-Recovery":secrets.token_urlsafe(32)}).status_code==409
        assert c.post(base,json={**PAYLOAD,"subject":"Changed"},headers=headers).status_code==409
        assert c.get(f"/p/{other}/api/requests/{tid}",headers=bearer).status_code==404
        request_key=secrets.token_hex(16);op_headers={**bearer,"Idempotency-Key":request_key}
        for _ in range(2):
            assert c.post(f"{base}/{tid}/replies",json={"body":"Visitor reply"},headers=op_headers).status_code==201
        assert c.post(f"{base}/{tid}/replies",json={"body":"Changed"},headers=op_headers).status_code==409
        sign(c,"a@example.test");owner=P+f"/projects/{pid}/threads/{tid}"
        # The same operation string in the distinct author scope is independent.
        for _ in range(2):
            assert c.post(owner+"/replies",json={"body":"Owner reply"},headers={"Idempotency-Key":request_key}).status_code==201
        assert len(c.get(owner).json()["messages"])==3
        assert c.post(owner+"/revoke-access",json={}).status_code==200
        assert c.get(base+"/"+tid,headers=bearer).status_code==404
        assert c.post(base,json=PAYLOAD,headers=headers).status_code==404
        assert c.get(owner).status_code==200
        new=c.post(base,json=PAYLOAD).json()
        tid2=new["thread"]["id"];b2={"Authorization":"Bearer "+new["access_token"]}
        instant=op.now()
        monkeypatch.setattr(op,"now",lambda:instant+op.GUEST_TTL)
        assert c.get(base+"/"+tid2,headers=b2).status_code==404
        assert c.post(base+"/"+tid2+"/replies",json={"body":"Late"},headers=b2).status_code==404

def test_concurrent_requests_write_only_once(tmp_path):
    store=Store(tmp_path/"local.sqlite")
    digest=token_hash(secrets.token_urlsafe(32)); key=secrets.token_hex(16)
    def create(_): return store.create_thread("bugs","subject","V","one",None,digest,operation_key=key)["id"]
    with ThreadPoolExecutor(max_workers=6) as pool:
        ids=list(pool.map(create,range(12)))
        assert len(set(ids))==1
        tid=ids[0]
        def reply(_): return len(store.add_message(tid,"visitor","two",digest,operation_key=key)["messages"])
        assert set(pool.map(reply,range(12)))=={2}

def test_handoff_expires_and_rebinding_never_restores_it(tmp_path,monkeypatch):
    app,cat,pid,other=setup(tmp_path)
    cat.register_support_page(pid,Q)
    base=f"/p/{pid}/api/requests"
    with TestClient(app,base_url=W) as w, TestClient(StandaloneSupport(cat,pid),base_url=Q) as q:
        created=w.post(base,json=PAYLOAD).json();tid=created["thread"]["id"]
        path="/api/requests/"+tid
        headers={"Authorization":"Bearer "+created["access_token"]}
        mint=lambda:w.post(base+"/"+tid+"/handoff",json={"origin":Q},headers=headers).json()["code"]
        code=mint(); now=op.now()
        with monkeypatch.context() as m:
            m.setattr(op,"now",lambda:now+op.HANDOFF_TTL)
            assert q.post(path+"/redeem",json={"code":code}).status_code==404
        code=mint(); code2=mint()
        page_token=q.post(path+"/redeem",json={"code":code}).json()["access_token"]
        bh={"Authorization":"Bearer "+page_token}
        assert q.get(path,headers=bh).status_code==200
        cat.register_support_page(pid,"http://127.0.0.1:8014")
        cat.register_support_page(pid,Q)
        assert q.get(path,headers=bh).status_code==404
        with TestClient(StandaloneSupport(cat,pid),base_url=Q) as fresh:
            assert fresh.get(path,headers=bh).status_code==404
            assert fresh.post(path+"/redeem",json={"code":code2}).status_code==404

def test_mcp_preflight_checks_project_and_app_origin_before_writing(tmp_path):
    from growthsent_mcp.__main__ import configure, authorised_apply
    from growthsent_mcp.installer import plan_install
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread
    from types import SimpleNamespace
    import json
    import pytest
    pid="a"*32
    wrong={"project":"b"*32,"app_origin":F,"support_origin":Q}
    class Local(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            self.send_response(200);self.end_headers();self.wfile.write(json.dumps(wrong).encode())
        def do_POST(self):
            self.send_response(403);self.end_headers()
    server=HTTPServer(("127.0.0.1",0),Local)
    worker=Thread(target=server.serve_forever,daemon=True);worker.start()
    try:
        origin="http://127.0.0.1:"+str(server.server_port)
        repo=tmp_path/"repo";repo.mkdir()
        index=repo/"index.html";before=b"<html><body>Local</body></html>";index.write_bytes(before)
        service=origin+"/p/"+pid
        cfg=configure(SimpleNamespace(repo=repo,data_home=tmp_path/"private",app_origin=F,service_origin=service))
        for mode,page in (("overlay",None),("overlay_and_page",Q)):
            plan=plan_install(repo,service,mode,page)
            for p,app in (("b"*32,F),(pid,"http://127.0.0.1:3298")):
                wrong.update({"project":p,"app_origin":app})
                with pytest.raises(ValueError,match="does not match"):
                    authorised_apply(cfg,plan["fingerprint"],mode)
                assert index.read_bytes()==before and not cfg.profile.exists()
    finally:
        server.shutdown();worker.join(2);server.server_close()
