"""GrowthSent on AWS Lambda. HTTP API v2, restricted by an edge shared secret."""
import hmac
import json
import os
from functools import lru_cache
from urllib.parse import urlsplit

from mangum import Mangum
from growthsent_workspace.mongo_storage import MongoStorage
from growthsent_workspace.main import create_app
from growthsent_workspace.storage import StorageUnavailable

@lru_cache(maxsize=1)
def storage():
    return MongoStorage(os.environ["GROWTHSENT_MONGODB_URI"],os.environ["GROWTHSENT_MONGODB_DB"])

@lru_cache(maxsize=2)
def adapter(host):
    return Mangum(create_app(mongo_storage=storage(),base_origin="https://"+host,public_https=True),lifespan="off")

def response(status, detail):
    return {"statusCode":status,"headers":{"content-type":"application/json","cache-control":"no-store"},
            "body":json.dumps({"detail":detail}),"isBase64Encoded":False}

def handler(event,context):
    # Direct administrative invocation only. Never interpret an API payload
    # as an administrative event, and never expose database errors or secrets.
    if "requestContext" not in event and event.get("command")=="init" and os.environ.get("GROWTHSENT_INIT_ENABLED")=="on":
        db=None
        try:
            db=MongoStorage(os.environ["GROWTHSENT_MONGODB_URI"],os.environ["GROWTHSENT_MONGODB_DB"],require_initialized=False)
            db.initialize(allowed_existing={"workerHealth"})
            return {"status":"initialized"}
        except Exception as e:
            return {"status":"init_failed","error_type":type(e).__name__}
        finally:
            if db:db.close()
    if event.get("version")!="2.0" or "http" not in event.get("requestContext",{}):
        return response(400,"Unsupported request")
    headers={str(k).lower():str(v) for k,v in event.get("headers",{}).items()}
    expected=os.environ.get("GROWTHSENT_EDGE_SECRET","")
    supplied=headers.pop("x-growthsent-edge-secret","")
    if not expected or not hmac.compare_digest(expected,supplied):
        return response(403,"Forbidden")
    host=headers.pop("x-growthsent-host","")
    allowed={urlsplit(o).hostname for o in os.environ["GROWTHSENT_CLERK_AUTHORIZED_PARTIES"].split(",")}
    if host not in allowed:
        return response(403,"Forbidden")
    path=event.get("rawPath","")
    if not (path=="/healthz" or path.startswith("/api/workspace/") or path.startswith("/p/")):
        return response(404,"Not found")
    if path.endswith("/send") and path.startswith("/api/workspace/") and event["requestContext"]["http"]["method"]=="POST":
        return response(503,"Internet email delivery is not enabled yet.")
    headers["host"]=host
    headers["x-forwarded-proto"]="https"
    event={**event,"headers":headers}
    # Mangum relies on the host header; the proxy-secret gate prevents forgery.
    try:
        return adapter(host)(event,context)
    except StorageUnavailable:
        return response(503,"Workspace storage unavailable")
    except Exception:
        return response(503,"Workspace temporarily unavailable")
