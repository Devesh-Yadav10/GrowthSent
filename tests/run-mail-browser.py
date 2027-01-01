"""Optional Playwright acceptance test against the real loopback dashboard.

Run in a merged checkout with `python tests/run-mail-browser.py`. Requires
Playwright and a working Chromium headless shell. No network except loopback,
no production records, and no mail dispatch. The server and DB are disposable.
"""
from contextlib import ExitStack
import importlib.util
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from growthsent_workspace.catalog import Catalog
from growthsent_workspace.mail_store import MailStore
from growthsent_workspace.storage import initialize

spec = importlib.util.spec_from_file_location("ui_runner", ROOT / "tests/run-dashboard-ui.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def test_rendered_mail():
    from playwright.sync_api import sync_playwright, expect

    pwd = "Disposable browser fixture only!"
    with tempfile.TemporaryDirectory(prefix="growthsent-browser-") as tmp, ExitStack() as stack:
        data = Path(tmp) / "data"
        initialize(data)
        c = Catalog(data)
        owner = c.add_user("owner@qa.test", pwd)
        p = c.create_project(owner["id"], "Browser fixture", "http://127.0.0.1:3000")
        mail = MailStore(data)
        challenge = mail.create_domain(p["id"], "browser.test")
        mail.verify_domain(p["id"], "browser.test", challenge["txt_value"])
        box, alias = "hi@browser.test", "team@browser.test"
        mail.create_mailbox(p["id"], box)
        mail.create_alias(p["id"], alias, box)
        mail.deliver_inbound(envelope_from="visitor@fixture.test", rcpt_to=[alias], raw=b"Subject: Illustration\r\n\r\nBody", spam=False, delivery_key="browser-acceptance-01", parsed={
            "message_id":"<receipt@fixture.test>", "from_addr":"visitor@fixture.test",
            "to":[alias], "cc":["reviewer@fixture.test"], "subject":"Illustration",
            "text":"A real local browser test.", "attachments":[{"filename":"note.txt","content_type":"text/plain","data":b"Plain text attachment."}]})
        port = runner.free_port()
        origin = f"http://127.0.0.1:{port}"
        proc = runner.service(stack, "growthsent_workspace.main", "--data", data, "serve", "--port", port)
        runner.ready(proc, lambda: urlopen(origin + "/", timeout=2))
        with sync_playwright() as pw:
            executable = os.environ.get("GROWTHSENT_CHROMIUM")
            browser = pw.chromium.launch(**({"executable_path": executable} if executable else {}))
            try:
                ctx = browser.new_context(viewport={"width":1280,"height":850})
                ctx.route("**/*", lambda r: r.continue_() if r.request.url.startswith(origin + "/") else r.abort())
                page = ctx.new_page()
                exceptions = []
                page.on("pageerror", lambda e: exceptions.append(str(e)))
                page.goto(origin + "/#projects")
                page.get_by_label("Email address").fill("owner@qa.test")
                page.get_by_label("Password").fill(pwd)
                page.get_by_role("button",name="Sign in",exact=True).click()
                page.get_by_role("link",name="Open Mail").wait_for()
                assert page.locator("aside").count() == 0
                page.get_by_role("link",name="Open Mail").click()
                page.locator(".mail-row button.thread").filter(has_text="Illustration").click()
                page.get_by_role("button",name="View conversation").click()
                expect(page.locator(".mail-thread ol")).to_contain_text("visitor@fixture.test")
                page.get_by_role("button",name="Reply all").click()
                f = page.locator("#mail-compose")
                expect(f.locator('[name="from_address"]')).to_have_value(alias)
                expect(f.locator('[name="to"]')).to_have_value("visitor@fixture.test")
                expect(f.locator('[name="cc"]')).to_have_value("reviewer@fixture.test")
                expect(f.locator('[name="bcc"]')).to_have_value("")
                f.get_by_role("button",name="Close compose").click()
                page.get_by_role("button",name="Preview as text").click()
                expect(page.locator(".mail-preview pre")).to_have_text("Plain text attachment.")
                page.locator(".mail-preview").get_by_role("button",name="Close",exact=True).click()
                page.get_by_role("link",name="Mail tools",exact=True).click()
                page.get_by_role("button",name="Labels",exact=True).click()
                page.get_by_label("Label name").fill("Review")
                page.get_by_role("button",name="Save label").click()
                expect(page.locator(".mail-records")).to_contain_text("Review")
                page.get_by_role("link", name=re.compile(r"^Inbox(?:\s|\d|—|$)")).click()
                page.locator("#mail-select-page").check()
                page.locator("#mail-bulk-action").select_option(label="Add label: Review")
                page.locator("#mail-bulk").get_by_role("button",name="Apply").click()
                expect(page.locator(".mail-notice")).to_contain_text("1 of 1 updated")
                page.locator("#mail-label-filter").select_option(label="Review")
                expect(page.locator(".list-title")).to_contain_text("Review")
                page.set_viewport_size({"width":390,"height":844})
                page.locator(".mail-row button.thread").click()
                expect(page.locator(".reader")).to_be_visible()
                expect(page.locator(".reader .mail-body")).to_contain_text("real local browser")
                assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                page.get_by_role("button",name="Back to messages").click()
                expect(page.locator(".thread-list")).to_be_visible()
                assert not exceptions, exceptions
                print("PASS: rendered desktop/mobile project mailbox, thread, reply-all, preview, label, bulk, project home.")
            finally:
                browser.close()


if __name__ == "__main__":
    test_rendered_mail()
