# Install the GrowthSent widget using a coding agent

The MCP runs **locally on the computer containing the founder’s checkout**. It is
not a remote code-writing service. It scans a selected directory, asks which UI
to install, shows a file diff, verifies a short-lived approval from the project
owner, then changes only the reviewed source file. The project's existing
GrowthSent inbox is used. No founder code or diffs are uploaded: the service
receives the project, origins, mode and a plan fingerprint.

## 1. Choose the project and correct origin

Sign in to the GrowthSent dashboard, open your project's **Support Desk →
Widget setup** and copy its project install URL. Use the exact HTTPS browser
origin of the site, including `www` if applicable, with no path or trailing
slash. A preview and production site are different origins. The CLI verifies
that this origin is the project's registered website before modifying a file.

The official hosted install URL looks like
`https://www.growthsent.com/p/<project-id>`. The official preview host is
also allowed. For a completely local workspace use
`http://127.0.0.1:<port>/p/<project-id>` instead. Do not use an Amplify
alias, root homepage URL, custom widget name, guessed ID or secret URL.

## 2. Register one local stdio server in your coding agent

Install the GrowthSent checkout and its Python dependencies in a virtual
environment. Use the Python interpreter from that environment; stdio clients
cannot rely on your interactive shell's working directory. Do **not** place
GrowthSent or your grant file inside the founder's app.

Example Codex user-level TOML (substitute all absolute paths and the project ID):

```toml
[mcp_servers.growthsent]
command = "/absolute/path/GrowthSent/.venv/bin/python"
args = ["-m", "growthsent_mcp", "--repo", "/absolute/path/founder-app", "--app-origin", "https://www.example.com", "--service-origin", "https://www.growthsent.com/p/PROJECT_ID", "mcp", "--allow-apply"]
env = { PYTHONPATH = "/absolute/path/GrowthSent", GROWTHSENT_INSTALL_GRANT_FILE = "/absolute/private/growthsent/approval.txt" }
```

For a JSON client, use this **read-only** example for local development.
It starts the installer on your computer over stdio. The separately hosted
connector is a different service. Replace the absolute paths and `PROJECT_ID`
with your own values. The app runs on port 3000 and GrowthSent on port 8011
in this example.

```json
{
  "mcpServers": {
    "growthsent": {
      "command": "/absolute/path/GrowthSent/.venv/bin/python",
      "args": [
        "-m", "growthsent_mcp",
        "--repo", "/absolute/path/to/founder-app",
        "--app-origin", "http://127.0.0.1:3000",
        "--service-origin", "http://127.0.0.1:8011/p/PROJECT_ID",
        "mcp"
      ],
      "env": {
        "PYTHONPATH": "/absolute/path/GrowthSent"
      }
    }
  }
}
```

For read-only review with the TOML example above, omit `--allow-apply` and
the grant file setting. Never paste a grant or secret into either configuration.
Restart or reconnect the coding agent after changing its configuration.

### Try route discovery in a monorepo

Point `--repo` at the app that owns the layout. To try this before setup,
run the following from the GrowthSent checkout with its virtual environment
active. The example creates a temporary Next.js app under `apps/shop` and
cleans it up on exit. The scan is read-only and needs no install grant.

```sh
(
  set -eu
  repo=$(mktemp -d)
  trap 'rm -rf "$repo"' EXIT
  # A temporary path can include a symlink, such as /var on macOS.
  app="$(cd "$repo" && pwd -P)/apps/shop"
  mkdir -p "$app/src/app/(account)/billing"
  cat > "$app/src/app/layout.tsx" <<'TSX'
export default function Layout({ children }) {
  return <html><body>{children}</body></html>
}
TSX
  echo 'export default function Billing() { return <h1>Billing</h1> }' \
    > "$app/src/app/(account)/billing/page.tsx"

  python -m growthsent_mcp --repo "$app" scan
)
```

Look for `src/app/layout.tsx` as the target and
`src/app/(account)/billing/page.tsx` in `evidence`. The `(account)` route
group stays out of the URL, so the billing prefix comes first in `rules`
and unmatched paths fall back to general support.

```json
[
  {"prefix": "/billing", "space": "billing"},
  {"prefix": "/", "space": "general"}
]
```

For a static site, selecting a directory with `index.html` covers only that
document. The scanner does not infer routes from sibling HTML files, hash
links or client-side router code.

## 3. Review the install and authorize one file edit

1. Ask the agent to call `scan_project` and `plan_widget_install` **without a mode first**.
2. Select **Overlay** (the form stays on your website) or **Overlay + full page**
   (the same conversation can expand). Full-page mode is offered by the
   backend when a verified custom support site is available, or a project-scoped
   hosted URL is enabled. The hosted fallback is not your own `qa.` domain.
   The installer will never invent a destination, bind a domain or edit DNS.
3. Inspect the proposed file, routes, request spaces and diff. Copy its full
   fingerprint into the signed-in project's approval form and select the same mode.
4. In your **own terminal**, save the returned one-use grant with hidden input:

   ```sh
   export PYTHONPATH="/absolute/path/GrowthSent"
   export GROWTHSENT_INSTALL_GRANT_FILE="/absolute/private/growthsent/approval.txt"
   /absolute/path/GrowthSent/.venv/bin/python -m growthsent_mcp \
     --repo /absolute/path/founder-app \
     --app-origin https://www.example.com \
     --service-origin https://www.growthsent.com/p/PROJECT_ID save-grant
   ```

   The parent directory must be private and owned by you; the helper writes a
   0600 file. Do not paste a Clerk session, install grant, cookie or API key
   into the coding-agent conversation, command arguments, git or an MCP tool.
   Project approvals expire after ten minutes and are consumed by a successful
   approval check. If the file changes during installation, replan before
   issuing a new grant.
5. Confirm the exact edit with the agent. It calls `apply_widget_install`
   with the reviewed fingerprint, selected mode and `confirmed: true`.
   Reapplying the same installed plan's **new, no-change** fingerprint
   makes no edit and requires no replacement grant.

## 4. Verify and actually use it

Call `verify_widget_install` with the chosen mode. It checks this checkout's
source and the project's public launcher/iframe assets, including the exact
allowed frame origin. It does **not** claim your checkout has been deployed.
If your site has CSP, permit the specific GrowthSent service origin in
`script-src`, `frame-src` and `style-src` for the launcher, iframe and
launcher stylesheet; don't disable your existing CSP. The widget communicates
with GrowthSent from inside its own iframe.

To run the same checks from a terminal or script, use the `verify` command.
Add the optional `--check` flag to make its exit status reflect the result:

```sh
export PYTHONPATH="/absolute/path/GrowthSent"
/absolute/path/GrowthSent/.venv/bin/python -m growthsent_mcp \
  --repo /absolute/path/founder-app \
  --app-origin https://www.example.com \
  --service-origin https://www.growthsent.com/p/PROJECT_ID \
  verify --mode overlay --check
```

| Exit status | Meaning with `--check` |
| --- | --- |
| `0` | `ready_for_site_test` is `true`. |
| `1` | `ready_for_site_test` is `false` (JSON on stdout), or verification could not be completed (message on stderr, no JSON). |
| `2` | The command arguments are invalid. |

The JSON output is the same with or without `--check`. Without the flag, a
completed verification exits `0` even when `ready_for_site_test` is `false`.

Exit status `0` does **not** verify real-site delivery. The command never opens
your website, so it cannot tell whether the change is deployed, your CSP
permits the widget or the widget renders. It also does not check a custom
support domain used by `overlay_and_page`. Complete the steps below as well.

Rebuild/redeploy the founder app by its normal process. Visit the registered
site, open Support, create a **synthetic** ticket, reply from the correct
project’s support desk, then confirm the reply from the visitor side. Unknown
projects, origin differences, stale plans and missing grants fail closed. A
browser challenge on machine endpoints is a deployment configuration issue,
not a reason to reuse a cookie, bypass TLS, send a grant to another host or
turn off site-wide protection.

## Update or uninstall

After changing supported page routes, ask for a fresh plan; recognized
machine-generated tags can be updated without duplicates. To remove, ask for
`plan_widget_removal`, review the diff and call `remove_widget_install`
with its fingerprint and explicit confirmation. Removal is a local source edit;
it does not delete projects or conversations or affect a deployed site until
you redeploy. Modified or ambiguous tags are not removed automatically. You
can also review/revert the change using your normal version control workflow.

**Supported now:** POSIX (Linux/macOS/WSL) checkouts with one Next.js App Router
root layout (`app/` or `src/app/`) or one selected `index.html` such as
a Vite SPA entry. A shared Next root layout covers its pages; static HTML
installs cover the selected document, not unrelated static documents. Select
the application subdirectory in a monorepo. Other frameworks or ambiguous
roots are not automatically edited. No script from a founder repository is
executed by the scanner or installer.
