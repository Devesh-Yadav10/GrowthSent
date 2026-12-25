<div align="center">

<img src="docs/assets/growthsent-logo.svg" alt="GrowthSent — customer support and business mail" width="520" />

<h1>GrowthSent</h1>

**The inbox infrastructure for small software teams.**

One workspace for customer conversations, project-specific mailboxes, and a support widget your coding agent can install.

[![License: MIT](https://img.shields.io/badge/License-MIT-5843CA?style=flat-square)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688?style=flat-square&logo=fastapi&logoColor=white)
![MongoDB](https://img.shields.io/badge/MongoDB-Atlas-00684A?style=flat-square&logo=mongodb&logoColor=white)
![MCP](https://img.shields.io/badge/MCP-Installer-5843CA?style=flat-square)
![Status](https://img.shields.io/badge/Status-Development-F59E0B?style=flat-square)

[Quickstart](#quickstart) · [Demo](#demo) · [Architecture](#architecture) · [Documentation](docs/README.md) · [Contributing](CONTRIBUTING.md) · [Website](https://www.growthsent.com/)

</div>

---

## Why GrowthSent?

A solo founder can launch multiple products, but each one needs a reliable way to receive customer feedback, manage support, and handle business email. Paying for multiple workspaces and configuring the same support surfaces repeatedly makes that harder than it needs to be.

GrowthSent brings these workflows together: **one project, two dedicated workspaces.**

| Support Desk | Mail |
| :--- | :--- |
| Private customer conversations, organized into Apps, Billing, Privacy and Bugs | Project-scoped inboxes, folders, drafts and threaded replies |
| Embedded visitor widget or optional full support page | Verified-domain mailboxes and aliases; local SMTP test loop |
| Coding-agent integration using MCP, with explicit owner approval | Advanced search, attachments, signatures, templates and contacts |
| Guest access with expiring or revocable links | Durable outbound queue and local capture, with retry safeguards |

> [!IMPORTANT]
> This open-source checkout is a **development build**, not a turnkey Internet mail host. Its default mail transport is loopback SMTP / local capture. Optional MongoDB Atlas, Atlas Search, Clerk and AWS SES setup checks are available. The [hosted GrowthSent service](https://www.growthsent.com/) is operated separately; the source here does not establish hosted email delivery, subscription availability or production readiness.

## Demo

<div align="center">

<img src="docs/assets/workflow.gif" alt="GrowthSent workflow: project selection, customer support widget, founder response and project mail inbox" width="100%" />

<sub>Illustrative workflow using a disposable local workspace and fictional data. No real email is sent.</sub>

</div>

1. **Open a project** — a separate support desk and mailbox for each product.
2. **Collect a request** — a customer submits a billing question through the private widget.
3. **Reply from the desk** — the founder sees the thread and replies to the visitor.
4. **Manage mail** — the project mailbox displays and organizes local test messages.

## Architecture

```mermaid
flowchart TB
    subgraph Client["Client surfaces"]
        direction LR
        F["Founder dashboard"]
        V["Visitor widget / support page"]
        C["Coding agent"]
    end
    subgraph Application["GrowthSent · FastAPI"]
        A["Owner auth + project authorization"]
        P["Public guest access / handoff"]
        S["Support threads and notes"]
        M["Mail API and message services"]
        G["MCP install approvals"]
        Q["Durable local outbox"]
    end
    R["Project-scoped repositories"]
    subgraph Persistence["Storage · select one"]
        direction LR
        SQ[("SQLite · local")]
        MO[("MongoDB Atlas")]
        SEARCH["Atlas Search · optional"]
    end
    subgraph Local["Local transport only"]
        SMTP["Loopback SMTP receiver"]
        CAP["Local SMTP / .eml capture"]
    end
    subgraph Optional["Optional integrations"]
        AUTH["Clerk JWT verification"]
        DNS["Authoritative DNS checks"]
        AWS["AWS SES identity / DKIM status"]
    end
    F -->|HTTPS in production / HTTP locally| A
    V -->|Scoped visitor token| P
    P --> S
    A --> S
    A --> M
    A --> G
    C -->|MCP: plan and apply| G
    M --> Q
    S --> R
    M --> R
    G --> R
    Q --> R
    R --> SQ
    R -. Atlas mode .-> MO
    MO -. opt-in .-> SEARCH
    M -. query .-> SEARCH
    S -. query .-> SEARCH
    SMTP --> M
    Q --> CAP
    A -. optional .-> AUTH
    M -. verification .-> DNS
    M -. read-only setup .-> AWS
    classDef accent fill:#ede9ff,stroke:#5843ca,color:#19192a
    class A,S,M,G,Q,R accent
```

The founder and guest paths have separate authorization. Every stored conversation and message is scoped to a project. A coding agent reviews an exact install plan and obtains a single-use approval before applying changes. Mail transport is deliberately separate from the web server.

## Tech stack

| Layer | Technologies |
| :--- | :--- |
| Frontend | HTML, CSS, vanilla JavaScript; responsive violet dashboard |
| Backend | Python 3.12+, FastAPI, Uvicorn, Pydantic |
| Data | SQLite for local development; PyMongo + MongoDB Atlas for optional native storage |
| Search | MongoDB Atlas Search (ranked lexical, fuzzy matching, prefix search) |
| AI developer integration | Model Context Protocol (MCP); scanner, plan, approval and installer |
| Authentication | Local founder sessions; optional Clerk JWT/JWKS verification with PyJWT and ClerkJS |
| Mail | Python email/MIME, loopback SMTP, durable outbox and local `.eml` capture |
| DNS & AWS | dnspython; optional Boto3 SES identity/DKIM status and IAM/STS checks |
| Verification | pytest, Node.js test runner, browser acceptance via Playwright |

## Quickstart

**Requirements:** Python 3.12+, Git and a POSIX shell (Linux, macOS or WSL). Node.js is optional for frontend tests. Run the following commands from the repository root unless stated otherwise. No cloud credentials or AWS subscription are required for the local workspace.

### 1. Clone and install

```bash
git clone https://github.com/kunalraha-ai/GrowthSent.git
cd GrowthSent

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
```

### 2. Initialize and start the dashboard

Use a fresh, disposable local data directory. Initialize it only once; don't reinitialize an existing workspace.

```bash
export DATA="$PWD/.local-growthsent"
python -m growthsent_workspace.recovery init "$DATA"
python -m growthsent_workspace.main --data "$DATA" add-founder founder@example.test
python -m growthsent_workspace.main --data "$DATA" serve --port 8011
```

Choose a test password when prompted, then open **[http://127.0.0.1:8011/#projects](http://127.0.0.1:8011/#projects)** and sign in.

Create a project using the exact origin of your local product, such as `http://127.0.0.1:3000`. Open its **Support Desk** or **Mail**.

### 3. Try the local mail workflow (optional)

Keep the dashboard running. Start the loopback SMTP receiver in a second terminal, using the same activated environment and data directory:

```bash
source .venv/bin/activate
export DATA="$PWD/.local-growthsent"
python -m growthsent_workspace.mail_inbound --data-dir "$DATA" --port 8025
```

In a third terminal, run the included synthetic round-trip:

```bash
source .venv/bin/activate
export DATA="$PWD/.local-growthsent"
python staging/mail-roundtrip.py --data "$DATA" --founder founder@example.test
```

Enter your local founder password. The script creates synthetic mailboxes, sends and receives mail entirely on loopback, checks reply threading, and files a support ticket. Return to the dashboard to see the fixture project. Do not run this demo against production mail or a shared dispatch queue.

### 4. Connect a coding agent via MCP (optional)

For hosted GrowthSent, follow the [MCP installation, verification and rollback guide](docs/integrations/MCP_INSTALLER.md). The coding agent runs a **local stdio server** on the machine containing the app. Here is the corresponding **loopback** development configuration:

```toml
[mcp_servers.growthsent]
command = "/absolute/path/GrowthSent/.venv/bin/python"
args = [
  "-m", "growthsent_mcp",
  "--repo", "/absolute/path/to/founder-app",
  "--app-origin", "http://127.0.0.1:3000",
  "--service-origin", "http://127.0.0.1:8011/p/PROJECT_ID",
  "mcp", "--allow-apply"
]
env = { PYTHONPATH = "/absolute/path/GrowthSent", GROWTHSENT_INSTALL_GRANT_FILE = "/absolute/private/approval.txt" }
```

Ask your coding agent to inspect the target repository and **show the install plan before applying it**. Choose an overlay-only widget or an overlay with an optional full support page. Approve the exact plan fingerprint in the owner dashboard; store the one-use grant in a private file outside source control. See the [local dashboard guide](docs/getting-started/DASHBOARD_LOCAL.md) and [staging example](staging/README.md).

### 5. Optional cloud integrations

All optional services are configured separately and remain disabled by default.

| Integration | Setup |
| :--- | :--- |
| MongoDB Atlas storage | [MongoDB storage runbook](docs/integrations/ATLAS_SUPPORT.md) |
| Atlas Search | [Search configuration and index definitions](docs/integrations/ATLAS_SEARCH.md) |
| Clerk | [Founder authentication setup](docs/integrations/CLERK_AUTH.md) · [Publishable-key integration](docs/integrations/CLERK_LIVE.md) |
| AWS SES setup | [Read-only AWS status, roles and budget tools](docs/integrations/AWS_FREE.md) |
| Custom-domain verification | [DNS ownership and readiness](docs/mail/MAIL_DOMAIN_DNS.md) |

Never commit keys, session credentials, connection strings, customer data, or a real workspace directory.

## Testing

From the repository root with the virtual environment active:

```bash
python -m pytest -q
node --test tests/embed-permissions.test.cjs tests/widget-guest.test.cjs
python tests/run-dashboard-ui.py
```

The test suite uses isolated synthetic data and loopback services. Optional MongoDB, Clerk and AWS adapter tests require their corresponding dependency files. Live service and public-delivery validation are separate from these local checks.

## Project layout

```text
GrowthSent/
├── dashboard/              # Responsive founder dashboard
├── growthsent_workspace/   # FastAPI, auth, mail, storage and search
├── growthsent_mcp/         # Coding-agent scanner, plan and widget installer
├── relaydesk/              # Support conversation primitives
├── staging/               # Disposable local integration examples
├── tests/                 # API, storage, security and UI verification
└── docs/                  # Guides, operations, archived verification and assets
```

## Documentation

Start with the [documentation index](docs/README.md). Commands in the active guides run from the repository root unless noted otherwise.

| Guide | Start here for |
| :--- | :--- |
| [Local dashboard](docs/getting-started/DASHBOARD_LOCAL.md) | Projects, support desk, mail UI and widget setup |
| [Mail backend](docs/mail/MAIL_BACKEND.md) | Local SMTP / capture workflow and authenticated API |
| [MCP installer](docs/integrations/MCP_INSTALLER.md) | Review and approve a widget install plan |
| [Storage recovery](docs/operations/RECOVERY.md) | Explicit initialization, backup and restore |
| [All technical guides](docs/README.md) | Mail safety, DNS, optional integrations, operations and historical verification |

## Contributing

GrowthSent welcomes focused contributions from new and experienced developers.

1. Browse the [good first issues](https://github.com/kunalraha-ai/GrowthSent/issues?q=is%3Aopen+is%3Aissue+label%3A%22good+first+issue%22) or propose a new improvement in [GitHub Issues](https://github.com/kunalraha-ai/GrowthSent/issues).
2. Read [CONTRIBUTING.md](CONTRIBUTING.md) and set up a disposable local workspace using the [quickstart](#quickstart).
3. Keep the change focused, run relevant tests and include the results in your pull request.

All participants are expected to follow the [Code of Conduct](CODE_OF_CONDUCT.md). Report potential vulnerabilities privately using the [Security Policy](SECURITY.md), not a public issue.

## Roadmap

- [ ] Production inbound and outbound mail transport with tested abuse prevention
- [ ] Live runtime authentication and deployment
- [ ] Production backups, retention, privacy controls and monitoring
- [ ] Subscription entitlements and payments

The local support desk and mailbox workflows are implemented. These roadmap items track production-readiness work in this repository, not a guarantee of availability on the separately operated hosted service.

## Previous SEO project

The original GrowthSent SEO application and its complete history are preserved on [`legacy-seo`](https://github.com/kunalraha-ai/GrowthSent/tree/legacy-seo). You can retrieve it without changing the new app:

```bash
git clone -b legacy-seo https://github.com/kunalraha-ai/GrowthSent.git growthsent-seo
```

## License

This implementation is released under the [MIT License](LICENSE).

---

<div align="center">
  <sub>Built for independent founders and small software teams.</sub>
</div>
