# GrowthSent webmail backend: local release evidence

> Historical verification record for an earlier development snapshot. Test results and deployment status below are not a current production guarantee. For active guides, see the [documentation index](../README.md).

**Scope.** A local integration release, not an Internet email service or an authenticated SMTP/IMAP mailbox for third-party clients. No AWS calls, live account credentials, real DNS verification, external messages or public listeners were used in validation. All generated test data and mailbox files were outside the source package.

**Result:** The clean extracted source passed all **29 Python tests** (including four end-to-end mail tests) and **two Node widget tests**. The Python run emitted two dependency deprecation warnings. No fixture database or mail capture was required from the development workspace.

## What was exercised

| End-to-end scenario | Evidence |
|---|---|
| Receive at an alias | A real smtplib client sends MIME over IPv4 loopback to the standalone SMTP receiver subprocess. A non-hosted envelope recipient receives 550. A known alias receives the message, even though its display To header is different. Sending the same bytes twice produces one item. |
| Read mail safely | Authenticated HTTP routes return the expected text from an HTML-only part, search result and attachment bytes. Raw mail and parts are downloaded as attachments; the API does not render them as HTML. |
| Isolate projects | Two founders each have a project with its own domain and mailbox. One project's HTTP compose request is processed by the standalone worker and accepted by the other project's loopback SMTP inbox. Neither founder can open the other's delivery status or message route. The sender sees its Sent copy, not a copy in its Inbox. This test uses real HTTP and SMTP sockets. |
| Queue once, send locally | A duplicate request returns the same queue ID; reused keys for changed content are rejected. The local worker drains twice; only one copy is received. An email's Bcc recipients do not appear in its MIME headers. The offline capture transport creates an .eml rather than making a remote connection. |
| Threads, folders and drafts | A changed-subject reply retains standard reply headers and joins the correct thread. Drafts are saved/edited, queued or cancelled. Read/star flags and folder moves persist after an app restart. Retrying a move to Trash does not purge; explicit purge requires consent and a trashed message. |
| Email to support ticket | The founder files a received email into Billing. A retry returns the same ticket, the expected text appears, and the other founder cannot read it. Filing copies the body into the support desk; purging the email does not purge that separate ticket. |
| Preserve the support desk | The original Python/MCP tests and the two Node widget-permissions tests were run. The existing dashboard controller smoke passed using a JavaScript DOM shim against a real loopback FastAPI server and a disposable database. This is not a full browser UI test. |

The four high-level scenarios in `tests/test_mail_integration.py` use normal founder sessions, public application routes and CLI processes. The separate store, ingress and worker test modules cover narrower invariants and failure paths.

## Repeat locally

From the extracted project root, in an isolated Python 3.12 environment with the dependencies installed:

~~~sh
python -m pytest -q
node --test tests/embed-permissions.test.cjs
~~~

For a human-readable loop with the local services, run [the mail walkthrough](../mail/MAIL_BACKEND.md#run-the-complete-loop). HTTP 202 means **queued**, not delivered. A terminal worker result of **sent** means accepted by the selected **local** capture/SMTP transport, not by an Internet mailbox.

## Verification limits

- Tested with Python 3.12.16, FastAPI 0.141.1, MCP 1.29.0, Uvicorn 0.52.1 and HTTPX 0.28.1. The original pinned MCP 1.30.0 and Uvicorn 0.58.0 were not available together in the local package cache. A fresh install of those exact pins was not independently verified, and no dependencies were fetched for this QA pass.
- No deployment, third-party client test, live DNS/relay, concurrency benchmark, long-term delivery or spam evaluation, disaster recovery drill or all-data erasure audit was part of this test. Before accepting real customer mail, use the release gates in [MAIL_BACKEND.md](../mail/MAIL_BACKEND.md#what-remains-before-a-real-mail-service).
