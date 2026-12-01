from __future__ import annotations

import hmac
from collections.abc import Mapping
from typing import Any

from app.security import InvalidCredential


class DevelopmentAuthenticationProvider:
    """Local-only bearer token provider configured through secret references."""

    async def authenticate(
        self, credential: str, *, options: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        if options.get("environment") != "development":
            raise RuntimeError("Development authentication is only available in development.")
        expected = options.get("token")
        identity = options.get("user")
        if not isinstance(expected, str) or not expected:
            raise RuntimeError("A development token secret must be configured.")
        if not hmac.compare_digest(credential, expected):
            raise InvalidCredential("The supplied development credential is invalid.")
        if not isinstance(identity, Mapping):
            raise RuntimeError("A development user identity must be configured.")
        return dict(identity)
