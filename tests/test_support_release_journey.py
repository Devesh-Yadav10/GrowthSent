"""Local release acceptance, not a live-account or browser test.

Run: python -m pytest -q tests/test_support_release_journey.py
Interactive, isolated fixture: python tests/test_support_release_journey.py --serve
The fixture contains no real source, customer data or product credentials.
"""
import asyncio
from contextlib import ExitStack, contextmanager
from functools import partial
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
from threading import Thread
import time
from urllib.parse import urljoin

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from growthsent_workspace.catalog import Catalog
from growthsent_workspace.storage import initialize

USERNAME = "release-owner@example.invalid"
PASSWORD = "Fixture only - support release " + secrets.token_urlsafe(8)
API = "/api/workspace"


def checked(response, code=200):
    assert response.status_code == code, f"{response.request.method} {response.request.url.path}: {response.status_code}"
    return response


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class EmbedTags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = []

    def handle_starttag(self, name, attrs):
        attrs = dict(attrs)
        if name == "script" and attrs.get("data-growthsent") is not None:
            self.scripts.append(attrs)


def port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def service(stack, db, args, health, hosted=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("GROWTHSENT_", "CLERK_", "AWS_"))}
    cmd = [sys.executable, str(Path(__file__).resolve()), "--hosted-server", str(db), args[-1]] if hosted else [sys.executable, "-m", "growthsent_workspace.main", "--data", str(db), *args]
    proc = subprocess.Popen(cmd,
                            env=env, cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    def stop():
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
    stack.callback(stop)
    with httpx.Client(trust_env=False, timeout=.5) as client:
        until = time.monotonic() + 20
        while time.monotonic() < until:
            if proc.poll() is not None:
                raise RuntimeError("Synthetic loopback service exited during startup")
            try:
                if client.get(health).is_success:
                    return
            except httpx.RequestError:
                pass
            time.sleep(.1)
    raise RuntimeError("Synthetic service never became healthy")


async def mcp_install(repo, directory, origin, base, pid, mode, owner):
    grant_file = directory / "one-use"
    grant_file.touch(mode=0o600)
    args = ["-m", "growthsent_mcp", "--repo", str(repo), "--service-origin", base + "/p/" + pid,
            "--app-origin", origin, "--data-home", str(directory / "mcp-home"), "mcp", "--allow-apply"]
    params = StdioServerParameters(command=sys.executable, args=args, cwd=ROOT, env={
        "PYTHONPATH": os.environ.get("PYTHONPATH", ""), "GROWTHSENT_INSTALL_GRANT_FILE": str(grant_file)})
    async with stdio_client(params) as streams, ClientSession(*streams) as session:
        await session.initialize()
        async def ask(name, arguments=None):
            r = await session.call_tool(name, arguments or {})
            assert not r.isError, f"MCP {name} failed"
            return r.structuredContent
        assert (await ask("scan_project"))["target"] == "index.html"
        assert (await ask("plan_widget_install"))["status"] == "choice_required"
        before = (repo / "index.html").read_bytes()
        plan = await ask("plan_widget_install", {"mode": mode})
        assert plan["changed"] and (repo / "index.html").read_bytes() == before
        approved = checked(owner.post(f"{API}/projects/{pid}/install-approvals",
                                 json={"fingerprint": plan["fingerprint"], "mode": mode}), 201).json()
        grant_file.write_text(approved["grant"])
        await ask("apply_widget_install", {"expected_fingerprint": plan["fingerprint"], "mode": mode, "confirmed": True})
        again = await ask("plan_widget_install", {"mode": mode})
        assert not again["changed"]
        assert approved["grant"] not in (repo / "index.html").read_text()
        checked(owner.post(f"{API}/install-check/{pid}", headers={"Authorization":"Bearer " + approved["grant"]},
                           json={"mode": mode, "fingerprint": plan["fingerprint"], "app_origin": origin,
                                 "support_origin": plan.get("support_origin")}), 403)
    grant_file.unlink()


@contextmanager
def fixture(directory, mode):
    with ExitStack() as stack:
        repo = directory / "demo"; repo.mkdir()
        (repo / "index.html").write_text("<!doctype html><html><head><title>Fixture store</title></head><body><h1>Fixture store</h1></body></html>")
        host = ThreadingHTTPServer(("127.0.0.1", 0), partial(QuietHandler, directory=str(repo)))
        Thread(target=host.serve_forever, daemon=True).start()
        stack.callback(host.server_close); stack.callback(host.shutdown)
        origin = f"http://127.0.0.1:{host.server_port}"
        db = directory / "db"; initialize(db)
        catalog = Catalog(db); catalog.add_user(USERNAME, PASSWORD); catalog.add_user("second@example.invalid", PASSWORD)
        wp = port(); base = f"http://127.0.0.1:{wp}"
        service(stack, db, ["serve", "--port", str(wp)], base + "/healthz", hosted=(mode == "hosted"))
        def login(username):
            c = stack.enter_context(httpx.Client(base_url=base, headers={"Origin": base}, trust_env=False))
            checked(c.post(API + "/login", json={"email": username, "password": PASSWORD}))
            return c
        owner, second = login(USERNAME), login("second@example.invalid")
        pid = checked(owner.post(API + "/projects", json={"name":"Acceptance project", "origin":origin}), 201).json()["project"]["id"]
        full = None
        if mode == "overlay_and_page":
            q = port(); full = f"http://127.0.0.1:{q}"
            catalog.register_support_page(pid, full)
            service(stack, db, ["serve-support-page", pid, "--port", str(q)], full)
        if mode == "hosted":
            full = base + f"/p/{pid}/full/"
            checked(owner.get(full), 404)
        asyncio.run(mcp_install(repo, directory, origin, base, pid, "overlay_and_page" if mode == "hosted" else mode, owner))
        guest = stack.enter_context(httpx.Client(trust_env=False))
        yield origin, base, pid, full, owner, guest, second


@pytest.mark.parametrize("mode", ["overlay", "overlay_and_page", "hosted"])
def test_release_journey(tmp_path, mode):
    with fixture(tmp_path, mode) as (origin, base, pid, page, owner, visitor, second):
        # Use the actual modified, independently served HTML as the guest starts there.
        source = checked(visitor.get(origin)).text
        tags = EmbedTags(); tags.feed(source)
        assert len(tags.scripts) == 1
        src = tags.scripts[0]["src"]
        assert src == f"{base}/p/{pid}/embed.js"
        assert "iframe" in checked(visitor.get(src)).text
        markup = checked(visitor.get(urljoin(src, "widget"), params={"mode":"overlay_and_page" if mode == "hosted" else mode,"space":"bugs","spaces":"general,bugs"}))
        assert "createForm" in markup.text
        assert f"frame-ancestors {origin}" in markup.headers["content-security-policy"]
        if page:
            assert page in markup.text
        create = urljoin(src, "api/requests")
        payload = {"space":"bugs","name":"Release visitor","subject":"Widget acceptance","body":"Can you help?","source_path":"/dashboard"}
        headers = {"Idempotency-Key":"release-submit-0017","X-GrowthSent-Recovery":secrets.token_hex(32)}
        pending = checked(visitor.post(create, json=payload, headers=headers), 201).json()
        tid = pending["thread"]["id"]
        again = checked(visitor.post(create, json=payload, headers=headers), 201).json()
        assert again["thread"]["id"] == tid
        url = create + "/" + tid
        guest_headers = {"Authorization":"Bearer " + pending["access_token"]}
        private = API + "/projects/" + pid + "/threads"
        listing = checked(owner.get(private, params={"space":"bugs","status":"open","q":"Widget acceptance"})).json()
        assert [t["id"] for t in listing["threads"]] == [tid]
        checked(second.get(private + "/" + tid), 404)
        checked(visitor.get(url), 404)
        resource = private + "/" + tid
        checked(owner.post(resource + "/replies", json={"body":"Yes, I'm here."}), 201)
        assert checked(visitor.get(url, headers=guest_headers)).json()["messages"][-1]["body"] == "Yes, I'm here."
        note = "Private founder-only note"
        checked(owner.post(resource + "/private-notes", json={"body":note}), 201)
        assert note in checked(owner.get(resource)).text
        assert note not in checked(visitor.get(url, headers=guest_headers)).text
        checked(owner.patch(resource, json={"space":"billing"}))
        assert not checked(owner.get(private, params={"space":"bugs"})).json()["threads"]
        assert checked(owner.get(private, params={"space":"billing"})).json()["threads"][0]["id"] == tid
        if page:
            # Exchange transfers only this conversation onto the separate support host.
            h = checked(visitor.post(url + "/handoff", json={"origin":page}, headers=guest_headers)).json()
            pageurl = page.rstrip("/") + "/api/requests/" + tid
            cred = checked(visitor.post(pageurl + "/redeem", json={"code":h["code"]})).json()
            checked(visitor.post(pageurl + "/redeem", json={"code":h["code"]}), 404)
            url = pageurl
            guest_headers = {"Authorization":"Bearer " + cred["access_token"]}
        checked(visitor.post(url + "/replies", headers=guest_headers, json={"body":"Issue fixed!"}), 201)
        assert checked(owner.get(resource)).json()["messages"][-1]["body"] == "Issue fixed!"
        checked(owner.patch(resource, json={"status":"closed"}))
        assert checked(visitor.get(url, headers=guest_headers)).json()["status"] == "closed"
        checked(visitor.post(url + "/replies", headers=guest_headers, json={"body":"Follow up"}), 409)
        checked(owner.patch(resource, json={"status":"open"}))
        checked(visitor.post(url + "/replies", headers=guest_headers, json={"body":"One more question"}), 201)
        checked(owner.post(resource + "/revoke-access", json={}))
        checked(visitor.get(url, headers=guest_headers), 404)


if __name__ == "__main__" and sys.argv[1:2] == ["--hosted-server"]:
    from growthsent_workspace.main import create_app
    import uvicorn
    db, n = Path(sys.argv[2]), int(sys.argv[3])
    uvicorn.run(create_app(data_dir=db, base_origin=f"http://127.0.0.1:{n}", hosted_support_page=True),
                host="127.0.0.1", port=n, access_log=False, proxy_headers=False)
elif __name__ == "__main__":
    assert sys.argv[1:] == ["--serve"], "Use --serve to open a disposable interactive fixture"
    with tempfile.TemporaryDirectory(prefix="growthsent-support-fixture-") as d, fixture(Path(d), "hosted") as f:
        print("Synthetic application:", f[0], "\nSynthetic dashboard:", f[1] + "/#projects", "\nHosted full support page:", f[3],
              "\nLocal-only founder:", USERNAME, PASSWORD, flush=True)
        try:
            while True:
                time.sleep(60)
        except KeyboardInterrupt:
            pass
