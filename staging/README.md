# OmniProcure staging: guest BOM → founder → guest

This recipe targets the **local guest BOM sandbox** in a disposable copy of OmniProcure, not its dashboard, live website, public repository, or real supplier services. Do not use production credentials, real customer data, an existing mailbox or a live checkout.

### 1. Prepare two local copies

Use the connected GrowthSent source and a fresh copy of OmniProcure. Set `GS` and `OMNI` to their absolute paths in each terminal. Use the Python environment from the [GrowthSent README](../README.md#quickstart) for its commands. For OmniProcure, use a separate Python environment with `pip install -r requirements.txt` plus its locked Node dependencies (`npm ci`). The verified source archive pins Next.js 16.5.1. Do not copy any `.env*` files. Browser/server URLs below use **127.0.0.1**, not `localhost`.

### 2. Create a disposable founder and project

In GrowthSent:

```sh
python -m growthsent_workspace.recovery init /tmp/gs-omni-test  # once, empty directory
python -m growthsent_workspace.main --data /tmp/gs-omni-test add-founder qa@example.invalid
python -m growthsent_workspace.main --data /tmp/gs-omni-test serve --port 8011
```

Open http://127.0.0.1:8011 and sign in. Create **OmniProcure staging** with website origin **http://127.0.0.1:3000**. Copy its project ID from its install URL. This is a public routing identifier, not a founder token.

### 3. Install the widget through the real MCP

```sh
cd "$GS"
python staging/install-omniprocure.py "$OMNI" YOUR_PROJECT_ID --mode overlay
```

This first command only prints the guarded diff and its fingerprint; it never edits the founder repository. Sign into GrowthSent, open the project's Setup approval, check the exact mode and diff fingerprint, and generate the one-time grant. Save it outside the staging checkout with private permissions, without putting it in history or the agent prompt:

```sh
export GROWTHSENT_INSTALL_GRANT_FILE="$(mktemp)"
python -c 'import getpass,os,pathlib;pathlib.Path(os.environ["GROWTHSENT_INSTALL_GRANT_FILE"]).write_text(getpass.getpass("Paste the one-use local install grant: "))'
python staging/install-omniprocure.py "$OMNI" YOUR_PROJECT_ID --mode overlay --apply-reviewed REVIEWED_FINGERPRINT
```

A new approval is needed for a different diff or after its ten-minute expiry. Stop if the diff, origin or selected project changed. The disposable staging helper scans through the real MCP, checks the allowed one-line change, applies the reviewed plan, and verifies no change remains. An unexpected diff is refused. For the second mode, first bind and serve a support page at a separate origin as described in the [MCP installer guide](../docs/integrations/MCP_INSTALLER.md), then use `--mode overlay_and_page`. Add `--write-patch PATH` to save **your** personalized diff. This does not create accounts, send data, commit, push, or publish anything. General and Bugs are offered; the guest explicitly selects Bugs. The URL fragment and the BOM contents do not automatically enter the ticket.

### 4. Run isolated OmniProcure

Start the **real FastAPI** in its own clean test environment. No stored `.env.local`; the settings below must not contain real keys. Keep the service bound to loopback:

```sh
cd "$OMNI"
APP_ORIGIN=http://127.0.0.1:3000 OMNIPROCURE_DB_PATH=/tmp/omni-gs-guest.sqlite3 \
  OEM_SECRETS_API_KEY= ANTHROPIC_API_KEY= SUPABASE_DATABASE_URL= \
  python -m uvicorn backend.main:app --host 127.0.0.1 --port 8012 --no-access-log
```

In another terminal in the same local machine/network namespace:

```sh
cd "$OMNI"
export FASTAPI_URL=http://127.0.0.1:8012 NEXT_TELEMETRY_DISABLED=1
# Linux example: reuse a local font for a repeatable, offline-font preview.
export OMNI_TEST_FONT=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf
export NEXT_FONT_GOOGLE_MOCKED_RESPONSES="$GS/staging/font-fixture.cjs"
npm run build -- --webpack
npm run start -- --hostname 127.0.0.1 --port 3000
```

The font substitution is for the staging build only; it does not change OmniProcure source. On another OS set `OMNI_TEST_FONT` to an absolute path to an installed TTF. There is no mock for the BOM, widget, visitor requests, founder session, or reply API.

### 5. Try the full handoff

1. Open http://127.0.0.1:3000/#bom-sandbox as a guest. Choose **IoT sensor board**, then **Process BOM**. Three sample components should be **Not Checked**; no supplier lookup is configured.
2. Click **Support** in the corner to open the overlay inside OmniProcure. Choose **Bugs**, give the synthetic visitor a name and ask “What does Not Checked mean?”. Send, then copy the private conversation link; do not share it publicly.
3. As the founder, in GrowthSent open the OmniProcure project's **Bugs** inbox. Open the request and reply: “The sample parsed; supplier lookup was skipped in staging.”
4. In the second mode, click **Open full support page (new tab)** after sending to continue the same conversation. Otherwise open the guest's private link in a fresh browser session, or use its refresh action. Verify the founder reply appears. Another guest without the link must not be able to read the thread.

To repeat the **HTTP-level** version on those same three running services, execute `python staging/check-handoff.py YOUR_PROJECT_ID qa@example.invalid` in GrowthSent. Enter only your disposable local password. It submits a synthetic thread and founder reply, verifies the original no-key guest BOM via Next's backend rewrite, and checks that a fresh visitor client can retrieve the reply only using its private credential. The test does not drive browser clicks. Stop the servers when done. Never deploy the mock-font setup or a QA database.
