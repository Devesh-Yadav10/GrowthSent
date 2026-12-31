"""Owner-only mailbox organization and compose preferences; no dispatch."""
from __future__ import annotations
from contextlib import contextmanager
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import Field, StrictBool, StringConstraints

from .api import Fields, OwnerRoute, PREFIX, project_for_owner
from .mail_api import Address, mail_errors
from .mail_productivity import ProductivityStore, CollectionLimit, IMPORT_ROWS, contact_rows

router = APIRouter(prefix=f"{PREFIX}/projects/{{project_id}}/mail/tools",
                   tags=["Private mail productivity"], route_class=OwnerRoute)
ID = Annotated[str, StringConstraints(strict=True, pattern=r"^[a-f0-9]{32}$")]


class Contact(Fields):
    name: Annotated[str, StringConstraints(min_length=1, max_length=120)]
    email: Address


class ContactCSV(Fields):
    text: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=65536)]


class ContactImport(Fields):
    confirm: StrictBool
    contacts: Annotated[list[Contact], Field(min_length=1, max_length=IMPORT_ROWS)]


class Sender(Fields):
    address: Address


class Signature(Sender):
    text: Annotated[str, StringConstraints(max_length=4000)]


class Template(Fields):
    name: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    subject: Annotated[str, StringConstraints(max_length=512)] = ""
    body: Annotated[str, StringConstraints(max_length=16000)] = ""


class Label(Fields):
    name: Annotated[str, StringConstraints(min_length=1, max_length=48)]


class Bulk(Fields):
    ids: Annotated[list[ID], Field(min_length=1, max_length=100)]
    action: Literal["read","unread","star","unstar","archive","trash","inbox","add_label","remove_label"]
    label_id: ID | None = None


def ctx(request: Request, project=Depends(project_for_owner)):
    if not getattr(request.app.state, "mail_enabled", False):
        raise HTTPException(503, "Mail is unavailable.")
    return request.app.state.mail_tools, project["id"]


@contextmanager
def errors():
    with mail_errors():
        try:
            yield
        except CollectionLimit:
            raise HTTPException(409, "This project has reached the limit for that item type.") from None


def save(context, kind, fields, identifier=None):
    tools, pid = context
    with errors():
        return {kind[:-1]: tools.save(pid, kind, fields.model_dump(), identifier)}


def remove(context, kind, identifier):
    tools, pid = context
    with errors():
        return tools.delete(pid, kind, identifier)


def listing(context, kind, query=""):
    tools, pid = context
    with errors():
        return {kind:tools.items(pid, kind, query)}


@router.get("/contacts")
def contacts(q: Annotated[str, Query(max_length=160)] = "", context=Depends(ctx)):
    return listing(context, "contacts", q)


@router.post("/contacts", status_code=201)
def add_contact(body:Contact, context=Depends(ctx)):
    return save(context, "contacts", body)


@router.post("/contacts/preview")
def preview_contacts(body: ContactCSV, context=Depends(ctx)):
    tools, pid = context
    try:
        rows = contact_rows(body.text)
    except ValueError:
        raise HTTPException(422, "Use a valid UTF-8 CSV with name,email headers and 1–100 rows (64 KiB maximum).") from None
    with errors():
        return tools.import_contacts(pid, rows)


@router.post("/contacts/import")
def import_contacts(body: ContactImport, context=Depends(ctx)):
    if not body.confirm:
        raise HTTPException(422, "Confirm the contact import first.")
    tools, pid = context
    with errors():
        return tools.import_contacts(pid, [item.model_dump() for item in body.contacts], confirm=True)


@router.put("/contacts/{identifier}")
def edit_contact(identifier:ID, body:Contact, context=Depends(ctx)):
    return save(context, "contacts", body, identifier)


@router.delete("/contacts/{identifier}")
def delete_contact(identifier:ID, context=Depends(ctx)):
    return remove(context, "contacts", identifier)


@router.get("/signatures")
def signatures(context=Depends(ctx)):
    return listing(context, "signatures")


@router.put("/signatures")
def set_signature(body:Signature, context=Depends(ctx)):
    return save(context, "signatures", body)


@router.delete("/signatures")
def delete_signature(body:Sender, context=Depends(ctx)):
    return remove(context, "signatures", body.address)


@router.get("/templates")
def templates(context=Depends(ctx)):
    return listing(context, "templates")


@router.post("/templates", status_code=201)
def add_template(body:Template, context=Depends(ctx)):
    return save(context, "templates", body)


@router.put("/templates/{identifier}")
def edit_template(identifier:ID, body:Template, context=Depends(ctx)):
    return save(context, "templates", body, identifier)


@router.delete("/templates/{identifier}")
def delete_template(identifier:ID, context=Depends(ctx)):
    return remove(context, "templates", identifier)


@router.get("/labels")
def labels(context=Depends(ctx)):
    return listing(context, "labels")


@router.post("/labels", status_code=201)
def add_label(body:Label, context=Depends(ctx)):
    return save(context, "labels", body)


@router.put("/labels/{identifier}")
def edit_label(identifier:ID, body:Label, context=Depends(ctx)):
    return save(context, "labels", body, identifier)


@router.delete("/labels/{identifier}")
def delete_label(identifier:ID, context=Depends(ctx)):
    return remove(context, "labels", identifier)


@router.get("/labels/{identifier}/messages")
def labelled_messages(identifier:ID, limit:Annotated[int, Query(ge=1,le=100)]=50,
                      offset:Annotated[int, Query(ge=0,le=100000)]=0, context=Depends(ctx)):
    tools, pid = context
    with errors():
        return {"messages":tools.label_messages(pid, identifier, limit, offset)}


@router.post("/bulk")
def apply_bulk(body:Bulk, context=Depends(ctx)):
    tools, pid = context
    with errors():
        return tools.bulk(pid, body.ids, body.action, body.label_id)


def configure_productivity(app, mongo_storage=None):
    """Call once before mounting StaticFiles; never enable mail for a disabled backend."""
    if getattr(app.state, "mail_enabled", False) and not getattr(app.state, "mail_tools", None):
        app.state.mail_tools = ProductivityStore(app.state.mail_store, mongo_storage)
        app.include_router(router)
