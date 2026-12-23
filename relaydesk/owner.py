"""Authenticated support inbox for the founder of one workspace."""

from typing import Annotated, Literal

from relaydesk.store import SourceActionConflict

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, StringConstraints

from . import operations as op
from .security import bearer_value, secure_equal

Space = Literal["apps", "billing", "privacy", "bugs", "general"]
Status = Literal["open", "closed"]
Body = Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=8000)]


class OwnerReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    body: Body


class StatusUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    status: Status


def require_owner(request: Request) -> None:
    # Reject ambiguous credentials; neither cookies nor query parameters grant access.
    values = request.headers.getlist("authorization")
    token = bearer_value(values[0]) if len(values) == 1 else None
    if not token or not secure_equal(token, request.app.state.owner_token):
        raise HTTPException(401, "Owner credentials required", headers={"WWW-Authenticate": "Bearer"})


router = APIRouter(prefix="/api/owner", tags=["Owner inbox"], dependencies=[Depends(require_owner)])


def _detail(thread):
    if thread is None:
        raise HTTPException(404, "Request not found")
    return thread


@router.get("/threads")
def list_threads(
    request: Request,
    space: Space | None = None,
    status: Status | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=2_147_483_647)] = 0,
):
    """List newest conversations first; return metadata without private token digests."""
    return {"threads": request.app.state.store.list_threads(
        space=space, status=status, query=q.strip() if q else None, limit=limit, offset=offset
    )}


@router.get("/threads/{thread_id}")
def read_thread(thread_id: str, request: Request):
    return _detail(request.app.state.store.get_thread(thread_id))


@router.post("/threads/{thread_id}/replies", status_code=201)
def reply(thread_id: str, payload: OwnerReply, request: Request):
    try:
        thread = request.app.state.store.add_message(thread_id, "owner", payload.body, operation_key=op.operation_key(request))
    except SourceActionConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        if str(exc) != "closed":
            raise
        raise HTTPException(409, "Request is closed") from None
    return _detail(thread)


@router.post("/threads/{thread_id}/notes", status_code=201)
def internal_note(thread_id: str, payload: OwnerReply, request: Request):
    try:
        thread = request.app.state.store.add_message(thread_id, "owner", payload.body, internal_note=True, operation_key=op.operation_key(request))
    except SourceActionConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        if str(exc) != "closed":
            raise
        raise HTTPException(409, "Request is closed") from None
    return _detail(thread)


@router.patch("/threads/{thread_id}")
def change_status(thread_id: str, payload: StatusUpdate, request: Request):
    return _detail(request.app.state.store.set_status(thread_id, payload.status))

@router.post("/threads/{thread_id}/revoke-access")
def revoke_access(thread_id: str, request: Request):
    return _detail(op.revoke(request.app.state.store, thread_id))
