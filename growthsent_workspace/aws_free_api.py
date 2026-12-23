"""Owner-only SES identity status. No cloud mutations through HTTP."""
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from .api import PREFIX, OwnerRoute
from .mail_api import mail_context
from .mail_dns import CheckBusy, check_budget
from .aws_free import verified_domain, AWSUnavailable, DomainNotReady, DomainNotConfigured

router=APIRouter(prefix=f"{PREFIX}/projects/{{project_id}}/mail",route_class=OwnerRoute,tags=["AWS free preparation"])

@router.post("/domains/{domain}/aws-readiness")
def aws_domain_status(domain:str,request:Request,response:Response,ctx=Depends(mail_context)):
    response.headers["Cache-Control"]="no-store"
    store,pid=ctx
    provider=request.app.state.aws_free
    if provider is None:
        raise HTTPException(503,"AWS setup checks are not configured.")
    try:
        row=verified_domain(store,pid,domain)
        with check_budget("aws:"+pid):
            result=provider.domain_status(row["domain"])
        # Recheck lease after the network operation; not a sending authorization.
        verified_domain(store,pid,row["domain"])
        return {"aws":result}
    except KeyError:raise HTTPException(404,"Domain not found") from None
    except DomainNotConfigured:raise HTTPException(409,"AWS setup is not configured for this domain yet.") from None
    except (ValueError,DomainNotReady):raise HTTPException(422,"Verify a public domain first.") from None
    except CheckBusy:raise HTTPException(429,"AWS check limit reached",headers={"Retry-After":"60"}) from None
    except AWSUnavailable:raise HTTPException(503,"AWS setup check temporarily unavailable.") from None
    except Exception:
        # Optional SDK not loaded in default local mode; never echo provider
        # response/credentials/request IDs. Unexpected errors still fail closed.
        raise HTTPException(503,"AWS setup check temporarily unavailable.") from None
