# Clerk founder authentication (optional, offline-verifying pilot)

GrowthSent's **founder API** can use one Clerk instance instead of local passwords. It does not replace visitor tokens, MCP grants, project ownership checks or a mail provider. The original development server still binds to loopback. No account, external SDK, DNS record, mail delivery or paid service is created by this feature.

## Select a mode before startup

- **local** (default for the loopback development server): existing local passwords and GrowthSent session cookies only. No Clerk variables may be present. For an explicit profile set `GROWTHSENT_AUTH_MODE=local`.
- **clerk**: install `requirements-clerk.txt` alongside the normal requirements and supply all of the following. Startup fails if incomplete; local passwords and legacy cookies are disabled. `GET /api/workspace/auth-config` exposes just the selected mode.

| Variable | Purpose |
|---|---|
| GROWTHSENT_AUTH_MODE | `clerk` |
| GROWTHSENT_CLERK_ISSUER | Exact HTTPS Frontend API issuer from the intended Clerk instance, no path or trailing slash. |
| GROWTHSENT_CLERK_PUBLIC_KEY | Actual multiline RSA **public** PEM from that instance. No secret API key or signing private key. |
| GROWTHSENT_CLERK_AUTHORIZED_PARTIES | Comma-separated exact dashboard origins; no wildcards. Use HTTPS except for local loopback development. |
| GROWTHSENT_CLERK_OWNER_MAP | JSON mapping verified Clerk user IDs to already-provisioned local owner IDs (32 lowercase hex). Example: `{"user_ExampleFounder":"00000000000000000000000000000001"}`. Use real operator-verified IDs, not these example values. |
| GROWTHSENT_CLERK_AUDIENCE | Optional exact audience if your Clerk **session** token includes a matching `aud`; by default audience-bearing tokens are not accepted. |

Enrollment is deliberate: use the existing local founder setup to create an owner record, obtain its ID from the authenticated local founder’s /api/workspace/me response, then map it to the operator-verified user ID **from this configured issuer**. If switching an existing project owner, use its existing internal ID, not a second user. Never link accounts automatically by e-mail address, domain, name, role or organization claim. Duplicate bindings are refused. Both catalog backends only read the owner's stored ID and e-mail after validation. Unenrolled founders get HTTP 403. Removing an entry and restarting every process revokes that subject's API access. **Do not rebind an issuer's user map to another issuer.** Incremental organization membership/role sync and public self-enrollment are not implemented.

## Dashboard / API integration

Use a trusted Clerk frontend SDK to sign in and call its session `getToken()`. Supply the result as `Authorization: Bearer <session token>` on project API requests (no query parameters). Native same-origin links/downloads can use the SDK-managed `__session` cookie. For cookie-authenticated writes the backend also requires an exact workspace Origin. Invalid/multiple authorization headers do not fall back to another credential. Never store tokens in app localStorage, links or logs.

The existing dashboard uses Clerk if a deployment integrates and initializes official ClerkJS on that origin **before** loading `app.js`: the Clerk login action redirects to sign-in, API calls fetch the current token, and sign-out uses Clerk's client. Otherwise the login screen explains that the Clerk client isn't configured, rather than accepting passwords. No remote SDK or domain is loaded in this bundle; public HTTPS trusted hosts, a domain-specific CSP, official SDK setup and real sign-in/sign-out/MFA QA remain operator release gates. Cookie-only API consumers must end the provider session at Clerk; the local logout API refuses to report success in Clerk mode.

## Token policy and operations

Uses PyJWT/cryptography's RS256 verification against a pinned local public key (no per-request network fetch). Requires exact issuer, authorized party, user subject, session ID, v2, creation time, validity window and expiry. Allows only active/non-impersonated founder sessions. Missing origins and machine/API tokens are not trusted. Policy caps the session **token lifetime** at five minutes with five seconds of clock tolerance; clients must refresh short-lived tokens normally, not ask for long-lived template tokens. Set clocks correctly. Revocations at Clerk may take until the current token expires to take effect on the backend; no provider introspection/webhook is claimed. If Clerk rotates its key, replace the pinned public key through trusted configuration and restart all app instances; previous signatures then stop validating. A rotation/issuer change is an explicit maintenance procedure, not automatic JWKS discovery.

References: [Clerk session-token v2 claims](https://clerk.com/docs/guides/sessions/session-tokens), [Clerk manual session verification](https://clerk.com/docs/guides/sessions/manual-jwt-verification).

## Offline verification

Run `python -m pytest -q tests/test_clerk_auth.py` with test requirements plus `requirements-clerk.txt`. Tests use generated ephemeral RSA keys and synthetic owners: two-tenant project access; email-claim non-ownership; invalid signature/issuer/party/time/audience; local password/cookie deactivation; cookie origin rules; duplicate bindings; and signer misconfiguration. No live provider or production account is used.

Run `node tests/dashboard-clerk-auth.cjs` to check the static dashboard’s unconfigured, signed-out and signed-in Clerk states with an offline SDK fixture. The fixture does not prove an actual Clerk enrollment works.
