# The local GrowthSent dashboard

This is the original violet support-desk UI plus a Mail workspace. The Python server serves the frontend and its authenticated API on the same loopback origin. It does not use the Sites Worker or share the demo's data. Nothing in the client starts SMTP, verifies public DNS, or delivers internet mail.

1. From the checkout, initialize a **fresh** local workspace once, create a founder interactively, then start the web app. For an existing directory use the recovery instructions rather than rerunning initialization.
   ```sh
   python -m growthsent_workspace.recovery init /path/to/new-workspace
   python -m growthsent_workspace.main --data /path/to/new-workspace add-founder founder@example.test
   python -m growthsent_workspace.main --data /path/to/new-workspace serve --port 8011
   ```
2. Open `http://127.0.0.1:8011/#projects`. Each project card opens its own **Support Desk** or **Mail**. No sample messages are inserted.
3. In Mail → Mail settings, create a reserved `.test` domain, run the displayed operator command with the correct data directory, refresh, then create a mailbox and any aliases. This proves only a **local fixture**, not ownership of a public domain.
4. The inbound SMTP test listener is a separate process. In development, follow [`MAIL_BACKEND.md`](../mail/MAIL_BACKEND.md) to start it and submit a synthetic message to an existing test mailbox. In Mail → Inbox, search, select, download an attachment or the raw message, or file the text as a support ticket. Imported senders are unverified. Attachments stay in Mail. Internal notes never queue an outbound message; widget replies still go to visitor threads.
5. Compose with test addresses and save a draft or choose **Queue locally**. Outbox shows the submission even if the worker isn't running. Run the local worker as described in [`MAIL_BACKEND.md`](../mail/MAIL_BACKEND.md), then refresh. **Accepted locally** refers to a local capture/loopback acceptance, never public delivery.
6. In Support Desk → Widget setup a founder can approve an exact plan fingerprint after reviewing it. Displayed grants are one-use; see installer instructions. On a widget support thread, **Revoke visitor link** stops old visitor credentials from working.

From a checkout with Python dependencies and Node installed, run `python tests/run-dashboard-ui.py`. It creates and tears down a fresh temporary workspace and loopback services. It checks the served JavaScript with a small DOM harness, session cookies, real HTTP and SMTP. This is **not rendered-browser, accessibility, or visual sign-off**. Before a pilot, also exercise desktop/mobile with a real browser and keyboard: sign-in → projects → both products, modal focus/close behavior, recovering from a failed request, and the full visitor → owner → visitor flow.
