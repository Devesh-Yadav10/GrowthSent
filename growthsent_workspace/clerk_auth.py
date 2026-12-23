"""Offline validation of Clerk v2 founder sessions. No credentials or network discovery."""
import json
import os
import re
from dataclasses import dataclass
from types import MappingProxyType
from urllib.parse import urlsplit

from fastapi import HTTPException

SUB = re.compile(r"user_[a-zA-Z0-9]{1,128}")
SID = re.compile(r"sess_[a-zA-Z0-9]{1,128}")
OWNER = re.compile(r"[0-9a-f]{32}")


def _origin(value, *, issuer=False):
    if not isinstance(value, str) or not value or any(c.isspace() for c in value):
        raise ValueError("Expected an exact origin.")
    parsed = urlsplit(value)
    hostname = parsed.hostname
    if (not hostname or not re.fullmatch(r"[a-z0-9.-]+", hostname) or
            parsed.username is not None or parsed.password is not None or
            value != f"{parsed.scheme}://{hostname}" + (f":{parsed.port}" if parsed.port else "") or
            (parsed.scheme != "https" and not
             (not issuer and parsed.scheme == "http" and hostname in {"127.0.0.1", "localhost"}))):
        raise ValueError("Use an exact HTTPS origin; only local dashboard origins may use HTTP.")
    return value


def _unique_pairs(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError("Duplicate Clerk binding.")
        result[k] = v
    return result


@dataclass(frozen=True)
class ClerkFounderAuth:
    issuer: str
    parties: frozenset
    public_key: object
    owners: object
    audience: str | None

    @classmethod
    def from_env(cls, env):
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
        from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
        import jwt  # fail at startup when the optional runtime is not installed
        issuer = _origin(env.get("GROWTHSENT_CLERK_ISSUER"), issuer=True)
        parties = frozenset(_origin(s.strip()) for s in env.get("GROWTHSENT_CLERK_AUTHORIZED_PARTIES", "").split(","))
        owners = json.loads(env.get("GROWTHSENT_CLERK_OWNER_MAP", ""), object_pairs_hook=_unique_pairs)
        if (not isinstance(owners, dict) or not owners or any(
                not SUB.fullmatch(k) or not isinstance(v, str) or not OWNER.fullmatch(v)
                for k, v in owners.items()) or len(set(owners.values())) != len(owners)):
            raise ValueError("Expected one distinct local owner ID per Clerk subject.")
        key = load_pem_public_key(env.get("GROWTHSENT_CLERK_PUBLIC_KEY", "").encode("ascii"))
        if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
            raise ValueError("Expected a Clerk RSA public key of at least 2048 bits.")
        audience = env.get("GROWTHSENT_CLERK_AUDIENCE") or None
        return cls(issuer, parties, key, MappingProxyType(owners), audience)

    def user(self, request):
        import jwt
        bad = HTTPException(401, "A valid founder session is required.",
                            headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"})
        values = request.headers.getlist("authorization")
        token = None
        if len(values) == 1:
            kind, _, candidate = values[0].partition(" ")
            if kind.lower() == "bearer" and 0 < len(candidate) <= 8192 and not any(c.isspace() for c in candidate):
                token = candidate
        elif not values:
            # Native downloads, mail and the same-origin dashboard may use the
            # short-lived Clerk client cookie. Never accept ambiguous cookies.
            candidates = [item.strip().partition("=")[2] for row in request.headers.getlist("cookie")
                          for item in row.split(";") if item.strip().partition("=")[0] == "__session"]
            if len(candidates) == 1 and 0 < len(candidates[0]) <= 8192:
                if request.method not in {"GET", "HEAD", "OPTIONS"} and (
                        request.headers.getlist("origin") != [request.app.state.base_origin]):
                    raise HTTPException(403, "A same-origin founder request is required.")
                token = candidates[0]
        if not token:
            raise bad
        try:
            claims = jwt.decode(token, self.public_key, algorithms=["RS256"], issuer=self.issuer,
                                audience=self.audience, leeway=5, options={
                                    "require": ["iss", "iat", "exp", "nbf", "sid", "sub", "azp", "v"]
                                               + (["aud"] if self.audience else [])})
            start, end, not_before = claims["iat"], claims["exp"], claims["nbf"]
            if (any(type(x) is not int for x in (start, end, not_before)) or
                    end <= start or not_before >= end or end-start > 300 or
                    type(claims["v"]) is not int or claims["v"] != 2 or
                    not isinstance(claims["azp"], str) or claims["azp"] not in self.parties or
                    not isinstance(claims["sid"], str) or not SID.fullmatch(claims["sid"]) or
                    not isinstance(claims["sub"], str) or not SUB.fullmatch(claims["sub"]) or
                    claims.get("sts", "active") != "active" or "act" in claims):
                raise bad
        except (jwt.InvalidTokenError, TypeError, ValueError, OverflowError):
            raise bad from None
        owner_id = self.owners.get(claims["sub"])
        owner = request.app.state.catalog.user_by_id(owner_id) if owner_id else None
        if not owner:
            raise HTTPException(403, "This identity is not enrolled in this workspace.")
        return owner


def configure_founder_auth(app, env=None):
    env = os.environ if env is None else env
    mode = env.get("GROWTHSENT_AUTH_MODE", "local")
    if mode == "local":
        if any(k.startswith("GROWTHSENT_CLERK_") for k in env):
            raise ValueError("Clerk settings require GROWTHSENT_AUTH_MODE=clerk.")
        if urlsplit(app.state.base_origin).hostname not in {"127.0.0.1", "localhost"}:
            raise ValueError("Local founder passwords are restricted to a loopback workspace.")
        app.state.clerk_auth = None
    elif mode == "clerk":
        try:
            app.state.clerk_auth = ClerkFounderAuth.from_env(env)
        except (ValueError, TypeError, ImportError, KeyError):
            raise ValueError("Invalid Clerk configuration. See CLERK_AUTH.md.") from None
    else:
        raise ValueError("Unknown GROWTHSENT_AUTH_MODE. Choose local or clerk.")
