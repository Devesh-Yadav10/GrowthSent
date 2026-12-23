"""Owner HTTP API for the GrowthSent workspace dashboard.

All mailbox access goes through a (user, project) ownership check. Visitor
tokens, MCP provisioning credentials and browser sessions are separate.
"""

from typing import Annotated, Literal

from relaydesk.store import SourceActionConflict

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, StringConstraints

from relaydesk import operations as op
from relaydesk.owner import OwnerReply, Space, Status, StatusUpdate
from .catalog import SESSION_SECONDS

PREFIX = "/api/workspace"
COOKIE = "growthsent_session"
DEFAULT_ORIGIN = "http://127.0.0.1:3000"
NO_STORE = {"Cache-Control": "no-store"}


class OwnerRoute(APIRoute):
    """Refuse cross-origin or form writes before parsing a request body."""

    def get_route_handler(self):
        handle = super().get_route_handler()

        async def protected(request: Request):
            if request.method in {"POST", "PATCH", "PUT", "DELETE"}:
                origins = request.headers.getlist("origin")
                if (origins and origins != [request.app.state.base_origin]) or (
                    "cross-site" in request.headers.getlist("sec-fetch-site")
                ):
                    raise HTTPException(403, "This action requires the dashboard origin", headers=NO_STORE)
                types = request.headers.getlist("content-type")
                if len(types) != 1 or types[0].split(";", 1)[0].strip().lower() != "application/json":
                    raise HTTPException(415, "Send an application/json body", headers=NO_STORE)

            try:
                result = await handle(request)
            except RequestValidationError:
                # FastAPI's default errors echo invalid inputs, including passwords.
                raise HTTPException(422, "Invalid request fields", headers=NO_STORE) from None
            except HTTPException as exc:
                exc.headers = {**(exc.headers or {}), **NO_STORE}
                raise
            result.headers.update(NO_STORE)
            return result

        return protected


router = APIRouter(prefix=PREFIX, tags=["Workspace"], route_class=OwnerRoute)


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Fields):
    email: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=254)]
    password: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=1024)]


class ProjectInput(Fields):
    name: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=80)]
    origin: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=300)] | None = None


def current_user(request: Request):
    if request.app.state.clerk_auth is not None:
        return request.app.state.clerk_auth.user(request)
    token = request.cookies.get(COOKIE)
    user = request.app.state.catalog.session_user(token) if token and len(token) <= 512 else None
    if user is None:
        raise HTTPException(401, "Sign in to your workspace")
    return user


def project_for_owner(project_id: str, request: Request, user: dict = Depends(current_user)):
    catalog = request.app.state.catalog
    project = catalog.get_project(user["id"], project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    return project


def owner_store(request: Request, project: dict = Depends(project_for_owner)):
    return request.app.state.catalog.thread_store(project["id"])


def required_thread(value):
    if value is None:
        raise HTTPException(404, "Conversation not found")
    return value


@router.get("/auth-config")
def auth_config(request: Request):
    auth = request.app.state.clerk_auth
    if auth is None:
        return {"mode": "local"}
    if auth.publishable_key:
        return {"mode":"clerk","publishable_key":auth.publishable_key,"frontend_api":auth.issuer}
    return {"mode":"clerk"}


@router.post("/login")
def login(payload: Login, request: Request, response: Response):
    if request.app.state.clerk_auth is not None:
        raise HTTPException(403, "Sign in using the configured Clerk client.")
    if not request.app.state.login_limit.allow(request.client.host if request.client else "unknown-peer"):
        raise HTTPException(429, "Too many sign-in attempts. Try again later.")
    catalog = request.app.state.catalog
    result = catalog.login(payload.email, payload.password)
    if result is None:
        raise HTTPException(401, "Incorrect email or password")
    old = request.cookies.get(COOKIE)
    if old and len(old) <= 512 and old != result["token"]:
        catalog.logout(old)
    response.set_cookie(
        key=COOKIE, value=result["token"], path=PREFIX, secure=request.app.state.secure_cookie,
        httponly=True, samesite="strict", max_age=SESSION_SECONDS,
    )
    return {"user": result["user"]}


@router.get("/me")
def me(request: Request, user: dict = Depends(current_user)):
    return {"user": user, "capabilities": {"mail": request.app.state.mail_enabled, "search": request.app.state.search_mode, "aws_setup": request.app.state.aws_free is not None}}


@router.post("/logout")
def logout(payload: Fields, request: Request, response: Response):
    if request.app.state.clerk_auth is not None:
        raise HTTPException(409, "Use Clerk sign-out to end the founder session.")
    token = request.cookies.get(COOKIE)
    if token and len(token) <= 512:
        request.app.state.catalog.logout(token)
    response.delete_cookie(COOKIE, path=PREFIX, secure=request.app.state.secure_cookie,
                           httponly=True, samesite="strict")
    return {"ok": True}


@router.get("/projects")
def projects(request: Request, user: dict = Depends(current_user)):
    return {"projects": request.app.state.catalog.list_projects(user["id"])}


def _project_error(exc):
    if str(exc) == "A project with that name already exists.":
        return HTTPException(409, "A project with that name already exists.")
    return HTTPException(422, "Use a printable project name and an HTTPS origin without a path, or HTTP on localhost.")


@router.post("/projects", status_code=201)
def create_project(payload: ProjectInput, request: Request, user: dict = Depends(current_user)):
    try:
        project = request.app.state.catalog.create_project(
            user["id"], payload.name, payload.origin or DEFAULT_ORIGIN,
        )
    except ValueError as exc:
        raise _project_error(exc) from None
    return {"project": project}


@router.patch("/projects/{project_id}")
def update_project(payload: ProjectInput, request: Request, user: dict = Depends(current_user),
                   previous: dict = Depends(project_for_owner)):
    try:
        project = request.app.state.catalog.update_project(
            user["id"], previous["id"], payload.name, payload.origin or previous["origin"],
        )
    except ValueError as exc:
        raise _project_error(exc) from None
    if project is None:
        raise HTTPException(404, "Project not found")
    return {"project": project}


@router.get("/projects/{project_id}/threads")
def threads(
    store=Depends(owner_store), space: Space | None = None, status: Status | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=2147483647)] = 0,
):
    return {"threads": store.list_threads(space=space, status=status, query=q.strip() if q else None,
                                          limit=limit, offset=offset)}


@router.get("/projects/{project_id}/threads/{thread_id}")
def read_thread(thread_id: str, store=Depends(owner_store)):
    return required_thread(store.get_thread(thread_id))


@router.post("/projects/{project_id}/threads/{thread_id}/replies", status_code=201)
def reply(thread_id: str, payload: OwnerReply, request: Request, store=Depends(owner_store)):
    try:
        thread = store.add_message(thread_id, "owner", payload.body, operation_key=op.operation_key(request))
    except SourceActionConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        if str(exc) != "closed":
            raise
        raise HTTPException(409, "Reopen the conversation before replying") from None
    return required_thread(thread)


@router.post("/projects/{project_id}/threads/{thread_id}/notes", status_code=201)
def internal_note(thread_id: str, payload: OwnerReply, request: Request, store=Depends(owner_store)):
    try:
        thread = store.add_message(thread_id, "owner", payload.body, internal_note=True, operation_key=op.operation_key(request))
    except SourceActionConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        if str(exc) != "closed":
            raise
        raise HTTPException(409, "Reopen the conversation before adding a note") from None
    return required_thread(thread)


@router.post("/projects/{project_id}/threads/{thread_id}/private-notes", status_code=201)
def widget_private_note(thread_id: str, payload: OwnerReply, request: Request, store=Depends(owner_store)):
    try:
        return required_thread(store.add_private_note(thread_id, payload.body, operation_key=op.operation_key(request)))
    except SourceActionConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except ValueError as exc:
        if str(exc) != "closed":
            raise
        raise HTTPException(409, "Reopen the conversation before adding a note") from None


class SpaceUpdate(Fields):
    space: Space


@router.patch("/projects/{project_id}/threads/{thread_id}")
def update_thread(thread_id: str, payload: StatusUpdate | SpaceUpdate, store=Depends(owner_store)):
    if isinstance(payload, StatusUpdate):
        return required_thread(store.set_status(thread_id, payload.status))
    try:
        return required_thread(store.set_space(thread_id, payload.space))
    except SourceActionConflict as exc:
        raise HTTPException(409, str(exc)) from None

@router.post("/projects/{project_id}/threads/{thread_id}/revoke-access")
def revoke_guest_access(thread_id: str, payload: Fields, store=Depends(owner_store)):
    return required_thread(op.revoke(store, thread_id))

class InstallPlan(Fields):
    mode: Literal["overlay", "overlay_and_page"]
    fingerprint: Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$", min_length=64, max_length=64)]

class InstallCheck(InstallPlan):
    app_origin: Annotated[str, StringConstraints(max_length=300)]
    support_origin: Annotated[str, StringConstraints(max_length=300)] | None = None

@router.post("/projects/{project_id}/install-approvals", status_code=201)
def approve_install(payload: InstallPlan, request: Request, project=Depends(project_for_owner), user=Depends(current_user)):
    raw = request.app.state.catalog.issue_install_grant(user["id"], project["id"], payload.mode, payload.fingerprint)
    if not raw: raise HTTPException(409, "The selected presentation is unavailable")
    return {"grant":raw, "expires_in":600}

@router.post("/install-check/{project_id}")
def check_install(project_id: str, payload: InstallCheck, request: Request):
    from relaydesk.security import bearer_value
    credentials = request.headers.getlist("authorization")
    raw = bearer_value(credentials[0]) if len(credentials)==1 else None
    if not request.app.state.catalog.consume_install_grant(project_id, raw, payload.model_dump()):
        raise HTTPException(403, "Obtain a fresh owner approval for the exact plan")
    return {"approved":True}
