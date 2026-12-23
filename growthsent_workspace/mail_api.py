"""Project-private webmail HTTP interface.

SMTP mail never shares an auth boundary with this router. A session plus the
existing ownership predicate is required before accessing any project's mail.
"""
from __future__ import annotations

import base64
import binascii
from contextlib import contextmanager
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import Field, StrictBool, StringConstraints

from relaydesk.owner import Space
from relaydesk.store import SourceActionConflict
from .api import Fields, OwnerRoute, PREFIX, project_for_owner
from . import mail_outbound
from . import mail_content_policy as content_policy

router = APIRouter(prefix=f"{PREFIX}/projects/{{project_id}}/mail",
                   tags=["Project webmail"], route_class=OwnerRoute)
Address = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=254)]
Short = Annotated[str, StringConstraints(strict=True, min_length=1, max_length=160)]
Addresses = Annotated[list[Address], Field(max_length=50)]
Folder = Literal["inbox", "sent", "drafts", "archive", "trash", "spam"]


class Domain(Fields):
    domain: Address


class Mailbox(Fields):
    address: Address


class Alias(Mailbox):
    target: Address


class ItemFlags(Fields):
    folder: Folder | None = None
    is_read: StrictBool | None = None
    starred: StrictBool | None = None


class Attachment(Fields):
    filename: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=200)]
    content_type: Annotated[str, StringConstraints(strict=True, min_length=1, max_length=120)] = "application/octet-stream"
    data_base64: Annotated[str, StringConstraints(strict=True, max_length=1_400_000)]

    def as_part(self):
        if content_policy.blocked(self.filename, self.content_type):
            raise HTTPException(422, content_policy.BLOCK_REASON)
        try:
            data = base64.b64decode(self.data_base64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(422, "Invalid attachment encoding") from None
        return {"filename": self.filename, "content_type": self.content_type, "data": data}


class Compose(Fields):
    to: Addresses = Field(default_factory=list)
    cc: Addresses = Field(default_factory=list)
    bcc: Addresses = Field(default_factory=list)
    subject: Annotated[str, StringConstraints(strict=True, max_length=512)] = ""
    body: Annotated[str, StringConstraints(strict=True, max_length=256_000)] = ""
    attachments: Annotated[list[Attachment], Field(max_length=10)] = Field(default_factory=list)


class Send(Compose):
    from_address: Address
    idempotency_key: Short
    reply_to_id: Short | None = None


class Draft(Compose):
    mailbox: Address
    from_address: Address | None = None

    def fields(self):
        return {"from_addr": self.from_address or self.mailbox, "to": self.to, "cc": self.cc,
                "bcc": self.bcc, "subject": self.subject, "text": self.body,
                "attachments": [a.as_part() for a in self.attachments]}


def mail_context(request: Request, project: dict = Depends(project_for_owner)):
    return request.app.state.mail_store, project["id"]


@contextmanager
def mail_errors():
    # Don't echo arbitrary headers, attachment names, subject, or addresses.
    try:
        yield
    except mail_outbound.QuotaError:
        raise HTTPException(429, "Sending quota reached") from None
    except SourceActionConflict as exc:
        raise HTTPException(409, str(exc)) from None
    except mail_outbound.ConflictError:
        raise HTTPException(409, "Conflicting submission or delivery state") from None
    except KeyError:
        raise HTTPException(404, "Mail item not found") from None
    except PermissionError:
        raise HTTPException(403, "This address is not authorized for this project") from None
    except ValueError:
        raise HTTPException(422, "Invalid mail data, duplicate, or disallowed operation") from None


@router.post("/domains", status_code=201)
def add_domain(body: Domain, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"domain": store.create_domain(pid, body.domain)}


@router.get("/domains")
def domains(ctx=Depends(mail_context)):
    store, pid = ctx
    return {"domains": store.list_domains(pid)}


class DomainCheck(Fields):
    dkim_selector: Annotated[str, StringConstraints(strict=True,min_length=1,max_length=120)] | None = None


@router.post("/domains/{domain}/check")
def check_domain_dns(domain: str, body: DomainCheck, request: Request, response: Response, ctx=Depends(mail_context)):
    from .mail_dns import CheckBusy, NativeDNS, check_domain
    store,pid=ctx
    response.headers["Cache-Control"]="no-store"
    with mail_errors():
        try:
            return check_domain(store,pid,domain,body.dkim_selector,getattr(request.app.state,"mail_dns_factory",NativeDNS))
        except CheckBusy:
            raise HTTPException(429,"DNS check limit reached",headers={"Retry-After":"60"}) from None


@router.post("/mailboxes", status_code=201)
def add_mailbox(body: Mailbox, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"mailbox": store.create_mailbox(pid, body.address)}


@router.get("/mailboxes")
def mailboxes(ctx=Depends(mail_context)):
    store, pid = ctx
    return {"mailboxes": store.list_mailboxes(pid)}


@router.post("/aliases", status_code=201)
def add_alias(body: Alias, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"alias": store.create_alias(pid, body.address, body.target)}


@router.get("/aliases")
def aliases(ctx=Depends(mail_context)):
    store, pid = ctx
    return {"aliases": store.list_aliases(pid)}


@router.get("/messages")
def mailbox_messages(folder: Folder = "inbox", mailbox: Address | None = None,
                     q: Annotated[str, Query(max_length=160)] = "",
                     thread_id: Short | None = None,
                     limit: Annotated[int, Query(ge=1, le=100)] = 50,
                     offset: Annotated[int, Query(ge=0, le=2**31-1)] = 0,
                     ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"messages": store.list_messages(pid, mailbox=mailbox, folder=folder, q=q,
            limit=limit, offset=offset, thread_id=thread_id)}


@router.get("/messages/{mid}")
def get_message(mid: str, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"message": content_policy.annotate(store.get_message(pid, mid))}


def download(raw, filename):
    # No inline HTML or other active MIME. RFC 5987 encodes untrusted filenames.
    return Response(content=raw, media_type="application/octet-stream", headers={
        "Content-Disposition": "attachment; filename*=UTF-8''" + quote(filename, safe=""),
        "X-Content-Type-Options": "nosniff", "Cache-Control":"no-store",
        "Content-Security-Policy": "default-src 'none'; sandbox",
    })


@router.get("/messages/{mid}/raw")
def download_raw(mid: str, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        if not content_policy.annotate(store.get_message(pid, mid))["raw_download_allowed"]:
            raise HTTPException(403, "Raw download disabled for blocked attachments.")
        return download(store.get_raw(pid, mid), "message.eml")


@router.get("/messages/{mid}/attachments/{index}")
def download_attachment(mid: str, index: int, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        if index < 0:
            raise KeyError(index)
        a = store.get_attachment(pid, mid, index)
        if content_policy.blocked(a["filename"], a["content_type"]):
            raise HTTPException(403, content_policy.BLOCK_REASON)
        return download(a["data"], a["filename"] or "attachment")


@router.get("/messages/{mid}/attachments/{index}/preview")
def preview_attachment(mid: str, index: int, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        if index < 0:
            raise KeyError(index)
        part = store.get_attachment(pid, mid, index)
        if content_policy.blocked(part["filename"], part["content_type"]):
            raise HTTPException(403, content_policy.BLOCK_REASON)
        if part["content_type"].lower() != "text/plain":
            raise HTTPException(415, "Only UTF-8 plain text can be previewed.")
        if len(part["data"]) > content_policy.PREVIEW_BYTES:
            raise HTTPException(413, "Text preview exceeds 64 KiB.")
        try:
            text = content_policy.preview_text(part["data"])
        except ValueError:
            raise HTTPException(415, "Only UTF-8 plain text can be previewed.") from None
        # Workspace response middleware adds no-store and nosniff to this JSON response.
        return {"format": "text", "text": text}


@router.patch("/messages/{mid}")
def edit_message(mid: str, body: ItemFlags, ctx=Depends(mail_context)):
    store, pid = ctx
    if not body.model_dump(exclude_none=True):
        raise HTTPException(422, "Provide a folder or a flag to change")
    with mail_errors():
        return {"message": store.update_message(pid, mid, **body.model_dump(exclude_none=True))}


@router.delete("/messages/{mid}")
def delete_message(mid: str, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"message": store.update_message(pid, mid, folder="trash")}


@router.post("/drafts", status_code=201)
def create_draft(body: Draft, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"message": store.save_draft(pid, body.mailbox, body.fields())}


@router.put("/drafts/{mid}")
def update_draft(mid: str, body: Draft, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"message": store.save_draft(pid, body.mailbox, body.fields(), draft_id=mid)}


@router.post("/send", status_code=202)
def submit(body: Send, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        delivery = mail_outbound.submit(store, pid, from_address=body.from_address,
            to=body.to, cc=body.cc, bcc=body.bcc, subject=body.subject, body=body.body,
            attachments=[part.as_part() for part in body.attachments],
            idempotency_key=body.idempotency_key, reply_to_id=body.reply_to_id)
        return {"delivery": delivery}


@router.get("/outbox/{delivery_id}")
def delivery_status(delivery_id: str, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"delivery": mail_outbound.get_status(store, pid, delivery_id)}

class TicketInput(Fields):
    space: Space


@router.post("/messages/{mid}/ticket")
def file_support_ticket(mid: str, body: TicketInput, request: Request, ctx=Depends(mail_context)):
    """Copy a received message to a support space; repeat requests return its original ticket."""
    store, pid = ctx
    with mail_errors():
        message = store.get_message(pid, mid)
        if message.get("direction") != "inbound":
            raise ValueError("Only received mail can be filed")
        ticket, created = request.app.state.catalog.thread_store(pid).create_mail_ticket(
            mid, space=body.space, subject=(message.get("subject") or "(No subject)")[:300],
            sender=(message.get("from_addr") or "(Unknown sender)")[:254],
            body=message.get("text") or "")
        return {"thread": ticket, "created": created}

class Purge(Fields):
    confirm: Literal[True]


@router.post("/messages/{mid}/purge")
def purge_message(mid: str, body: Purge, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"result": store.purge_message(pid, mid)}


@router.get("/threads/{thread_id}")
def thread(thread_id: str, limit: Annotated[int, Query(ge=1, le=100)] = 50,
           offset: Annotated[int, Query(ge=0, le=2**31-1)] = 0, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"messages": store.thread_messages(pid, thread_id, limit=limit, offset=offset)}


class QueueDraft(Fields):
    idempotency_key: Short
    reply_to_id: Short | None = None


@router.post("/drafts/{mid}/send", status_code=202)
def queue_draft(mid: str, body: QueueDraft, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        draft = store.draft_for_send(pid, mid)
        delivery = mail_outbound.submit(store, pid, from_address=draft["from_addr"], to=draft["to"],
            cc=draft["cc"], bcc=draft["bcc"], subject=draft["subject"], body=draft["text"],
            attachments=draft["attachments"], idempotency_key=body.idempotency_key,
            reply_to_id=body.reply_to_id)
        return {"delivery": delivery}


@router.get("/outbox")
def outbox(limit: Annotated[int, Query(ge=1, le=100)] = 50,
           offset: Annotated[int, Query(ge=0, le=2**31-1)] = 0, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"deliveries": mail_outbound.list_status(store, pid, limit=limit, offset=offset)}


@router.post("/outbox/{delivery_id}/cancel")
def cancel_delivery(delivery_id: str, body: Fields, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"delivery": mail_outbound.cancel(store, pid, delivery_id)}


@router.post("/aliases/disable")
def disable_alias(body: Mailbox, ctx=Depends(mail_context)):
    store, pid = ctx
    with mail_errors():
        return {"result": store.disable_alias(pid, body.address)}
