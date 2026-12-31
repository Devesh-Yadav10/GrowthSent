"""Project-private advanced mailbox search, with explicit date and attachment filters."""
from datetime import date, datetime, timezone
from typing import Annotated, Literal
from fastapi import APIRouter, Depends, Query, HTTPException
from .api import PREFIX, OwnerRoute
from .mail_api import Address, mail_context, mail_errors

router = APIRouter(prefix=f"{PREFIX}/projects/{{project_id}}/mail",
                   route_class=OwnerRoute,tags=["Project mail search"])
Folder = Literal["all","inbox","sent","drafts","archive","trash","spam"]
Term = Annotated[str | None, Query(max_length=160)]

def boundary(d):
    return datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc).isoformat(timespec="microseconds") if d else None

@router.get("/search")
def search(folder: Folder = "all", mailbox: Address | None = None, q: Term = None,
           sender:Term=None, subject:Term=None, after:date | None=None,before:date | None=None,
           has_attachments:bool | None=None,unread:bool | None=None,starred:bool | None=None,
           limit:Annotated[int,Query(ge=1,le=100)]=50, offset:Annotated[int,Query(ge=0,le=2**31-1)]=0,
           ctx=Depends(mail_context)):
    if after and before and after>=before:
        raise HTTPException(422,"Start date must be before end date")
    store,pid=ctx
    with mail_errors():
        return {"messages":store.list_messages(pid,mailbox=mailbox,folder=None if folder=="all" else folder,
             q=q or "",limit=limit,offset=offset,sender=sender,subject=subject,
             after=boundary(after),before=boundary(before),has_attachments=has_attachments,
             unread=unread,starred=starred)}
