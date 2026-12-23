"""Real browser acceptance of the MCP-installed site plus the owner's UI.
Optional: install Playwright and its Chromium; or set CHROMIUM_PATH to an installed binary.
Run from the repository root: python tests/run-support-owner-journey.py
"""
from contextlib import ExitStack
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from playwright.sync_api import expect, sync_playwright
from test_support_release_journey import fixture, USERNAME, PASSWORD


def main():
    with ExitStack() as stack:
        work = Path(stack.enter_context(TemporaryDirectory(prefix="growthsent-browser-journey-")))
        store, base, pid, full_path, *_ = stack.enter_context(fixture(work, "hosted"))
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"), headless=True,
                                    args=["--disable-background-networking", "--disable-gpu"])
        stack.callback(browser.close)
        guest = browser.new_context(viewport={"width":390, "height":844}).new_page()
        founder = browser.new_context(viewport={"width":1280, "height":850}).new_page()
        errors = []
        for page in (guest, founder):
            page.set_default_timeout(9000)
            page.on("pageerror", lambda error: errors.append(str(error)))
        guest.goto(store)
        guest.get_by_role("button", name="Support", exact=True).click()
        frame = guest.frame_locator('iframe[title="GrowthSent support conversation"]')
        subject = "MCP storefront integration check"
        frame.locator("#name").fill("Synthetic visitor")
        frame.locator("#subject").fill(subject)
        frame.locator("#body").fill("Does my request reach the founder?")
        frame.get_by_role("button", name="Send message").click()
        expect(frame.locator("#subjectTitle")).to_have_text(subject)

        founder.goto(base + "/#projects")
        founder.locator("#login [name=email]").fill(USERNAME)
        founder.locator("#login [name=password]").fill(PASSWORD)
        founder.locator("#login button").click()
        founder.get_by_role("link", name="Open Support Desk").click()
        row = founder.locator("button[data-thread]").filter(has_text=subject)
        row.click()
        expect(founder.get_by_text("Does my request reach the founder?", exact=True)).to_be_visible()
        founder.locator("[data-compose=note]").click()
        note = "This note stays inside the owner dashboard"
        founder.locator("#reply-text").fill(note)
        founder.locator("#reply button[type=submit]").click()
        expect(founder.get_by_text(note, exact=True)).to_be_visible()
        founder.locator("[data-compose=reply]").click()
        reply = "I can see your request from the installed website."
        founder.locator("#reply-text").fill(reply)
        founder.locator("#reply button[type=submit]").click()
        expect(founder.get_by_text(reply, exact=True)).to_be_visible()
        frame.get_by_role("button", name="Check for replies").click()
        expect(frame.locator("#messages")).to_contain_text(reply)
        expect(frame.locator("#messages")).not_to_contain_text(note)

        with guest.expect_popup() as pop:
            frame.locator("#expand").click()
        full = pop.value
        full.on("pageerror", lambda error: errors.append(str(error)))
        expect(full.locator("#messages")).to_contain_text(reply)
        expect(full.locator("#messages")).not_to_contain_text(note)
        assert full.url.startswith(full_path) and "#" not in full.url
        followup = "I got your answer on the full support page."
        full.locator("#reply").fill(followup)
        full.locator("#replyForm button[type=submit]").click()
        expect(full.locator("#messages")).to_contain_text(followup)
        founder.get_by_role("button", name="Refresh inbox").click()
        expect(founder.get_by_text(followup, exact=True)).to_be_visible()
        assert not errors, errors
        print("PASS real Chromium: stdio MCP installation -> mobile customer -> desktop founder inbox, internal note + reply -> hosted full-page visitor reply -> founder refresh.")


if __name__ == "__main__":
    main()
