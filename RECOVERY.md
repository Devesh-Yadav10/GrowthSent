# GrowthSent local storage recovery

Applies to the **connected Python workspace only** on a private local Linux/POSIX disk with working SQLite locks and POSIX flock. Not a backup of the hosted Sites/D1 demo, another deployment, an arbitrary legacy single-inbox server, or a public email provider.

## Start or adopt a workspace

For a **new** installation, use an empty directory; never use init as a repair tool:

~~~sh
python -m growthsent_workspace.recovery init ./workspace-data
python -m growthsent_workspace.main --data ./workspace-data add-founder founder@example.test
python -m growthsent_workspace.main --data ./workspace-data serve
~~~

Runtime opens use SQLite existing-file mode. Each managed database is labeled with a workspace ID, kind, schema version and, for support, catalog project ID. Creating a project provisions its own database before committing the catalog enrollment. A missing, swapped or uninitialized database cannot become a new empty mailbox. After startup, GET /healthz checks every cataloged store and returns 503 on missing/wrong identity. Missing main stores can instead prevent startup; monitor both listener availability and readiness. Health is not a full integrity scan. An interrupted project creation may leave an orphan database and fail readiness: inspect the last good backup, do not silently adopt or delete the orphan.

For **the older, unstamped review-bundle format**, stop the workspace, standalone support server, SMTP receiver, every worker, operator scripts and any other writers. Keep an independent copy of the complete old tree. Then copy-migrate into a **new, nonexistent** directory:

~~~sh
python -m growthsent_workspace.recovery migrate-legacy ./old-data ./new-data --offline
python -m growthsent_workspace.recovery check ./new-data
~~~

The source is not rewritten. All cataloged projects must already have complete physical stores: an old lazy project that never received a ticket is indistinguishable from a deleted database. The command **refuses to guess**. Recover from known backups or establish a separate, explicit operator repair with evidence. Legacy files have no project/workspace identity; verify old ownership, filenames and known ticket/message samples before trusting those associations. No cross-version downgrade or arbitrary schema repair is provided.

## Backup, verify and practice restoring

Use absolute paths or the same working directory throughout, with the destination outside the source on a secure volume the operator controls. A new backup/restore directory must **not already exist**. Stop ingress and writers as above before backup. Do not run commands on untrusted snapshot directories.

~~~sh
umask 077
python -m growthsent_workspace.recovery backup ./workspace-data ./snapshot-01 --offline
python -m growthsent_workspace.recovery verify ./snapshot-01
python -m growthsent_workspace.recovery restore ./snapshot-01 ./restore-drill
python -m growthsent_workspace.recovery check ./restore-drill
python -m growthsent_workspace.main --data ./restore-drill serve --port 8019
~~~

- The service CLIs and HTTP ASGI lifespan take a shared workspace lease; offline operations require the exclusive one. Backup/legacy import also take SQLite write-reservation locks across the catalog and listed mail/support stores and use SQLite's backup API so WAL commits are included. Operator scripts, direct SQL, external spool writers and an ASGI host with lifespan disabled **must be stopped by the operator**. An incomplete spool capture or unknown project file is not silently skipped.
- Captures catalog/accounts, support threads, mail/raw bytes/attachments, queue records and completed private local mail-spool captures. Verification checks the catalog's physical project inventory, store identities and schema, SQLite integrity/foreign keys, mail-to-project references, exact-file manifest and SHA-256 checksums. Checksums detect accidental corruption; they do not authenticate a hostile backup. Root operator control and a trusted backup location are essential. The snapshot contains private content and credentials/hashes: use encrypted storage, restricted access and a separately protected/off-machine copy. Do not share an operational snapshot as a code review bundle.
- Restore verifies before copying, then checks copied bytes. It makes a separate tree, never overwrites a live one and never starts a process. Founder sessions, installer grants, visitor return/handoff credentials are invalidated in the recovered copy; threads and idempotency receipts remain. Sign in again; reauthorize new visitor/install access where appropriate. Outbound dispatch starts **paused** after either restore or legacy import. It cannot be resumed merely by restarting the worker.
- For a drill, leave dispatch paused. Confirm founder sign-in, counts and known thread/mail samples for each project, two-founder access boundaries, expected captures and queue state. Check any state changes after the backup: passwords, domain ownership/verification, referential permissions, grants and sent/cancelled outcomes. A snapshot is not a source of truth for what happened after capture. Do not run the original and replacement as writers at once.
- For an intentional local cutover, inspect every queue entry against source records/transport evidence and manually cancel obsolete queued/retry jobs via the owner outbox. Do **not** resend uncertain items: accepted/uncertain/in-flight jobs require independent evidence and manual reconciliation; if this cannot be established, leave the restored workspace paused. The separate operator command below refuses if **any** queue item is not sent/cancelled/failed. It does not drain or replay anything. Create new outbound work only after reconciliation. No live SMTP delivery or cloud switch is part of this procedure.

~~~sh
# Stop the restored services first. Only after explicit operator review:
python -m growthsent_workspace.recovery enable-reviewed-dispatch ./restore-drill --after-manual-reconciliation
~~~

**Operations still required:** decide RPO/RTO from how many tickets/messages the team can afford to lose and acceptable outage; schedule offline backups, copy to encrypted off-machine storage, enforce retention and restricted restore access, and regularly time a restore drill. No scheduler, automatic retention, HA/failover, continuous archiving, disaster-proof offsite storage or measured RPO/RTO is implemented. Offline locks and full integrity scans may pause writers for a long time on larger mailboxes. Do not assume POSIX/SQLite lock semantics on network-mounted volumes.
