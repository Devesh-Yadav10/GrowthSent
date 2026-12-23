# Mail dashboard acceptance

The sidebar-free Projects screen still has separate **Open Support Desk** and **Open Mail** actions. All organizer records, bulk operations and composer inputs are scoped to the current project; no sample messages or accounts are embedded in dashboard assets.

## Run

From the integrated backend root, using the documented Python dependencies and Node 18+:

```sh
GROWTHSENT_TEST_PRO_MAIL=1 python tests/run-dashboard-ui.py
```

The pro flag exercises the served dashboard controller against an authenticated, disposable FastAPI server and loopback SMTP. It exercises contacts, signatures, templates, labels, a bulk action, labeled messages, advanced search, project quotas, threads, reply-all recipient handling, forwarding and project isolation in addition to the original regressions. It uses a Node DOM shim, **not a browser**.

For a rendered desktop/mobile acceptance test in an environment with Playwright and Chromium, run:

```sh
python tests/run-mail-browser.py
# Or point to an existing Chromium executable:
GROWTHSENT_CHROMIUM=/path/to/chromium python tests/run-mail-browser.py
```

The browser test creates a private temporary SQLite workspace, seeds synthetic mail, signs in through the real form, and exercises desktop and narrow mobile layouts. It does not call cloud, DNS, or SMTP providers or dispatch queued mail.

## Behavior worth checking

- Reply and Reply all stay in the selected mailbox's conversation; Reply all excludes the current mailbox, its aliases and Bcc. A forward starts a separate conversation and never copies Bcc or attachments automatically.
- Advanced search accepts a folder or all folders, sender/subject text, dates and presence of files. Label browsing is across project folders; it does not pretend to combine with folder search.
- Bulk actions affect only explicitly selected messages on the visible page. Partial results show the server's actual count; individual failures remain selected if still visible. An ambiguous request failure advises refreshing before retrying.
- Plain-text attachment preview is explicit, escaped, bounded by the API, and not an antivirus scan. Blocked attachments cannot be opened, and .eml links respect the API's raw-download decision.
- The displayed storage quota is shared **per project**. Domain ownership/DNS checks report records, not confirmed Internet delivery. The dashboard makes no claims about external delivery or a paid subscription.
