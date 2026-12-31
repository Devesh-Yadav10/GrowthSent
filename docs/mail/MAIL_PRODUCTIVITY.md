# Project mailbox productivity

Each project has its own contacts, reusable templates, sender-specific plain-text signatures and labels. Contacts neither invite nor message anyone. Templates and signatures are editable compose helpers, not automatic server-side body rewrites. A saved signature is not a sending credential. Creating or changing it requires an actively routed mailbox or alias in that project. Outbound authorization remains a separate decision at send/dispatch time.

Settings are durable in the selected mail backend: SQLite mail schema or the native Mongo settings and membership collections. There is no in-memory or SQLite fallback for Mongo. No platform integrations, domains, mail receivers, workers or external test accounts are required by these endpoints. Labels are multi-valued saved views; they do not move or duplicate a message. Adding a label twice is idempotent. Deleting a label removes only its assignments, never messages.

## HTTP contract

The prefix is `/api/workspace/projects/{project_id}/mail/tools`. All operations require an authenticated owner session. A session on another project does not authorize access. Mutations require JSON content type and same-origin dashboard semantics; explicitly send JSON `{}` on deletes without fields. GET returns plural arrays; save returns a singular object; delete returns `{}`. Bodies below are JSON.

| Path | Method(s) | Input / behavior |
|---|---|---|
| /contacts | GET, POST | Search with optional literal case-insensitive `?q=`; add `{name,email}`. |
| /contacts/preview | POST | Send `{"text":"name,email\nLee,lee@example.test"}` (UTF-8, up to 64 KiB and 100 data rows). Returns ordered `rows` marked `ready`, `invalid`, `duplicate` or `limit` without saving. |
| /contacts/import | POST | Send `{"confirm":true,"contacts":[{"name":"Lee","email":"lee@example.test"}]}` for reviewed rows only. Rechecks duplicates and capacity at save time. Returns each row's outcome (`added` or a skip reason). No overwrites or mail delivery. |
| /contacts/{id} | PUT, DELETE | Replace name/email or remove. |
| /signatures | GET, PUT, DELETE | List, upsert `{address,text}`, or delete `{address}`. |
| /templates | GET, POST | List or add `{name,subject,body}`. |
| /templates/{id} | PUT, DELETE | Replace or remove. |
| /labels | GET, POST | List or add `{name}`. |
| /labels/{id} | PUT, DELETE | Rename `{name}` or remove. |
| /labels/{id}/messages | GET | List native message summaries, newest label assignment first; limit 1–100 (default 50), offset 0–100000. May include Trash until purged. |
| /bulk | POST | `{ids:[...],action,label_id?}`; actions: read, unread, star, unstar, archive, trash, inbox, add_label, remove_label. |

Bulk accepts up to 100 IDs, de-duplicates in input order, and returns `{updated:[...],failed:[{id,reason}]}`. A valid no-op counts as updated. A missing or inaccessible message is `not_found`; a direction-incompatible folder move is `invalid_move`. Invalid/missing labels reject the request. Flag and folder updates are per-item operations, not an all-or-nothing promise. There is no bulk permanent deletion or bulk send.

**Project limits**: 1,000 contacts, 40 signatures, 64 templates and 50 labels. Names: contacts 120 chars; templates 80; labels 48. Addresses 254; signature body 4,000; template subject 512 and text 16,000 chars. No rich HTML. The UI should render user text as text, not HTML.

## Installation, upgrade and local tests

- Fresh SQLite setup includes both productivity tables and indexes. For an older managed workspace, back up with the old release first and stop its services. With the new release: `python -m growthsent_workspace.mail_productivity --data /path/to/workspace`. This additive, re-runnable migration requires the correct existing workspace identity and exclusive lease. No missing databases are recreated by request handlers. Other workstreams' schema migrations may also be required. Restore old-format snapshots with their original release before migrating; take a new backup afterward.
- For native Mongo mail, use the mail schema's explicit initialization/upgrade procedure before enabling mail. Dedicated collections: `mail_tools_settings` (one size-bounded project settings record) and `mail_tools_labels` (unique project, label, message). Membership updates coordinate with the project mail revision and purge transactions. Requires a transaction-capable Mongo deployment. No records are written to a live account by these tests.
- App factory hook: `configure_productivity(app, mongo_storage=mongo_storage)` once after mail store selection and before the static mount; it does not expose a disabled mail backend.
- `python -m pytest -q tests/test_mail_productivity.py`: SQLite authenticated FastAPI paths including two-project isolation, stored CRUD, duplicate/invalid values, guarded aliases, bulk behavior, pagination/purge, recovery and additive schema migration. The separate Mongo test uses sequential mongomock and does **not** establish real replica-set/concurrency behavior. These Python endpoints are distinct from the HTTP-simulated Sites demo.
