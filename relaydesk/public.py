"""Visitor intake and private conversations; no account or email is required."""
from __future__ import annotations

import re
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

from . import operations as op
from .security import RateLimiter, bearer_value, make_token, token_hash

router = APIRouter(prefix="/api/requests", tags=["Visitor requests"])

Space = Literal["apps", "billing", "privacy", "bugs", "general"]
Name = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=80)]
Subject = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=160)]
Body = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=8000)]
PathHint = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=2048)]

# A URL can contain IDs or secrets even before the '?'. Keep known page labels
# for routing context, never arbitrary path segments. The source is never fetched.
_PAGE_LABELS = frozenset("""
    app apps account dashboard projects settings profile billing pricing payment
    payments subscription subscriptions invoice invoices checkout privacy legal
    terms security bugs bug reports support help contact careers jobs apply founder
    general feedback docs products integrations features home about faq plans
""".split())


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    @field_validator("*", mode="before")
    @classmethod
    def printable_text(cls, value):
        if isinstance(value, str) and any(
            (ord(ch) < 32 and ch not in "\n\r\t") or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF
            for ch in value
        ):
            raise ValueError("invalid text character")
        return value


class CreateRequest(Payload):
    space: Space
    name: Name
    subject: Subject
    body: Body
    source_path: PathHint | None = None

    @field_validator("source_path")
    @classmethod
    def minimize_path(cls, value: str | None) -> str | None:
        if value is None:
            return None
        path = re.split(r"[?#]", value, maxsplit=1)[0]
        if (not path.startswith("/") or "//" in path or "\\" in path
                or any(ord(c) < 32 or ord(c) == 127 for c in path)):
            raise ValueError("use only a local page path beginning with /")
        parts = [segment for segment in path.split("/") if segment]
        if any(x in {".", ".."} for x in parts):
            raise ValueError("path traversal is not a page path")
        return "/" + "/".join(p if p in _PAGE_LABELS else ":page" for p in parts[:8])


class VisitorReply(Payload):
    body: Body


def _limited(request: Request, limiter: RateLimiter) -> None:
    peer = request.client.host if request.client else "unknown"
    if not limiter.allow(peer):
        raise HTTPException(status_code=429, detail="Too many requests. Try again later.")


def _audience(request):
    fn = getattr(request.app.state, "guest_audience", None)
    return fn() if fn else ""


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="Request not found")


def _visitor_digest(request: Request) -> str:
    raw = bearer_value(request.headers.get("authorization"))
    if not raw:
        raise _not_found()
    return token_hash(raw)


@router.post("", status_code=201)
def create_request(payload: CreateRequest, request: Request):
    _limited(request, request.app.state.public_limit)
    key = op.operation_key(request)
    raw = op.intake_credential(request, key)
    thread = request.app.state.store.create_thread(
        payload.space, payload.subject, payload.name, payload.body,
        payload.source_path, token_hash(raw), operation_key=key, audience=_audience(request),
    )
    if thread is None: raise _not_found()
    return {"thread": thread, "access_token": raw, "access_ttl_max_seconds": op.GUEST_TTL}


@router.get("/{thread_id}")
def read_request(thread_id: str, request: Request):
    _limited(request, request.app.state.visitor_limit)
    thread = request.app.state.store.get_thread(thread_id, _visitor_digest(request), audience=_audience(request))
    if thread is None:
        raise _not_found()
    return thread


@router.post("/{thread_id}/replies", status_code=201)
def reply_to_request(thread_id: str, payload: VisitorReply, request: Request):
    _limited(request, request.app.state.public_limit)
    digest = _visitor_digest(request)
    try:
        thread = request.app.state.store.add_message(thread_id, "visitor", payload.body, digest, operation_key=op.operation_key(request), audience=_audience(request))
    except ValueError as exc:
        if str(exc) != "closed":
            raise
        raise HTTPException(status_code=409, detail="Request is closed") from None
    if thread is None:
        raise _not_found()
    return thread
