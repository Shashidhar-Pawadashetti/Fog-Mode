"""Resolve API Gateway identities. Run this file with JSON on stdin for offline checks."""
from dataclasses import dataclass, field
import json
import os
import re
import sys


class MissingIdentity(Exception):
    pass


@dataclass(frozen=True)
class Identity:
    owner: str = field(repr=False)
    source: str
    ambiguous: bool


def mapping(value):
    if not isinstance(value, dict):
        raise MissingIdentity()
    return value


def identifier(value, limit=256):
    if (not isinstance(value, str) or not 1 <= len(value) <= limit
            or not value.isprintable() or any(c.isspace() for c in value)):
        raise MissingIdentity()
    return value


def subject_pair(claims):
    claims = mapping(claims)
    issuer = identifier(claims["iss"], 2048) if "iss" in claims else None
    return issuer, identifier(claims.get("sub"))


def resolve_identity(event):
    # Only the gateway can populate this part of a Lambda proxy event.
    context = mapping(mapping(event).get("requestContext"))
    role = os.getenv("TRUSTED_PROXY_ROLE_ARN")
    if role:
        caller = identifier(mapping(context.get("identity")).get("userArn"), 2048)
        # The signer maps each verified user to a persistent, opaque STS session
        # name. No forwarded header, even from the right role, can select a user.
        match = re.fullmatch(re.escape(role) + r"/fog-([a-f0-9]{32})", caller)
        if not match:
            raise PermissionError()
        return Identity("proxy:" + match[1], "trusted_proxy", False)

    auth = context.get("authorizer")
    auth = {} if auth is None else mapping(auth)
    if "claims" in auth or "jwt" in auth:
        # Never downgrade a malformed or contradictory subject to the signer.
        rest = subject_pair(auth["claims"]) if "claims" in auth else None
        jwt = subject_pair(mapping(auth["jwt"]).get("claims")) if "jwt" in auth else None
        if rest and jwt and rest != jwt:
            raise PermissionError()
        issuer, subject = rest or jwt
        shared = not issuer or subject.casefold() in {"demo", "shared", "anonymous", "guest", "unknown", "default"}
        # Preserve existing issuer-scoped owner keys.
        return Identity("sub:" + json.dumps([issuer, subject]), "authorizer_claims" if rest else "jwt_claims", shared)

    if "principalId" in auth:
        return Identity("principal:" + identifier(auth["principalId"]), "principal", True)
    identity = mapping(context.get("identity"))
    if "userArn" in identity:
        caller = identifier(identity["userArn"], 2048)
        if not re.fullmatch(r"arn:aws[a-z0-9-]*:(?:iam::[0-9]{12}:(?:user/.+|root)|"
                            r"sts::[0-9]{12}:(?:assumed-role/[^/]+/[^/]+|federated-user/[^/]+))", caller):
            raise MissingIdentity()
        return Identity("iam:" + caller, "iam_arn", True)
    return Identity("user:" + identifier(identity.get("user")), "gateway_user", True)


def request_owner(event):
    identity = resolve_identity(event)
    if identity.ambiguous and os.getenv("REQUIRE_UNIQUE_IDENTITY", "false").lower() != "false":
        raise PermissionError()
    return identity.owner


def diagnostic(sample):
    """A pair must represent different users. Never return input or owner keys."""
    events = sample if isinstance(sample, list) else [sample]
    if len(events) not in (1, 2):
        raise MissingIdentity()
    identities = [resolve_identity(event) for event in events]
    sources = {item.source for item in identities}
    ambiguous = (any(item.ambiguous for item in identities) or len(sources) != 1
                 or len({item.owner for item in identities}) != len(identities))
    return {"identityPresent": True, "source": identities[0].source if len(sources) == 1 else "mixed",
            "sharedOrAmbiguous": ambiguous}


if __name__ == "__main__":
    try:
        raw = sys.stdin.buffer.read(65537)
        if len(raw) > 65536:
            raise MissingIdentity()
        result = diagnostic(json.loads(raw))
    except (MissingIdentity, PermissionError, ValueError, RecursionError, OSError):
        result = {"identityPresent": False, "source": "none", "sharedOrAmbiguous": True}
    print(json.dumps(result))
    sys.exit(1 if result["sharedOrAmbiguous"] else 0)
