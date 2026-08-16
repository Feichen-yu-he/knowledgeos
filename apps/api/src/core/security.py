"""Password hashing and signed access-token primitives for local MVP authentication."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from jwt import ExpiredSignatureError, InvalidTokenError

from core.config import Settings

_password_hasher = PasswordHasher()


class TokenValidationError(ValueError):
    """Raised when an access token cannot be safely trusted."""


class AuthenticationConfigurationError(RuntimeError):
    """Raised when the service has no configured signing secret."""


@dataclass(frozen=True, slots=True)
class AccessTokenClaims:
    user_id: UUID
    tenant_id: UUID
    issued_at: datetime
    expires_at: datetime
    token_id: UUID


def hash_password(password: str) -> str:
    """Return an Argon2id hash for a non-empty local-development password."""
    if not password:
        raise ValueError("Password must not be empty")
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    """Safely verify a password, returning false for malformed or absent hashes."""
    if not password or not password_hash:
        return False
    try:
        return _password_hasher.verify(password_hash, password)
    except (InvalidHashError, VerificationError, VerifyMismatchError):
        return False


def create_access_token(*, user_id: UUID, tenant_id: UUID, settings: Settings) -> str:
    """Create a short-lived signed token with no embedded role or resource permissions."""
    secret = _get_signing_secret(settings)
    issued_at = datetime.now(UTC)
    expires_at = issued_at + timedelta(minutes=settings.auth_access_token_ttl_minutes)
    token_id = uuid4()
    return jwt.encode(
        {
            "sub": str(user_id),
            "user_id": str(user_id),
            "tenant_id": str(tenant_id),
            "iat": issued_at,
            "exp": expires_at,
            "jti": str(token_id),
        },
        secret,
        algorithm=settings.auth_jwt_algorithm,
    )


def decode_access_token(token: str, *, settings: Settings) -> AccessTokenClaims:
    """Verify a token signature and normalize required identity claims."""
    try:
        payload = jwt.decode(
            token,
            _get_signing_secret(settings),
            algorithms=[settings.auth_jwt_algorithm],
            options={"require": ["sub", "tenant_id", "iat", "exp", "jti"]},
        )
        user_id = UUID(str(payload["sub"]))
        tenant_id = UUID(str(payload["tenant_id"]))
        token_id = UUID(str(payload["jti"]))
        issued_at = datetime.fromtimestamp(int(payload["iat"]), tz=UTC)
        expires_at = datetime.fromtimestamp(int(payload["exp"]), tz=UTC)
    except (ExpiredSignatureError, InvalidTokenError, KeyError, TypeError, ValueError) as error:
        raise TokenValidationError("Invalid or expired access token") from error
    return AccessTokenClaims(
        user_id=user_id,
        tenant_id=tenant_id,
        issued_at=issued_at,
        expires_at=expires_at,
        token_id=token_id,
    )


def _get_signing_secret(settings: Settings) -> str:
    secret = settings.auth_jwt_secret.get_secret_value() if settings.auth_jwt_secret else ""
    if not secret:
        raise AuthenticationConfigurationError("AUTH_JWT_SECRET must be configured")
    return secret
