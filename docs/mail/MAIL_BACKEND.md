# GrowthSent local webmail backend

This is a working **project-scoped webmail API, SMTP receiver and outbound worker for local testing**. The existing support widget, founder sign-in, support dashboard and installer still run. The connected dashboard has a [local Mail workspace](../getting-started/DASHBOARD_LOCAL.md) backed by these APIs. This is **not a public MX, SMTP relay, IMAP/POP server or a production Zoho Mail replacement**. No AWS SDK, AWS account, DNS configuration, real provider credential or external recipient is required. Use synthetic data.

## Run the complete loop

Requires Python 3.12+, the dependencies in `requirements-dev.txt` and a shell. Start each process from the extracted project root using the same virtual environment and data directory. Use a fresh data directory on a disk you trust.

**Terminal A — dashboard, owner session and HTTP mail API**

~~~sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
export DATA="$PWD/.local-growthsent"
python -m growthsent_workspace.recovery init "$DATA"  # once only
python -m growthsent_workspace.main --data "$DATA" add-founder founder@example.test
python -m growthsent_workspace.main --data "$DATA" serve --port 8011
~~~

**Terminal B — SMTP receiver.** It listens on 127.0.0.1 ONLY and accepts only known recipients. Leave it running.

~~~sh
. .venv/bin/activate
export DATA="$PWD/.local-growthsent"
python -m growthsent_workspace.mail_inbound --data-dir "$DATA" --port 8025
~~~

**Terminal C — one email from billing to support and one reply.** The demo prompts for the password you set in Terminal A. It logs into the owner HTTP API, creates a project and two mailboxes under a fresh synthetic domain, submits mail, drains the queue to the real loopback SMTP listener, reads Inbox and Sent via HTTP, sends a threaded reply and files a support ticket. It calls only the two localhost ports and the local test-domain verifier. It creates **real local fixture records**; it does not reset/deploy your application. In a shared local environment, stop unrelated mail workers and use a fresh data directory: workers drain due jobs across all projects in that directory.

~~~sh
. .venv/bin/activate
export DATA="$PWD/.local-growthsent"
python staging/mail-roundtrip.py --data "$DATA" --founder founder@example.test
~~~

Expect two jobs with status `sent`, a reply whose `thread_id` matches the original Sent message for its mailbox, and a new support ticket. Sign in at http://127.0.0.1:8011/ and open the demo project. Select **Open Mail** to verify the original message and reply in **Inbox** and **Sent**. The imported support ticket appears under **Open Support Desk → Bugs**. Mail delivery remains local to the test environment.

For a non-delivery capture instead of SMTP, leave out `--smtp-port`:
~~~sh
python -m growthsent_workspace.mail_outbound --data-dir "$DATA" --limit 20
~~~
Default output is an on-disk .eml capture; it does **not** populate any recipient's inbox. With `--smtp-port 8025`, the worker connects only to localhost and requires test recipients. Run with `--watch` for ongoing dispatch. No worker or listening SMTP socket is automatically started by the dashboard process. HTTP 202 means **queued**, not received or delivered; `sent` reflects the chosen local capture/SMTP transport only. An uncertain delivery is not automatically resent.

## Private HTTP routes

All routes below have prefix `/api/workspace/projects/{project_id}/mail`. First POST JSON to `/api/workspace/login` with `email` and `password`; preserve the session cookie. Create projects at the existing `POST /api/workspace/projects` endpoint. Use the dashboard's exact origin and `Content-Type: application/json` for POST/PATCH/PUT/DELETE. CLI clients need a cookie jar; never put a founder password or session into a widget.

| Verb and path | Request or action |
| --- | --- |
| POST /domains ; GET /domains | Request a domain with `{"domain":"your-demo.test"}`; list this project's claims, verification status and TXT challenge. |
| POST /mailboxes ; GET /mailboxes | Create with `{"address":"hello@your-demo.test"}`; requires a verified domain. |
| POST /aliases ; GET /aliases | Route another address using `{"address":"bugs@your-demo.test","target":"hello@your-demo.test"}`. Exact routes only, no catch-all. |
| POST /aliases/disable | Stop routing this alias using `{"address":"bugs@your-demo.test"}`; existing messages survive. |
| GET /messages | Filter with `folder` (inbox, sent, drafts, archive, spam, trash), `mailbox`, `thread_id`, `q`, `limit`, `offset`. Returns `messages` newest first, with previews. Default folder inbox. |
| GET /messages/{id} | `message` details, text, recipient and attachment metadata. No inline HTML rendering. |
| GET /threads/{thread_id} | Paginated `messages` in chronological order across folders. |
| GET /messages/{id}/raw ; /messages/{id}/attachments/{index} | Download original MIME (.eml) or a decoded part; downloads are attachments, not inline active content. |
| PATCH /messages/{id} | Move a message or set flags, e.g. `{"is_read":true,"starred":true,"folder":"archive"}`. |
| DELETE /messages/{id} | Move to trash; retrying never permanently removes it. Specify JSON content type. |
| POST /messages/{id}/purge | Permanently remove a message already in trash with `{"confirm":true}`; cannot be undone. Export, support tickets, worker capture files and backup retention are separate. |
| POST /drafts ; PUT /drafts/{id} | Create/replace a draft: `mailbox`, optional `from_address`, and compose fields below. Drafts may have no recipients. |
| POST /drafts/{id}/send | Queue a saved draft with `idempotency_key` and optional `reply_to_id`; source draft stays until you explicitly trash it. |
| POST /send | Queue a message. Needs `from_address` and `idempotency_key`; arrays `to`, `cc`, `bcc` (at least one recipient total), `subject`, `body`, optional attachments and `reply_to_id`. |
| GET /outbox ; GET /outbox/{id} | List paged `deliveries` or inspect one `delivery`. Its `sent_item` links to the Sent copy once indexed. |
| POST /outbox/{id}/cancel | With JSON `{}`, cancel a queued/retry job before submission. An accepted message cannot be recalled. |
| POST /messages/{id}/ticket | Copy the plain text of one received email into a support space: `{"space":"bugs"}`. Keeps at most 8,000 body characters, no attachments. Same email and space return the original ticket; a different space returns 409. Filing never issues a visitor credential or sends a reply. |

Recipients are plain addresses, not display-name address lists. Attachments on compose/draft use `{"filename":"notes.txt","content_type":"text/plain","data_base64":"aGk="}`. The entire owner mail JSON body is limited to 2 MiB; SMTP messages have a separate 5 MiB limit. The outbound engine permits 10 attachments (1 MB each, 2 MB decoded total; the HTTP JSON cap may be tighter after base64), 50 recipients per message, and 200 recipient-envelopes per project per rolling 24 hours. Loopback SMTP transport uses only reserved .test/.example/.invalid addresses and ports 1024–65535. Scope IDs and email addresses are never credentials. Use a fresh idempotency key per different send and the **same** key plus unmodified fields on retry. Reusing a key with different content conflicts. Bcc is excluded from the transmitted headers. Sending requires an address that belongs to the authenticated project. A support ticket and an email are different objects. The support owner API marks threads with `source_kind`. For `widget`, post to `/api/workspace/projects/{project_id}/threads/{id}/replies` for a visitor-visible response. For `email`, post to the same thread’s `/notes` instead: the entry is owner-only and **never queued or sent to the sender**. Using the wrong action returns 409. To email the sender intentionally, use the mail compose/send flow. No email address serves as proof of identity.

On an email ticket, `email_source.message_id` identifies the original in that project, not its RFC Message-ID. `original_text_chars`, `copied_text_chars`, and `body_truncated` describe the stored display text at filing time, not the complete MIME or attachment contents. Values are null for older imports with unknown copy statistics. The original SMTP message may have been purged; that does not delete the independent support copy. Attachments are not included, and the displayed sender is unverified. Historical founder messages on imported threads are labeled internal notes because no delivery took place.

## What remains before a real mail service

- This build deliberately doesn't verify public DNS, accept Internet SMTP or deliver Internet mail. The local operator CLI `verify-test-mail-domain PROJECT DOMAIN OBSERVED_TXT` only accepts reserved `.test` domains. A requester echoing their TXT challenge is **not proof of domain ownership**. A future trusted verifier must read the exact TXT record independently from DNS and handle revalidation and offboarding.
- Use an established inbound MTA or provider and authenticated envelope metadata, transport security, SPF/DKIM/DMARC outcomes and production-grade spam/attachment filtering. A Spam folder is not malware detection. Add a configured outbound gateway, signing, sender verification, suppression lists, bounce/complaint processing and tested rate/abuse limits; don't expose the development receiver or forward it to the public internet.
- Provide production HTTPS/session configuration, distributed limits, encryption/key management, quotas/retention/export/erasure across **all** durable components, mailbox user roles, backups and restore drills, plus monitored delivery, long-term lifecycle and failover. SQLite files and raw MIME/capture data on local disk contain private contents; protect them, never commit them.
- Billing, public mailbox UI, third-party mail-client protocols (IMAP/POP/SMTP submission), calendar/contacts, live domain names, production deliverability and performance/load testing are **not** part of this release.

**Run tests:** `python -m pytest -q` and `node --test tests/embed-permissions.test.cjs`. All mail tests use fresh synthetic data; no AWS or public mail server is contacted.

See [the offline storage and recovery runbook](../operations/RECOVERY.md) before adopting an older data directory or making/restoring a backup. A stopped or unready workspace must not be reinitialized over existing data.
