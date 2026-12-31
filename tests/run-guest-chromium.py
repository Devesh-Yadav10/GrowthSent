"""Optional real Chromium acceptance. Local synthetic workspace only, never hosted data.
Run with Playwright installed, CHROMIUM_PATH set to a Chromium executable (optional).
"""
from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
import html, json, os, socket, sys, threading, time
import httpx, uvicorn
from playwright.sync_api import sync_playwright, expect
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from growthsent_workspace.main import create_app
from growthsent_workspace.storage import initialize

def main():
    with TemporaryDirectory(prefix="growthsent-browser-") as work, ExitStack() as stack:
        holder={}
        class Website(BaseHTTPRequestHandler):
            def do_GET(self):
                body=holder["html"].encode()
                self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8')
                self.send_header('Content-Security-Policy',"default-src 'none'; script-src "+W+"; style-src "+W+"; frame-src "+W+"; base-uri 'none'")
                self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            def log_message(self,*args): pass
        site=ThreadingHTTPServer(("127.0.0.1",0),Website)
        t=threading.Thread(target=site.serve_forever,daemon=True);t.start()
        stack.callback(site.server_close);stack.callback(site.shutdown)
        external="http://127.0.0.1:"+str(site.server_port)
        sock=socket.socket();sock.bind(("127.0.0.1",0));sock.listen(10);stack.callback(sock.close)
        W="http://127.0.0.1:"+str(sock.getsockname()[1])
        initialize(work)
        app=create_app(data_dir=work,base_origin=W,hosted_support_page=True)
        cat=app.state.catalog;u=cat.add_user("guest-browser@example.test","Browser-synthetic-only")
        p=cat.create_project(u["id"],"Browser demo",external)["id"]
        path="/p/"+p; url=W+path
        server=uvicorn.Server(uvicorn.Config(app,log_level="error",access_log=False))
        thread=threading.Thread(target=lambda:server.run(sockets=[sock]),daemon=True);thread.start()
        def stop(): server.should_exit=True;thread.join(8)
        stack.callback(stop)
        deadline=time.monotonic()+10
        while not server.started and time.monotonic()<deadline: time.sleep(.05)
        assert server.started, "local workspace failed to start"
        owner=stack.enter_context(httpx.Client(base_url=W,headers={"Origin":W},trust_env=False))
        owner.post("/api/workspace/login",json={"email":u["email"],"password":"Browser-synthetic-only"}).raise_for_status()
        spaces="/api/workspace/projects/"+p+"/threads"
        conf=html.escape(json.dumps({"spaces":["general","billing"],"mode":"overlay_and_page","rules":[{"prefix":"/billing","space":"billing"}]}),quote=True)
        holder["html"]=f'<!doctype html><html lang="en"><head><meta name="viewport" content="width=device-width,initial-scale=1"></head><body><h1>Demo home</h1><script defer src="{url}/embed.js" data-config="{conf}"></script></body></html>'
        plan={"mode":"overlay_and_page","fingerprint":"e"*64}
        grant=owner.post("/api/workspace/projects/"+p+"/install-approvals",json=plan);grant.raise_for_status()
        owner.post("/api/workspace/install-check/"+p,json={**plan,"app_origin":external,"support_origin":url+"/full/"},headers={"Authorization":"Bearer "+grant.json()["grant"]}).raise_for_status()
        pw=stack.enter_context(sync_playwright())
        browser=pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"),headless=True,args=["--disable-background-networking","--disable-gpu"])
        stack.callback(browser.close)
        # Desktop launcher: drag, open/close, and resize to mobile mid-drag.
        desk=browser.new_context(viewport={"width":1200,"height":800})
        dpage=desk.new_page();dpage.set_default_timeout(6000)
        desk_errors=[]
        dpage.on("pageerror",lambda x:desk_errors.append(str(x)))
        dpage.goto(external+"/",wait_until="domcontentloaded")
        host=dpage.locator("[data-growthsent-launcher]")
        handle=dpage.get_by_role("button",name="Move support launcher. Drag, or use arrow keys. Press Home to reset its position.",exact=True)
        expect(handle).to_be_visible()
        box=handle.bounding_box();assert box, "drag handle has no box"
        dpage.mouse.move(box["x"]+box["width"]/2,box["y"]+box["height"]/2)
        dpage.mouse.down();dpage.mouse.move(600,400,steps=10);dpage.mouse.up()
        assert host.evaluate("n=>n.style.left") not in ("",None), "desktop drag did not move the launcher"
        moved=host.bounding_box();assert moved and moved["x"]<700 and moved["y"]<500, moved
        dpage.get_by_role("button",name="Support",exact=True).click()
        expect(dpage.locator("iframe#growthsent-support")).to_be_visible()
        dpage.get_by_role("button",name="Close support",exact=True).click()
        expect(dpage.locator("iframe#growthsent-support")).to_be_hidden()
        box=handle.bounding_box();assert box, "drag handle has no box after close"
        dpage.mouse.move(box["x"]+box["width"]/2,box["y"]+box["height"]/2)
        dpage.mouse.down();dpage.mouse.move(500,300,steps=5)
        dpage.set_viewport_size({"width":390,"height":844})
        dpage.mouse.move(80,80,steps=5);dpage.mouse.up()
        assert host.evaluate("n=>[n.style.left,n.style.top]")==["",""], "mobile resize during drag kept an inline position"
        expect(handle).to_be_hidden()
        dpage.get_by_role("button",name="Support",exact=True).click()
        expect(dpage.locator("iframe#growthsent-support")).to_be_visible()
        dpage.get_by_role("button",name="Close support",exact=True).click()
        expect(dpage.locator("iframe#growthsent-support")).to_be_hidden()
        assert not desk_errors, desk_errors
        desk.close()
        print("PASS real Chromium 1200x800: desktop drag, open/close, and resize to 390px during an active drag restores mobile anchoring.")
        ctx=browser.new_context(viewport={"width":390,"height":844})
        page=ctx.new_page();page.set_default_timeout(6000)
        page_errors=[]
        page.on("pageerror",lambda x:page_errors.append(str(x)))
        page.goto(external+"/billing",wait_until="domcontentloaded")
        launcher=page.get_by_role("button",name="Support",exact=True);launcher.click()
        frame=page.frame_locator("iframe#growthsent-support")
        expect(frame.locator("#space")).to_have_value("billing")
             # Keep a reference to the original iframe to verify reuse.
        iframe = page.locator("iframe#growthsent-support")
        original_iframe = iframe.element_handle()

        # An untouched form should follow SPA navigation.
        frame.get_by_role("button", name="Close support panel").click()
        expect(iframe).to_be_hidden()

        page.evaluate("history.pushState({}, '', '/home')")
        launcher.click()

        expect(iframe).to_be_visible()
        expect(frame.locator("#space")).to_have_value("general")
        expect(frame.locator("#name")).to_have_value("")
        expect(frame.locator("#subject")).to_have_value("")
        expect(frame.locator("#body")).to_have_value("")
        assert iframe.evaluate("(node, original) => node === original", original_iframe)

        # An edited draft should survive subsequent SPA navigation.
        frame.locator("#space").select_option("general")
        frame.locator("#name").fill("Synthetic visitor")
        frame.locator("#subject").fill("Browser check")
        frame.locator("#body").fill("This is a synthetic support ticket.")

        frame.get_by_role("button", name="Close support panel").click()
        expect(iframe).to_be_hidden()

        page.evaluate("history.pushState({}, '', '/billing/settings')")
        launcher.click()

        expect(iframe).to_be_visible()
        expect(frame.locator("#space")).to_have_value("general")
        expect(frame.locator("#name")).to_have_value("Synthetic visitor")
        expect(frame.locator("#subject")).to_have_value("Browser check")
        expect(frame.locator("#body")).to_have_value(
            "This is a synthetic support ticket."
        )
        expect(iframe).to_have_count(1)
        assert iframe.evaluate("(node, original) => node === original", original_iframe)
        assert page.locator("[data-growthsent-launcher]").evaluate("n=>getComputedStyle(n).position")=="fixed"
        frame.get_by_label("Your name or alias").fill("Synthetic visitor")
        frame.get_by_label("Subject").fill("Browser check")
        frame.get_by_label("Message",exact=True).fill("This is a synthetic support ticket.")
        frame.get_by_role("button",name="Send message",exact=True).click()
        expect(frame.get_by_text("Message sent.",exact=False)).to_be_visible()
        row=owner.get(spaces).json()["threads"][0];tid=row["id"]; owner_url=spaces+"/"+tid
        assert row["space"]=="general"
        owner.post(owner_url+"/private-notes",json={"body":"Confidential test note"}).raise_for_status()
        owner.post(owner_url+"/replies",json={"body":"Founder public response"}).raise_for_status()
        frame.get_by_role("button",name="Check for replies").click()
        expect(frame.get_by_text("Founder public response")).to_be_visible()
        expect(frame.get_by_text("Confidential test note")).to_have_count(0)
        with page.expect_popup() as popup:
            frame.get_by_role("link",name="Open full support page",exact=False).click()
        full=popup.value; full.set_default_timeout(6000)
        expect(full.get_by_text("Founder public response")).to_be_visible()
        assert full.url.startswith(url+"/full/") and "#" not in full.url
        full.get_by_label("Your reply").fill("Reply from expanded page")
        full.get_by_role("button",name="Send reply").click()
        expect(full.get_by_text("Reply sent.")).to_be_visible()
        owner.patch(owner_url,json={"status":"closed"}).raise_for_status()
        full.get_by_role("button",name="Check for replies").click()
        expect(full.locator("#closed")).to_be_visible()
        owner.patch(owner_url,json={"status":"open"}).raise_for_status()
        frame.get_by_role("button",name="Check for replies").click()
        expect(frame.get_by_text("Reply from expanded page")).to_be_visible()
        owner.post(owner_url+"/revoke-access",json={}).raise_for_status()
        full.get_by_role("button",name="Check for replies").click()
        expect(full.get_by_role("heading",name="Conversation unavailable")).to_be_visible()
        full.get_by_role("button",name="Start a new message").click()
        expect(full.get_by_role("heading",name="Contact the team")).to_be_visible()
        frame.get_by_role("button",name="Close support panel").click()
        expect(page.get_by_role("button",name="Support",exact=True)).to_be_visible()
        assert not page_errors, page_errors
        print("PASS real Chromium 390x844: strict-CSP cross-origin launcher, SPA navigation, clean-form context updates, draft preservation, iframe reuse, contextual intake, owner reply, hidden notes, one-time full page, visitor reply, close/reopen and revoked-link recovery.")
if __name__=="__main__": main()
