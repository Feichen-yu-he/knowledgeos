from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
import pytest

from core.config import Settings
from core.security import (
    TokenValidationError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)


def test_argon2_password_hash_and_verification() -> None:
    password_hash = hash_password("correct-local-password")

    assert password_hash.startswith("$argon2")
    assert verify_password("correct-local-password", password_hash)
    assert not verify_password("incorrect-password", password_hash)
    assert not verify_password("correct-local-password", None)


def test_valid_access_token_contains_required_claims() -> None:
    settings = Settings(
        auth_jwt_secret="unit-test-signing-secret-with-at-least-thirty-two-bytes",
        auth_access_token_ttl_minutes=15,
    )
    user_id = uuid4()
    tenant_id = uuid4()

    token = create_access_token(user_id=user_id, tenant_id=tenant_id, settings=settings)
    claims = decode_access_token(token, settings=settings)

    assert claims.user_id == user_id
    assert claims.tenant_id == tenant_id
    assert claims.expires_at > claims.issued_at
    assert claims.token_id


@pytest.mark.parametrize("token", ["not-a-jwt", "invalid.signature.value"])
def test_invalid_access_tokens_are_rejected(token: str) -> None:
    settings = Settings(auth_jwt_secret="unit-test-signing-secret-with-at-least-thirty-two-bytes")

    with pytest.raises(TokenValidationError):
        decode_access_token(token, settings=settings)


def test_expired_access_token_is_rejected() -> None:
    settings = Settings(auth_jwt_secret="unit-test-signing-secret-with-at-least-thirty-two-bytes")
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "sub": str(uuid4()),
            "tenant_id": str(uuid4()),
            "iat": now - timedelta(minutes=2),
            "exp": now - timedelta(minutes=1),
            "jti": str(uuid4()),
        },
        "unit-test-signing-secret-with-at-least-thirty-two-bytes",
        algorithm=settings.auth_jwt_algorithm,
    )

    with pytest.raises(TokenValidationError):
        decode_access_token(token, settings=settings)
