# GrowthSent

Project-scoped business mailboxes and a support desk for small teams, with an MCP installer for coding agents.

**Development release:** see [PROFESSIONAL_MAIL_RELEASE.md](PROFESSIONAL_MAIL_RELEASE.md), [ATLAS_SUPPORT.md](ATLAS_SUPPORT.md) for native support and mailbox storage, and [CLERK_AUTH.md](CLERK_AUTH.md) for optional founder auth. Both local and Mongo modes use local mail transport only; production delivery is not configured.

## Connected development workspace

**Mail backend:** see [local SMTP, webmail API and end-to-end runbook](MAIL_BACKEND.md). The original violet dashboard now exposes both a Support Desk and real local Mail workspace per project. Optional AWS setup checks are supported; outside delivery is not configured. See [the local dashboard guide](DASHBOARD_LOCAL.md).

The existing support desk connects the polished dashboard, founder sessions, project-scoped inboxes and the MCP widget installer. It does not publish, change public DNS, send Internet mail, or connect the older hosted static preview.

## Start the workspace

Install Python 3.12+ and run from this folder:

~~~bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m growthsent_workspace.recovery init "$HOME/.growthsent-workspace"  # once only
python -m growthsent_workspace.main add-founder founder@example.test
python -m growthsent_workspace.main serve
~~~

Choose a test password with at least 12 characters when prompted. Open **http://127.0.0.1:8011/#projects**, sign in, and create a project. Its **Website origin** must match the actual founder site, such as http://127.0.0.1:3000. Use 127.0.0.1 consistently rather than alternating with localhost.

The default data directory is ~/.growthsent-workspace. Use --data /absolute/private-directory before the subcommand to isolate a test or change the location. Founder sessions and project conversations persist on the server, not in browser storage. You can test another account by creating it through add-founder and opening an independent browser session. Do not reuse your production password in this demo.

## Connect the coding agent

Copy the project-specific Widget URL shown by the dashboard. Replace placeholders in the example below. The one repository identified by --repo is the only approved edit target.

~~~toml
[mcp_servers.growthsent]
command = "/absolute/growthsent-connected/.venv/bin/python"
args = ["-m", "growthsent_mcp", "--repo", "/absolute/founder-staging-repo", "--app-origin", "http://127.0.0.1:3000", "--service-origin", "http://127.0.0.1:8011/p/PROJECT_ID", "mcp", "--allow-apply"]
env = { PYTHONPATH = "/absolute/growthsent-connected", GROWTHSENT_INSTALL_GRANT_FILE = "/absolute/private/approval.txt" }
~~~

Prompt: **“Inspect this repo, ask me to choose an install mode, and show the GrowthSent widget diff. After I approve that exact plan, install it.”** For read-only mode, omit --allow-apply.

**Connected writes require owner approval, not just the agent's confirmation.** Review the diff and copy its exact 64-character fingerprint and mode to the selected project's signed-in Setup approval. The server returns a single-use, 10-minute grant for that project, origin, mode, fingerprint and current domain bindings. Transfer only this grant to a mode-0600 file outside the founder repo; set `GROWTHSENT_INSTALL_GRANT_FILE` to its absolute path in the MCP process. Do not paste it into the coding-agent prompt, Git, source, shell history or a URL. On Unix an operator can set `umask 077`, then use `getpass.getpass()` to paste into a newly created file without echoing. The machine user must own the file. A no-change replan writes nothing and needs no new grant. Changing origins, mode or fingerprint, expiration, or reuse requires new approval. This trusts the operator's local OS and pinned loopback service; it does not prove public DNS ownership.

For a CLI-only test, use the same options with `plan --mode overlay`, then `apply FINGERPRINT --mode overlay --confirm` instead of `mcp`. A changed file or route inventory requires a new plan. Next.js App Router uses one root layout; static sites support a single index page. A connected install targets the selected project, it does not provision a second standalone mailbox.

## Prove one request

1. Run the founder staging site with its registered origin.
2. Open the Support widget and submit a clearly labeled synthetic Bugs request.
3. In the GrowthSent dashboard, open the matching project, then Bugs. Reply.
4. In the visitor widget, refresh the thread or reopen its private link.
5. Switch to another project; the previous request should not be visible there.

Projects and their SQLite mailboxes are isolated by server-side founder authorization. Public visitors get thread-specific credentials; they never get founder credentials. There is no public sign-up. The server is designed for loopback-only testing. Before a public pilot: target verified external origins, configure production authentication and HTTPS, and add distributed abuse controls, monitoring, and backups. Internet mail hosting, billing, and careers remain out of scope; the webmail backend now runs locally as described above.

~~~bash
python -m pytest -q
node --test tests/embed-permissions.test.cjs tests/widget-guest.test.cjs
python tests/run-dashboard-ui.py
~~~

Optional frontend controller smoke: run the workspace on port 8096 with a **disposable empty database** and a fresh fixture founder. Then run `node tests/dashboard-smoke.cjs` with GROWTHSENT_TEST_EMAIL and GROWTHSENT_TEST_PASSWORD set to the fixture credentials. Set GROWTHSENT_TEST_ORIGIN if the server is on a different port. This exercises the served JavaScript with a DOM shim and creates test requests, not a visual browser test.

### Two install modes

- **Overlay only** (`overlay`): clicking the Support logo opens the real
  visitor form over the founder's app, without navigating away. The project-scoped
  iframe allows exactly the website origin configured for that GrowthSent project.
- **Overlay + full support page** (`overlay_and_page`): the same overlay adds
  **Open full support page (new tab)**. Once a message is sent, opening the full
  page continues the same private conversation with a single-use, 60-second
  handoff code in the fragment. The primary credential is never sent to the
  other origin. Redemption is limited to the bound project/host/binding revision
  and produces a separate credential valid for at most one hour. The browser
  clears the fragment immediately; the current tab keeps its session separately. Unsent draft text stays in the overlay.
  Requests and replies in either view go to the same project inbox.

The MCP plan tool with no mode returns the two choices and directs the coding
agent to ask the founder. After an explicit selection it returns a diff; apply
requires that same mode, fingerprint and explicit confirmation. It never
provisions domains or changes DNS. A confirmed update switches a recognized
GrowthSent embed between modes without adding a duplicate.

#### Register the optional page (operator setup)

Use the same workspace data directory as the logged-in GrowthSent dashboard.
No public API or coding-agent tool can bind a custom hostname.

```sh
python -m growthsent_workspace.main --data ./workspace-data bind-support-page PROJECT_ID http://127.0.0.1:8013
python -m growthsent_workspace.main --data ./workspace-data serve-support-page PROJECT_ID --port 8013
```

Start the regular workspace separately, then plan with `overlay_and_page`.
The standalone listener exposes only visitor operations for the bound project;
it does not expose the founder dashboard or APIs. An old binding stops serving
after it is changed. For a real `https://qa.example.com`, first verify domain
ownership and set up DNS and HTTPS outside GrowthSent. Bind that verified
origin instead and route only that HTTPS host through your trusted reverse proxy
to `serve-support-page`, preserving the exact Host. Never expose the loopback
founder dashboard publicly or send real support traffic to this staging build.
Automated DNS verification, hosting and production onboarding are not included.

### Guest access and retry behavior

New primary visitor links expire after 30 days. The signed-in founder can revoke all guest access for one conversation with `POST /api/workspace/projects/PROJECT_ID/threads/THREAD_ID/revoke-access` and JSON `{}`. This does not delete the ticket or founder access. Links issued before this migration lack a trusted expiration and no longer work after upgrade. A guest may start a new thread if they no longer have a valid credential.

The widget sends a new random `Idempotency-Key` per submission/reply; intake also sends a separate secret `X-GrowthSent-Recovery`. Only identical content with both intake values recovers the same private conversation; reusing an operation with changed content conflicts. Visitor/owner replies are deduplicated per mailbox, thread and principal. Atomic SQLite transactions and persistent receipts survive restart. Keep both headers private and do not log them. Closing a conversation does not revoke an existing read link; use Revoke access. Older clients that omit idempotency headers are accepted but their retries are **not deduplicated**. Session storage is best-effort; clearing browser data can lose pending-operation recovery. Receipts live with the ticket, not in a separate public endpoint.

See [the offline storage and recovery runbook](RECOVERY.md) before adopting an older data directory or making/restoring a backup. A stopped or unready workspace must not be reinitialized over existing data.


## Ranked Atlas Search
See [ATLAS_SEARCH.md](ATLAS_SEARCH.md) for the optional MongoDB Search mode and reviewed indexes.

## Optional AWS no-charge foundations
See [AWS_FREE.md](AWS_FREE.md) for opt-in SES setup diagnostics, IAM/STS checks, policy lint and free budget monitoring. Real mail transport remains disabled.

## AWS readiness
See [AWS_FREE.md](AWS_FREE.md) for the optional read-only mail identity setup checks and role configuration. Deployment-specific settings and credentials are not included.

## Previous SEO project

The original SEO app is preserved on the [legacy-seo branch](https://github.com/kunalraha-ai/GrowthSent/tree/legacy-seo) at commit `f115a23ae29dd704ffbbbf264d94a149d5c807f4`. To check it out separately:

```bash
git clone --branch legacy-seo https://github.com/kunalraha-ai/GrowthSent.git growthsent-seo
```

The original commit history remains intact. The new branch is a development implementation, not an internet-facing mail host.
