# Hosted GrowthSent

The frontend is static HTML/CSS/JS deployed to Amplify Gen 3. The Python
workspace API runs on AWS Lambda behind an HTTP API Gateway stage. Cloudflare's
same-origin edge Worker routes /api/workspace/*, /p/* and /healthz to the API;
other requests go to the deployed Amplify alias. The edge owns TLS at the
custom domain. Clerk authenticates founders. Native MongoDB Atlas stores
project, support and mail data. No production SMTP receiver or SES dispatch
is enabled.

## Deploy artifact

1. Copy the application directories (growthsent_workspace, growthsent_mcp,
   relaydesk, dashboard) and deployment/lambda_entry.py to an empty ZIP root.
2. Install [deployment/requirements-lambda.txt](../../deployment/requirements-lambda.txt) for Python 3.12 Linux ARM64 using binary
   wheels, then place the dependencies in the same ZIP root. Do not include
   private env files, caches, database data, or credentials.
3. Create an encrypted Lambda function, 1 GB RAM, 25-second timeout, with only
   scoped log permissions. Configure its encrypted environment with
   GROWTHSENT_AUTH_MODE, GROWTHSENT_CLERK_PUBLISHABLE_KEY,
   GROWTHSENT_CLERK_ISSUER, GROWTHSENT_CLERK_AUTHORIZED_PARTIES,
   GROWTHSENT_CLERK_SELF_ENROLL, GROWTHSENT_MONGODB_URI,
   GROWTHSENT_MONGODB_DB, GROWTHSENT_SEARCH_MODE and
   GROWTHSENT_EDGE_SECRET. Use an independent high-entropy edge secret.
   Never place secret values in the frontend or source repository.
4. For a brand-new schema only, set GROWTHSENT_INIT_ENABLED to on while the
   function has no public integration and invoke it directly through IAM with
   {"command":"init"}. The initializer refuses existing application
   collections, preserves the unrelated workerHealth collection, and does not
   delete data. Turn init off immediately. Verify health before permitting
   public traffic.
5. Use API Gateway HTTP API payload format 2.0 with a throttled default stage.
   Lambda permission must be scoped to the specific API. The proxy secret
   rejects direct requests, and canonical Host is derived only after that gate.
   The Lambda adapter explicitly rejects outbound send routes until a real
   mail transport is provisioned.
6. Zip the contents of dashboard/ and upload as a prebuilt artifact to an
   Amplify Gen 3 frontend-only app. Keep separate preview and production
   environments with restricted execution roles. Verify the preview before
   the final rollout.
7. Deploy edge-worker.js with the EDGE_SECRET secret binding and the
   API_ORIGIN, PREVIEW_FRONTEND and PRODUCTION_FRONTEND text bindings.
   Configure proxied Cloudflare routes only for approved dashboard domains, not
   the root domain or mail/DKIM records. Never send founder cookies to the
   static frontend origin and do not cache API responses.
8. Validate the real landing page, unauthenticated API rejection, health,
   Clerk sign-in, tenant isolation, widget and sign-out. A real account
   registration/login is a separate acceptance test, not proved merely by
   reaching Clerk's login screen.

## Costs and rollback

Amplify Gen 3 Basic is free within included allowances. Lambda and API
Gateway are usage-based; stage throttling and a budget alert are not a
guaranteed hard spending limit. The M10 cluster is already provisioned.
Deployment artifacts belong in a private S3 bucket with short retention.
Never enable SES dispatch, production SMTP or paid upgrades just by deploying
the frontend. Keep existing email DNS unchanged.

Roll back by repointing the production Worker frontend binding to the last
verified Amplify alias or deployment URL, or restoring the previous website
DNS and removing only the GrowthSent route if abandoning the replacement.
Schema and DNS changes are independent from frontend rollback.
