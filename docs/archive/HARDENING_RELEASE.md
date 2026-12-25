# GrowthSent local hardening release — 22 December 2026

> Historical verification record for an earlier development snapshot. Test results and deployment status below are not a current production guarantee. For active guides, see the [documentation index](../README.md).

Four GPT-6.2 Astra Ultra workstreams were developed independently, merged, and tested together. This is a local synthetic staging release, not a hosted customer launch.

## Delivered changes and verification

| Step | Change | Acceptance evidence |
|---|---|---|
| 1 — Truthful imported-email tickets | Website conversations retain visitor-visible replies. Imported emails identify their source, unverified sender, copied-text limits and original mailbox message; their support action adds an internal note only. Wrong action or changed filing space returns a conflict. | Imported note/retry stores once, no visitor access, no outbox entry, original purge does not remove the note. |
| 2 — Install and guest safety | Connected MCP install validates the actual selected local project and origin in either mode, and requires a short-lived one-use signed-in founder grant tied to the exact fingerprint, mode and binding revision. New guest links expire after 30 days and can be revoked. Full-page expansion exchanges a 60-second one-use handoff for an audience-scoped credential. Clients supply scoped operation IDs; guest creation also needs an independent private recovery secret for safe replay. | Actual local stdio MCP, rejected wrong project/origin/grant/changed content/replays, revocation/expiry, concurrent request retry, and widget controller tests. Keyless legacy callers are not retry-safe. Old guest links without expiration are invalidated. This is not verified public domain ownership. |
| 3 — Recoverable storage | Explicit initialization and checked project/store identities, missing/wrong store refusal, readiness failure rather than empty recreation. Offline backup, checksum verification, complete legacy-copy migration and restore into a fresh path. Restore invalidates sessions/guest credentials/install grants and pauses worker dispatch, which cannot resume automatically. | Synthetic backup/restore including local spool bytes, replay safety, tamper/missing/swapped DB detection, two founders/three projects across support and mail. No live data used. |
| 4 — Real violet dashboard | Original purple workspace UI and sidebar-free project page, separate Open Support Desk and Open Mail actions. Same-origin authenticated Python APIs for mail settings, mailbox aliases, search, folders, messages, attachment/raw downloads, drafts, compose, queue/status/cancel, support filing, private note/visitor reply, grant approval and link revoke. Local acceptance is not Internet delivery. | Two served JavaScript controller suites against real loopback FastAPI and inbound SMTP, including local capture worker and cross-project navigation. |

## Run and verify

See [README](../../README.md), [`DASHBOARD_LOCAL.md`](../getting-started/DASHBOARD_LOCAL.md), [`MAIL_BACKEND.md`](../mail/MAIL_BACKEND.md), [`RECOVERY.md`](../operations/RECOVERY.md) and [staging recipe](../../staging/README.md) in that order. Use a new data directory or the explicit offline legacy migration procedure. Do not initialize over previous data. Never run this development transport or a captured email against a real recipient.

- Final integrated suite: **42 Python tests passed** (two existing dependency deprecation warnings); 1 additional cross-workstream test passed independently after suite collection, for 43 verified Python cases.
- **4 Node widget/controller unit checks passed**. Both dashboard controller smoke suites passed against the final integrated server and loopback SMTP.
- Verified local runtime: Python 3.12.16; FastAPI 0.141.1, MCP 1.29.0, Uvicorn 0.52.1, HTTPX 0.28.1. Requirements still target MCP 1.30.0 and Uvicorn 0.58.0. The exact pinned clean install was previously verified by Codex on its own environment, not on this offline run.
- Full rendered browser/mobile/accessibility sign-off and actual OmniProcure click-through remain **unverified**. This computer's Chromium wrapper points to an absent binary, Playwright has no installed browser, and the fresh OmniProcure dependency installation had no local package cache and did not complete. Tests use HTTP/SMTP/stdio and DOM controller harnesses, not real browser clicks. The earlier tested synthetic browser fixture is not the actual OmniProcure site.

## Explicit release limits

No AWS credentials or resources accessed or changed; no public deployment or DNS changes; no external email sent. The existing private Sites demo remains a separate HTTP simulation and was not edited. This package is the real local Python implementation, not the Sites Worker.

Production still requires secure hosted owner and visitor boundaries, verified domains/TLS, provider integration, robust abuse quotas and distributed rate controls, secure versioned widget delivery, data retention/export/deletion, backup scheduling/offsite protection and actual restore operations, monitoring, real mail security/feedback and deliverability. Storage recovery commands here require an offline, trusted local POSIX environment; they are not cloud backup automation. Existing guest access is deliberately invalidated on migration/restore. Review unresolved mail jobs manually before enabling dispatch. Legacy one-token standalone desk is not a hosted tenant boundary.

The recommended next milestone is an invited, verified **support-only** pilot after the remaining hosted security and operational acceptance checks. Public inbound/outbound mail remains a separate release decision.
