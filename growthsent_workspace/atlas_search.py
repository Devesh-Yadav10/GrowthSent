"""Atlas Search v1: explicit indexes, scoped ranked queries, no cloud writes on startup."""
from __future__ import annotations

from copy import deepcopy
from time import monotonic
from pymongo.errors import PyMongoError
from pymongo.operations import SearchIndexModel

from .storage import StorageUnavailable

MAIL_INDEX = "growthsent_mail_v1"
THREAD_INDEX = "growthsent_threads_v1"
BODY_INDEX = "growthsent_support_messages_v1"
TIMEOUT_MS = 5000
MAX_OFFSET = 10000  # Offset browsing is intentionally bounded; refine large searches.


class AtlasSearchUnavailable(StorageUnavailable):
    pass


def token():
    return {"type": "token", "normalizer": "none"}


def string():
    return {"type": "string", "analyzer": "lucene.standard"}


def suggestible_string():
    return [string(), {"type": "autocomplete", "analyzer": "lucene.standard",
                       "tokenization": "edgeGram", "minGrams": 2, "maxGrams": 15,
                       "foldDiacritics": True}]


def definition(fields):
    return {"mappings": {"dynamic": False, "fields": fields}}


INDEXES = {
    "mail_items": (MAIL_INDEX, definition({
        **{k: token() for k in ("project_id", "mailbox", "folder", "thread_id", "id", "created_at")},
        **{k: string() for k in ("text", "to", "cc")},
        "subject": suggestible_string(), "from_addr": suggestible_string(),
        "attachments": {"type": "document", "dynamic": False, "fields": {"filename": string()}},
    })),
    "threads": (THREAD_INDEX, definition({
        **{k: token() for k in ("project_id", "space", "status")},
        "subject": suggestible_string(), "name": suggestible_string(),
    })),
    "messages": (BODY_INDEX, definition({"project_id": token(), "body": string()})),
}


def index_plan():
    return {c: {"name": name, "type": "search", "definition": deepcopy(d)}
            for c, (name, d) in INDEXES.items()}


def _same_mapping(actual, expected):
    # Atlas may add analyzer/index defaults: check every requested setting and
    # exact field inventory, including nested document inventory.
    if isinstance(expected, list):
        return (isinstance(actual, list) and len(actual) == len(expected)
                and all(any(_same_mapping(got, spec) for got in actual) for spec in expected))
    if not isinstance(actual, dict):
        return False
    for k, v in expected.items():
        if k == "fields":
            got = actual.get(k, {})
            if not isinstance(got, dict) or set(got) != set(v):
                return False
            if not all(_same_mapping(got[field], spec) for field, spec in v.items()):
                return False
        elif actual.get(k) != v:
            return False
    return True


def inspect_indexes(db, collections=None):
    result = {}
    for c in collections or INDEXES:
        name, expected = INDEXES[c]
        matches = list(db[c].list_search_indexes(name=name, maxTimeMS=TIMEOUT_MS))
        row = next((r for r in matches if r.get("name") == name), None)
        actual = (row or {}).get("latestDefinition", {})
        # Atlas may return default-valued properties. Require exact field mapping
        # and dynamic=False; tolerate additional top-level default settings.
        same = bool(row and _same_mapping(actual.get("mappings"), expected["mappings"]))
        result[c] = {"name": name, "status": (row or {}).get("status", "MISSING"),
                     "matches": same, "queryable": bool((row or {}).get("queryable"))}
    return result


def create_missing_indexes(db):
    """Operator-only. Never replace/drop existing indexes or create collections."""
    if not set(INDEXES).issubset(db.list_collection_names()):
        raise ValueError("Initialize the GrowthSent application schema first.")
    current = inspect_indexes(db)
    if any(r["status"] != "MISSING" and not r["matches"] for r in current.values()):
        raise ValueError("Search index definition conflict; use a reviewed migration.")
    for c, r in current.items():
        if r["status"] == "MISSING":
            name, d = INDEXES[c]
            db[c].create_search_index(SearchIndexModel(name=name, definition=deepcopy(d), type="search"))
    return inspect_indexes(db)


def ensure_ready(storage, collections):
    # Missing Atlas indexes may return empty results rather than an error.
    # A short positive-only status cache bounds the overhead of readiness checks.
    cache = getattr(storage, "_search_ready_until", {})
    storage._search_ready_until = cache
    now = monotonic()
    due = [c for c in collections if cache.get(c, 0) <= now]
    if not due:
        return
    try:
        states = inspect_indexes(storage.db, due)
        if not all(r["queryable"] and r["status"] == "READY" and r["matches"] for r in states.values()):
            raise AtlasSearchUnavailable("Atlas Search indexes are not ready. Try again later.")
        for c in due:
            cache[c] = now + 30
    except PyMongoError:
        raise AtlasSearchUnavailable("Atlas Search is unavailable. Try again later.") from None


def _equals(path, value):
    return {"equals": {"path": path, "value": value}}


def _text(query, paths, *, fuzzy=False, boost=None):
    op = {"query": query, "path": paths, "matchCriteria": "all"}
    # Avoid expensive or overly broad fuzziness for tiny terms/punctuation.
    if fuzzy and len(query) >= 4 and any(ch.isalnum() for ch in query):
        op["fuzzy"] = {"maxEdits": 1, "prefixLength": 1, "maxExpansions": 32}
    if boost is not None:
        op["score"] = {"boost": {"value": boost}}
    return {"text": op}


def _autocomplete(query, paths):
    # Atlas autocomplete is intended for short prefixes; long queries use text.
    if not 2 <= len(query) <= 45 or len(query.split()) > 3 or not any(c.isalnum() for c in query):
        return []
    return [{"autocomplete": {"query": query, "path": path, "tokenOrder": "sequential",
                               "score": {"boost": {"value": 0.5}}}} for path in paths]


def _ranked_text(query, paths, priority, prefix_fields=()):
    return {"compound": {"should": [_text(query, paths, fuzzy=True),
                                     _text(query, priority, boost=4),
                                     *_autocomplete(query, prefix_fields)],
                         "minimumShouldMatch": 1}}


def _field_match(query, field):
    return {"compound": {"should": [_text(query, field, fuzzy=True),
                                     *_autocomplete(query, [field])],
                         "minimumShouldMatch": 1}}


def mail_pipeline(scope, *, q="", sender=None, subject=None, limit=50, offset=0):
    _check_offset(offset)
    filters = [_equals(k, scope[k]) for k in ("project_id", "mailbox", "folder", "thread_id")
               if k in scope]
    must = []
    if q:
        must.append(_ranked_text(q, ["subject", "from_addr", "to", "cc", "text", "attachments.filename"],
                                 ["subject", "from_addr"], ["subject", "from_addr"]))
    if sender:
        must.append(_field_match(sender, "from_addr"))
    if subject:
        must.append(_field_match(subject, "subject"))
    if not must:
        raise ValueError("Search needs a text query")
    return [
        {"$search": {"index": MAIL_INDEX, "compound": {"filter": filters, "must": must}}},
        # Re-check current document scope because Atlas indexes are eventually consistent.
        {"$match": deepcopy(scope)},
        {"$set": {"_search_score": {"$meta": "searchScore"}}},
        {"$sort": {"_search_score": -1, "created_at": -1, "id": -1}},
        {"$skip": offset}, {"$limit": limit},
        {"$project": {"text": 0, "_id": 0, "attachments": 0, "raw_size": 0, "_search_score": 0}},
    ]


def support_pipeline(scope, query, *, limit=50, offset=0):
    _check_offset(offset)
    pid = scope["project_id"]
    # Two separate source indexes: subject/name plus every message body.
    # No denormalized copy, no guest capability/credential fields indexed.
    body = [
        {"$search": {"index": BODY_INDEX, "compound": {
            "filter": [_equals("project_id", pid)], "must": [_text(query, "body", fuzzy=True)]}}},
        {"$match": {"project_id": pid}},
        {"$project": {"_id": 0, "tid": "$thread_id", "rank": {"$meta": "searchScore"}}},
    ]
    return [
        {"$search": {"index": THREAD_INDEX, "compound": {
            "filter": [_equals(k, v) for k, v in scope.items()],
            "must": [_ranked_text(query, ["subject", "name"], "subject", ["subject", "name"])]}}},
        {"$match": deepcopy(scope)},
        {"$project": {"_id": 0, "tid": "$id", "rank": {"$meta": "searchScore"}}},
        {"$unionWith": {"coll": "messages", "pipeline": body}},
        {"$group": {"_id": "$tid", "rank": {"$max": "$rank"}}},
        {"$lookup": {"from": "threads", "localField": "_id", "foreignField": "id",
                     "pipeline": [{"$match": deepcopy(scope)}], "as": "thread"}},
        {"$unwind": "$thread"},
        {"$sort": {"rank": -1, "thread.updated_at": -1, "thread.id": -1}},
        {"$skip": offset}, {"$limit": limit},
        {"$replaceWith": "$thread"},
        {"$match": deepcopy(scope)},
    ]


def _check_offset(offset):
    if not 0 <= offset <= MAX_OFFSET:
        raise ValueError("Refine search to browse fewer than 10,000 results")


def ranked_mail(storage, scope, **kwargs):
    ensure_ready(storage, ["mail_items"])
    return _aggregate(storage.db["mail_items"], mail_pipeline(scope, **kwargs))


def ranked_support(storage, scope, query, **kwargs):
    ensure_ready(storage, ["threads", "messages"])
    return _aggregate(storage.db["threads"], support_pipeline(scope, query, **kwargs))


def _aggregate(collection, pipeline):
    try:
        return list(collection.aggregate(pipeline, maxTimeMS=TIMEOUT_MS, allowDiskUse=False))
    except PyMongoError:
        raise AtlasSearchUnavailable("Atlas Search is unavailable. Try again later.") from None
