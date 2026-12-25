# Support Desk + MCP release gate

Scope: the founder dashboard, widget and its installer. An HTTP health check, a passing local test, or a successful deploy is not evidence that a real founder can receive a customer conversation. This release does not enable SMTP, SES, or a custom support domain.

## Reproduce locally (no credentials or email)

With the repository's development requirements installed, run this from its root:

```sh
python -m pytest -q tests/test_support_release_journey.py
python tests/test_support_release_journey.py --serve
```

The first command uses three independent disposable environments. In each, it creates a founder and project, opens a real MCP stdio session, requires an install-mode choice, previews the change, issues an owner-approved one-use grant, installs into an actual test HTML file, serves the modified site, and exercises the visitor and founder HTTP routes. Cases: overlay only; paired external full page on a separately registered localhost origin; and explicitly enabled GrowthSent-hosted full page with no custom DNS. It checks repeat-safe intake, ownership, project spaces, replies, private-note visibility, close/reopen, handoff redemption and access revocation. These cases use SQLite and local login; neither is proof of live Clerk, MongoDB or Cloudflare behavior.

For a repeatable **rendered** check, install Playwright and its Chromium (or set `CHROMIUM_PATH` to your installed executable), then run `python tests/run-support-owner-journey.py`. It drives a mobile visitor through the MCP-installed storefront, signs a separate desktop founder into the actual dashboard, tests public replies and private-note visibility, then continues the visitor conversation on a hosted full page. The added test is local; it never visits a production site.

The second command above prints a one-time local owner account and the two local URLs. Open the test storefront in a fresh browser profile and the owner dashboard in a separate profile. Exercise the manual flow below. Stop the process after use. Do not use this fixture, its credentials, or its local login scheme for staging or production.

## Operator go/no-go

1. Record the candidate commit, deployed static frontend build, API artifact and last good versions. Confirm both build assets are from the same release. Static asset updates must not accidentally replace production Clerk sign-in assets or custom edge routing. Preserve a tested rollback; do not restore older data over fresh support conversations.
2. Sign in via Clerk in the intended workspace. Select the exact founder-owned project (for a trial, use a disposable project). Confirm the saved website origin includes the correct scheme/host/port. The MCP setup dialog must describe both modes. The operator must explicitly choose and approve the same fingerprint the agent will apply; the secret grant belongs in the protected file, not Git, logs, analytics or the visitor browser.
3. Use the production installer instructions in [MCP_INSTALLER.md](../integrations/MCP_INSTALLER.md). Verify that its pinned GrowthSent HTTPS endpoint returns actual JSON install options, not an HTML frontend or Cloudflare challenge. A displayed launcher alone does not prove the agent can register a valid install binding. Do not disable the WAF globally to make an automated smoke pass.
4. Visit the *installed customer website* in a normal desktop browser, a mobile viewport and a keyboard-only session. Host CSP must allow the exact approved GrowthSent origin for `script-src`, `style-src` (launcher stylesheet) and `frame-src`; the widget response must permit that registered origin in `frame-ancestors`. Do not loosen policy to `*`. Confirm the launcher opens the widget, keyboard focus can return, and submit/retry works cross-origin without third-party cookies. Test from an external network, not just an origin server or a health endpoint.
5. Submit a clearly labeled synthetic bug. In the owner's Bugs view, find it, add a private note, reply publicly, and move it into Billing. In the visitor view, refresh, read only the public reply and reply back. Close/reopen and revoke visitor access. Reopen or sign in from a different founder account: the original ticket must remain private. Verify the conversation survives a new sign-in and a separate API instance. No real customer records or emails are needed.
6. Overlay-only: no full-page link. Hosted expanded mode: the full page is not active before authorization and has a project-scoped URL under the same GrowthSent workspace. Open it from an existing widget conversation; verify the thread continues, a second handoff redemption fails and the founder note never appears. Changing back to overlay must revoke the hosted page and its former grants. A customer's own vanity hostname is a *separate* feature: require a verified owner mapping, configured DNS/TLS and a routed host before promising it.
7. Check scoped edge protections and response headers on a normal browser request. Public widget assets, CSS and handoff endpoints must reach the API and not an HTML challenge; anonymous requests must still be unable to read private conversations. Verify mail settings, MX and SES remain unchanged. Monitor aggregate error counts (especially 403/429) without logging visitor authorization, form bodies, grant codes or private links. If a real journey fails, record the hop and response class and roll back the candidate; do not declare the support product finished.

Local tests are a release gate, not an uptime or availability guarantee. Mark any unexercised production gates **not verified**, including actual third-party website policies or custom-host DNS/TLS.
