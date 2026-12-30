"""Who is asking, and for which organization.

ResolveOps signs a short token for each lookup. The organization is inside the signed part, so
nobody can change it on the way. A valid signature is still not enough: the database lists the
organizations that each client may read (see store.py).
"""

import time

import jwt
from mcp.server.auth.provider import AccessToken

AUDIENCE = "resolveops-commerce"
CLIENTS = ("resolveops-api",)
SCOPE = "commerce:read"
ALGORITHM = "HS256"
# A client cannot ask for a token that stays valid for long.
MAX_LIFETIME_SECONDS = 120
CLOCK_DIFFERENCE_SECONDS = 10


class SignedTokens:
    def __init__(self, secret: str) -> None:
        self._secret = secret

    async def verify_token(self, token: str) -> AccessToken | None:
        """None means that the request is refused with 401, without a reason."""
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],
                audience=AUDIENCE,
                issuer=CLIENTS,
                leeway=CLOCK_DIFFERENCE_SECONDS,
                options={"require": ["exp", "iat", "aud", "iss", "org_id", "scope"]},
            )
        except jwt.InvalidTokenError:
            return None
        org_id, scope = claims["org_id"], claims["scope"]
        if not isinstance(org_id, str) or not org_id or not isinstance(scope, str):
            return None
        if claims["exp"] - claims["iat"] > MAX_LIFETIME_SECONDS or claims["exp"] < time.time():
            return None
        return AccessToken(
            token=token,
            client_id=claims["iss"],
            scopes=scope.split(),
            expires_at=int(claims["exp"]),
            claims={"org_id": org_id},
        )
