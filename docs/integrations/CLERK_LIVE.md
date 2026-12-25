# Clerk publishable-key integration

Existing pinned-PEM/explicit owner-map configuration remains supported. An
alternative native MongoDB integration loads ClerkJS from the validated
first-party Frontend API and verifies short-lived RS256 session JWTs against
that issuer's public JWKS, with a five-minute JWKS cache and key rotation.
No Clerk Backend API secret is required.

Runtime settings (place outside source control):

```
GROWTHSENT_AUTH_MODE=clerk
GROWTHSENT_CLERK_PUBLISHABLE_KEY=pk_live_REPLACE_WITH_PUBLIC_KEY
GROWTHSENT_CLERK_ISSUER=https://clerk.example.com
GROWTHSENT_CLERK_AUTHORIZED_PARTIES=https://www.example.com
GROWTHSENT_CLERK_SELF_ENROLL=on
```

Self-enrollment is opt-in, native MongoDB only, and relies on a verified
issuer/subject, never on an email claim. A new subject receives an independent
workspace; it cannot take an existing founder's projects. The internal email
placeholder is an identity identifier, not a routable mailbox. The dashboard
uses the Clerk client's email for display only. Set self-enrollment off and
supply an explicit owner map for an invited pilot. Existing founder projects
are mapped only deliberately. Production Clerk must allow the actual HTTPS
frontend origin and have its authentication methods configured in its own
dashboard.

The application factory accepts explicit public HTTPS mode with native MongoDB
and Clerk auth; it remains loopback-only by default. The hosting integration
must forward the exact configured Host and enforce TLS, safe cache behavior,
body limits, rate limits, secret handling and a verified network path to Atlas.
No public mail transport is enabled. Do not deploy this development app to live
traffic without testing real sign-up, session refresh, logout, account
revocation, project isolation, widget access and abuse limits on a preview.

The test suite verifies key/domain binding, synthetic signed sessions, tenant
isolation and idempotent Mongo enrollment. It does not use real customer data.
