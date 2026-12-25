# GrowthSent professional mailbox: local / Atlas-capable development build

> Historical verification record for an earlier development snapshot. Test results and deployment status below are not a current production guarantee. For active guides, see the [documentation index](../README.md).

This is a code release, not a public email service. It retains the original GrowthSent support desk and project-specific mailbox dashboard, and the separate local SQLite mode. Mongo mode is intended to use the a dedicated MongoDB Atlas database through the PyMongo driver; a network-enabled runtime is required. There are no secrets in this source bundle. No AWS resources, public DNS, live Atlas database writes, production mail, or payment setup are part of this release.

## What a professional mailbox needs

- Compose, recipient types (To/Cc/Bcc), reply, reply all, forward, send queue, drafts, inbox, sent, archive, trash, spam, and unread/star states.
- Project-scoped mailbox and alias switching; threaded messages; metadata and content search; attachment download and prudent preview.
- Owner-only mail organization and settings; project-specific quotas and visibility.
- Verified domain ownership (DNS proof, distinct from mail-provider routing).
- A dependable mail transport, authentication, delivery observability, phishing/malware controls, backup/restore, rate limits, abuse handling and reliable tenant isolation.

See the workstream-specific documents and test results below. A local transport's acceptance is not evidence of Internet delivery. Account-wide quotas and subscription enforcement have not been connected to a payment service.

## Before a public pilot

1. Run the Mongo replica-set integration and concurrency tests using a separate test-only database. Instantiate the existing dedicated application login from a network-enabled backend host; never install the credential in the frontend. Provision the intended empty Atlas namespace with the explicit CLI, verify indexes/readiness, and restrict any existing permissive IP allowlist to authorized runtime IPs or a private endpoint.
2. Configure and validate a real Clerk instance, HTTPS, host/origin allowlists, access boundaries and an actual browser walkthrough; test session expiration, recovery and revocation. Keep local mode for development only.
3. Select production mail transport; configure recipient envelope routing, provider-verified domains, SPF, DKIM and DMARC, malicious attachment scanning and quota handling. Configure and test signed delivery events, bounces/complaints, suppression, retries, and reconciliation of uncertain acceptance. Do not send production messages until verified.
4. Implement long-term retention/export/deletion, tested automated backup/restore with Atlas and object storage, application-level rate limits, account-wide quotas and abuse monitoring.
5. Introduce paid outbound entitlement only after actual billing integration and reconciliation. Do not promise SMTP/IMAP interoperability, calendar, or office-suite features in this build.

## Implemented in this release

| Area | Local functionality |
|---|---|
| Webmail | Native Mongo or separate SQLite mailboxes, aliases, inbound MIME, drafts, reply/reply-all, text-only forward, outbox/cancel, local Sent capture, thread view, folders, flags, mailbox/project switching. |
| Search and organization | Owner-private advanced sender/subject/date/attachment search and all-folder search; custom labels, bulk mail actions, contacts, per-address plain-text signatures, reusable templates. |
| Safety | Bounded MIME processing, safe plain-text reading, extension/type block policy and Spam routing, blocked raw/attachment downloads, bounded UTF-8 text attachment preview; not an antivirus or phishing classifier. |
| Domain management | Project-bound challenge and authoritative DNS check, readiness diagnostics for MX/SPF/DKIM/DMARC, expiring verification and renewal operator command. DNS presence is not real delivery proof. |
| Auth | Optional Clerk v2 JWT verifier with operator-enrolled subject mapping, no local fallback in configured Clerk mode. The actual Clerk JS client and real sign-in/MFA are not configured. |
| Storage | Project-specific persisted mail and outbox counters, 512 MiB logical mail budget and 64 MiB queue raw budget; Mongo chunked raw and attachment bytes, SQLite and Mongo remain independent. |

No rich HTML composing/rendering, attachments auto-forwarding, schedule-send, snooze, IMAP/POP server, automatic email forwarding, shared team roles, payment/subscription gateway, real carrier transport, or production spam classifier has been added. Basic user-visible Spam folder and safety policy are in place. Forwarding intentionally copies only plain text, not original recipients' hidden Bcc addresses or attachments. See [`MAIL_CONTENT_POLICY.md`](../mail/MAIL_CONTENT_POLICY.md), [`MAIL_PRODUCTIVITY.md`](../mail/MAIL_PRODUCTIVITY.md), [`MAIL_DOMAIN_DNS.md`](../mail/MAIL_DOMAIN_DNS.md), [`CLERK_AUTH.md`](../integrations/CLERK_AUTH.md), [`ATLAS_SUPPORT.md`](../integrations/ATLAS_SUPPORT.md), and [mail dashboard acceptance](../../tests/MAIL_UI_ACCEPTANCE.md).

## Reproduce verification

Install `requirements.txt`, `requirements-dev.txt`, `requirements-atlas.txt`, `requirements-clerk.txt` and optional `mongomock` in a new virtual environment. The currently tested environment used Python 3.12.16, FastAPI 0.141.1, Uvicorn 0.52.1, MCP 1.29.0, PyMongo 4.20.3, mongomock 4.3.0, dnspython 2.9.2, PyJWT 2.13.0 and pytest 9.2.0. The pinned newer Uvicorn/MCP versions were not freshly installed in this environment.

```sh
python -m pytest -q
node --test tests/embed-permissions.test.cjs tests/widget-guest.test.cjs
node tests/dashboard-clerk-auth.cjs
GROWTHSENT_TEST_PRO_MAIL=1 python tests/run-dashboard-ui.py
```

Optional real Mongo tests require an explicitly disposable loopback-only replica set. The Mongo test double covers sequential application/API behavior, not transaction isolation or Atlas connectivity. Do not use the production M10 credentials in tests.

## Integrated verification (Dec 23, 2026)

- Combined Python suite: 73 passed, 5 optional cases skipped; the separately added cross-feature Mongo/API test passed (74 locally verified cases across those runs).
- Widget Node suite: 4 passed; Clerk controller test with synthetic SDK: passed.
- Original support/mail and extended pro-mail dashboard controller workflows passed against real local FastAPI and loopback SMTP. One controller rerun under CPU contention hit a transient connection and was followed by a successful rerun; the shim now closes keep-alive connections and the application retries a failed idempotent settings GET once.
- The real product's SMTP and HTTPS deliverability have not been tested on external servers. No production resources or live customer data were touched.
- Real replica-set run: 10 passed, 1 intentional mock-only skip in the Mongo support and mailbox suites on disposable MongoDB Community 7.0.15. Concurrent same-key submissions and inbound replay, rollback after an injected write failure, local capture/Sent mirroring, support operations and reconnect persistence were exercised. This is not a live Atlas, MongoDB 8, or multi-node failover test.
- Rendered browser acceptance passed on Chromium 158 at desktop 1280×850 and mobile 390×844, against the real loopback FastAPI dashboard and disposable SQLite fixture. Login, sidebar-free Projects, reading/reply-all and conversation controls, plain-text attachment preview, labels and bulk assignment/filtering, and mobile reader/back were exercised. A 12 px mobile header overflow was fixed and retested: document width equals the 390 px viewport. No browser page errors in the tested flow. The test did not open the real OmniProcure website or configure any production service.
