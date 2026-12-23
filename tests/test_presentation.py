import asyncio
import os
from contextlib import contextmanager
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

from growthsent_workspace.main import create_app
from growthsent_workspace.embed import StandaloneSupport

F = "http://127.0.0.1:3000"
W = "http://127.0.0.1:8011"
Q = "http://127.0.0.1:8013"
P = "/api/workspace"
EMAIL = "founder@staging.invalid"
PASSWORD = "Synthetic-only staging passphrase"


def seed(tmp_path, base=W):
    from growthsent_workspace.storage import initialize
    initialize(tmp_path)
    app = create_app(data_dir=tmp_path, base_origin=base)
    c = app.state.catalog
    founder = c.add_user(EMAIL, PASSWORD)
    project = c.create_project(founder["id"], "OmniProcure staging", F)["id"]
    return app, c, project


def test_full_page_and_overlay_share_the_same_private_thread(tmp_path):
    app, cat, pid = seed(tmp_path)
    path = f"/p/{pid}"
    with TestClient(app, base_url=W) as w:
        before = w.get(path + "/widget?mode=overlay_and_page")
        assert 'data-expand-origin=""' in before.text
        cat.register_support_page(pid, Q)
        assert w.get(path+"/install-options").json() == {"project":pid, "app_origin":F, "support_origin":Q}
        assert 'data-expand-origin=""' in w.get(path+"/widget?origin=https://qa.evil.invalid").text
        embedded = w.get(path+"/widget?mode=overlay_and_page&origin=https://qa.evil.invalid")
        assert f'data-expand-origin="{Q}"' in embedded.text
        assert "qa.evil.invalid" not in embedded.text
        assert f"frame-ancestors {F}" in embedded.headers["Content-Security-Policy"]
        r=w.post(path+"/api/requests",json={"name":"Visitor","space":"bugs","subject":"BOM sample","body":"What does Not Checked mean?"})
        assert r.status_code==201,r.text
        tid=r.json()["thread"]["id"]
        headers={"Authorization":"Bearer "+r.json()["access_token"]}
        assert w.post(P+"/login", json={"email":EMAIL,"password":PASSWORD}, headers={"Origin":W}).is_success
        inbox=f"{P}/projects/{pid}/threads"
        assert w.get(inbox).json()["threads"][0]["id"]==tid
        assert w.post(inbox+"/"+tid+"/replies", json={"body":"No supplier lookup ran."}, headers={"Origin":W}).status_code==201
        with TestClient(StandaloneSupport(cat,pid),base_url=Q) as q:
            full=q.get("/")
            assert full.status_code==200 and 'data-expand-origin=""' in full.text
            assert "frame-ancestors 'none'" in full.headers["Content-Security-Policy"]
            assert q.get("/api/workspace/projects").status_code==404
            assert q.get("/",headers={"Host":"unregistered.example"}).status_code==404
            thread="/api/requests/"+tid
            assert q.get(thread).status_code==404
            assert q.get(thread,headers=headers).status_code==404
            handoff=w.post(path+thread+"/handoff",headers=headers,json={"origin":Q}).json()["code"]
            exchanged=q.post(thread+"/redeem",json={"code":handoff})
            assert exchanged.is_success,exchanged.text
            assert q.post(thread+"/redeem",json={"code":handoff}).status_code==404
            page_headers={"Authorization":"Bearer "+exchanged.json()["access_token"]}
            assert w.get(path+thread,headers=page_headers).status_code==404
            assert q.get(thread,headers=page_headers).json()["messages"][-1]["body"]=="No supplier lookup ran."
            assert q.post(thread+"/replies",json={"body":"Thanks"},headers=page_headers).status_code==201
            assert w.get(path+thread,headers=headers).json()["messages"][-1]["body"]=="Thanks"
            cat.register_support_page(pid, "https://qa.example.test")
            assert q.get("/").status_code==404
    host_page = StandaloneSupport(cat,pid)
    with TestClient(host_page,base_url="https://qa.example.test") as q:
        assert q.get("/").is_success
    with pytest.raises(ValueError):
        cat.register_support_page(pid, "https://unverified.example.test/not-qa")


@contextmanager
def workspace_server(db, port):
    process=subprocess.Popen([sys.executable,"-m","growthsent_workspace.main","--data",str(db),
        "serve","--port",str(port)], stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(70):
            if process.poll() is not None: raise RuntimeError("Workspace exited before startup")
            try:
                if httpx.get(f"http://127.0.0.1:{port}/healthz", timeout=0.2, trust_env=False).is_success:
                    break
            except httpx.RequestError: pass
            time.sleep(.05)
        else: raise RuntimeError("Workspace did not start")
        yield
    finally:
        process.terminate()
        process.wait(timeout=8)


def test_real_mcp_blocks_implicit_mode_and_stale_domain_then_upgrades_without_duplicates(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    base=f"http://127.0.0.1:{port}"
    db=tmp_path/"db"
    _, cat, pid=seed(db,base)
    repo=tmp_path/"omniprocure"; (repo/"app").mkdir(parents=True)
    (repo/"package.json").write_text('{"dependencies":{"next":"16.5.1"}}')
    target=repo/"app/layout.tsx"
    original='export default function R({children}) { return <html><body>{children}</body></html> }'
    target.write_text(original)
    secret_file=tmp_path/"grant"
    secret_file.touch(mode=0o600)
    owner=cat.login(EMAIL,PASSWORD)["user"]["id"]
    def permit(mode,plan):
        secret_file.write_text(cat.issue_install_grant(owner,pid,mode,plan["fingerprint"]))
    params=StdioServerParameters(command=sys.executable,env={"PYTHONPATH":os.environ.get("PYTHONPATH",""),"GROWTHSENT_INSTALL_GRANT_FILE":str(secret_file)},cwd=Path(__file__).resolve().parents[1],args=[
        "-m","growthsent_mcp","--repo",str(repo),"--app-origin",F,"--service-origin",base+"/p/"+pid,
        "--data-home",str(tmp_path/"mcplocal"),"mcp","--allow-apply"])
    async def flow():
        async with stdio_client(params) as pipes, ClientSession(*pipes) as s:
            await s.initialize()
            async def call(tool,args=None):
                return await s.call_tool(tool,args or {})
            choice=await call("plan_widget_install")
            assert choice.structuredContent["status"]=="choice_required"
            assert {x["mode"] for x in choice.structuredContent["options"]}=={"overlay","overlay_and_page"}
            assert target.read_text()==original
            overlay=(await call("plan_widget_install",{"mode":"overlay"})).structuredContent
            submit=lambda m,p,c: {"mode":m,"expected_fingerprint":p["fingerprint"],"confirmed":c}
            assert (await call("apply_widget_install",submit("overlay",overlay,False))).isError
            assert (await call("plan_widget_install",{"mode":"overlay_and_page"})).isError
            assert target.read_text()==original
            assert (await call("apply_widget_install",submit("overlay",overlay,True))).isError
            assert target.read_text()==original
            permit("overlay",overlay)
            assert not (await call("apply_widget_install",submit("overlay",overlay,True))).isError
            cat.register_support_page(pid,Q)
            expanded=(await call("plan_widget_install",{"mode":"overlay_and_page"})).structuredContent
            assert expanded["support_origin"]==Q
            cat.register_support_page(pid,"https://qa.example.test")
            assert (await call("apply_widget_install",submit("overlay_and_page",expanded,True))).isError
            replan=(await call("plan_widget_install",{"mode":"overlay_and_page"})).structuredContent
            permit("overlay_and_page",replan)
            assert not (await call("apply_widget_install",submit("overlay_and_page",replan,True))).isError
            assert target.read_text().count("data-growthsent")==1 and "overlay_and_page" in target.read_text()
            no_change=(await call("plan_widget_install",{"mode":"overlay_and_page"})).structuredContent
            assert no_change["changed"] is False
            restore=(await call("plan_widget_install",{"mode":"overlay"})).structuredContent
            permit("overlay",restore)
            assert not (await call("apply_widget_install",submit("overlay",restore,True))).isError
            assert target.read_text().count("data-growthsent")==1 and "overlay_and_page" not in target.read_text()
    with workspace_server(db,port):
        asyncio.run(flow())
