# GrowthSent Atlas Search
The existing Mail and Support Desk search inputs use the same authorized HTTP
routes. Mongo mode can now use MongoDB Search rather than substring matching.
The SQLite and local Mongo development modes retain their previous behavior.
No AWS, DNS, transport or hosted/demo changes are involved.

## What the feature does
- Mail: fuzzy word matching with one edit and bounded expansion, boosted
  subject/sender matches, short subject/sender prefixes, and BM25 relevance; searches subject, sender, To/CC,
  plain body and attachment **file names** (not file contents). Advanced
  sender/subject fields search words and short prefixes, not arbitrary substrings. Dates, mailbox,
  folders and attachment presence still apply. Unfiltered browsing is newest
  first; search is ranked with timestamp/ID tie-breakers.
- Support: searches subject, visitor name (including short prefixes) and all message bodies, including
  owner notes in owner-only views; merges duplicate thread hits, uses the
  highest search hit score, and re-checks current project, space and status.
- Project isolation: mandatory exact project token in every Search pipeline
  and current-document scope checks, including the support join. Only the
  existing authenticated founder routes can reach these functions. Search
  results use the same response projection; no raw blobs, BCC, tokens, guest
  metadata or passwords are indexed. Attachment contents are not indexed.
- Readiness checks require READY/queryable indexes and expected explicit
  mappings. Atlas-mode errors produce a 503 rather than a misleading empty list
  or a slow unbounded regex scan. Normal browsing still works. The positive
  readiness cache lasts 30 seconds. Atlas Search is eventually consistent:
  new or changed mail may take a short time to appear; pagination can shift
  when mail or index state changes. Search has a 5s server-side timeout and
  10,000 offset ceiling (refine the query for deep searches).

## Deployment (manual, separate from code installation)
1. Connect to the dedicated GrowthSent database with a network-enabled runtime.
   Verify the database inventory. Do not drop or adopt unrelated collections automatically. The existing init command refuses a nonempty
   database; review the setup with the operator before initializing an empty,
   dedicated application database or performing an explicit safe migration.
2. Review the three versioned definitions in [ATLAS_SEARCH_INDEXES.json](../../ATLAS_SEARCH_INDEXES.json):
   `growthsent_mail_v1` (mail_items), `growthsent_threads_v1` (threads),
   `growthsent_support_messages_v1` (messages). Print the same definitions
   offline with `python -m growthsent_workspace.mongo_main search-plan`.
   These indexes share the existing cluster's resources; review capacity
   before enabling them. No dedicated search nodes are requested.
3. With explicitly authorized index-management permissions, run
   `python -m growthsent_workspace.mongo_main create-search-indexes --confirm`
   or create the three named Search indexes in Atlas UI using the definitions.
   This command requires the initialized application database and never
   overwrites existing definitions, creates collections, or deletes indexes.
   Keep administrator credentials separate from the application login.
4. Run `python -m growthsent_workspace.mongo_main search-status`. All three
   must report READY, matches=true, queryable=true. Index management is not
   performed during startup. Configure `GROWTHSENT_SEARCH_MODE=atlas` in the
   Mongo runtime and restart it. It is intentionally opt-in; "local" is the
   default to keep offline development and an unprovisioned database usable.
5. Verify using disposable synthetic data on the selected Atlas deployment:
   "inovice" finds Invoice, a subject match outranks a weak body match, a
   filename finds its owning message, only the requested mailbox/date/folder
   matches, old/future dates behave correctly, and another project cannot
   access any search endpoint or results. Check support body-only matches,
   duplicates and closed status. Test index-not-ready states and measure
   latency. Never seed real customer mail for tests.

## Verification scope
The test suite checks the actual HTTP routes, query construction, scope
filters on both source/current documents, search-index readiness, response
projection, bounded fuzzy parameters, and errors using a mock database/search
response. This does not prove real Atlas relevance, index availability,
performance or eventual-consistency timing. Existing local tests exercise
the non-Atlas-search path. The live cluster was inspected read-only; no
index, DB, collection, or data was created or changed. No deploy was made.

Official MongoDB references:
- https://www.mongodb.com/docs/search/query/operators-collectors/text/
- https://www.mongodb.com/docs/search/query/operators-collectors/equals/
- https://www.mongodb.com/docs/manual/reference/operator/aggregation/unionwith/
- https://www.mongodb.com/docs/manual/reference/command/createsearchindexes/
