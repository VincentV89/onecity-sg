"""Authentication: Cognito JWT (deployed) or dev tokens (dev/test only; Settings.validate enforces)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import jwt
from fastapi import Request
from onecity_contracts.errors import ErrorCode, OneCityError
from onecity_core.settings import Settings

DEV_TOKEN = re.compile(r"^dev:(?P<user>[a-z0-9_-]{1,40})(?P<admin>:admin)?$")


@dataclass(frozen=True)
class Principal:
    user_id: str
    groups: tuple[str, ...]
    is_admin: bool


class Authenticator:
    def __init__(self, settings: Settings):
        self.settings = settings
        self._jwks: Any = None
        if settings.auth_mode == "cognito" and settings.cognito_user_pool_id:
            self.issuer = (
                f"https://cognito-idp.{settings.region}.amazonaws.com/{settings.cognito_user_pool_id}"
            )
            self._jwks = jwt.PyJWKClient(
                f"{self.issuer}/.well-known/jwks.json", cache_keys=True, lifespan=3600
            )

    def authenticate(self, request: Request) -> Principal:
        header = request.headers.get("authorization", "")
        if not header.lower().startswith("bearer "):
            raise OneCityError(ErrorCode.UNAUTHENTICATED, "missing bearer token", http_status=401)
        token = header.split(" ", 1)[1].strip()
        if self.settings.auth_mode == "dev":
            m = DEV_TOKEN.match(token)
            if not m:
                raise OneCityError(ErrorCode.UNAUTHENTICATED, "invalid dev token", http_status=401)
            admin = bool(m.group("admin"))
            return Principal(m.group("user"), ("admin",) if admin else (), admin)
        return self._cognito(token)

    def _cognito(self, token: str) -> Principal:
        if self._jwks is None:
            raise OneCityError(ErrorCode.UNAUTHENTICATED, "authentication not configured", http_status=401)
        try:
            key = self._jwks.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token,
                key.key,
                algorithms=["RS256"],
                issuer=self.issuer,
                options={"require": ["exp", "iss", "sub", "token_use"], "verify_aud": False},
            )
        except jwt.PyJWTError as e:
            raise OneCityError(
                ErrorCode.UNAUTHENTICATED, f"invalid token: {type(e).__name__}", http_status=401
            ) from e
        use = claims.get("token_use")
        client = claims.get("client_id") if use == "access" else claims.get("aud")
        if use not in {"access", "id"} or client != self.settings.cognito_client_id:
            raise OneCityError(ErrorCode.UNAUTHENTICATED, "token not issued for this client", http_status=401)
        groups = tuple(claims.get("cognito:groups", []) or [])
        return Principal(claims["sub"], groups, self.settings.admin_group in groups)
