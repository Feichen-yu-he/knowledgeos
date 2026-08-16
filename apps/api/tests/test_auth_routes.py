from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from core.config import get_settings
from core.security import create_access_token, hash_password
from main import app
from modules.identity.models import User, UserStatus
from modules.tenant.models import Tenant, TenantStatus
from repositories.session import get_db_session


class ScalarValues:
    def __init__(self, values: list[Any]) -> None:
        self._values = values

    def all(self) -> list[Any]:
        return self._values


@dataclass
class FakeAuthSession:
    login_users: list[User] = field(default_factory=list)
    users_by_id: dict[UUID, User] = field(default_factory=dict)
    tenants_by_id: dict[UUID, Tenant] = field(default_factory=dict)
    role_codes: list[str] = field(default_factory=list)

    async def scalars(self, statement: Any) -> ScalarValues:
        selected_entity = statement.column_descriptions[0].get("entity")
        if selected_entity is User:
            return ScalarValues(self.login_users)
        return ScalarValues(self.role_codes)

    async def get(self, entity: type[Any], identity: UUID) -> Any:
        if entity is User:
            return self.users_by_id.get(identity)
        if entity is Tenant:
            return self.tenants_by_id.get(identity)
        raise AssertionError(f"Unexpected entity lookup: {entity}")


@pytest.fixture
def active_identity() -> tuple[Tenant, User]:
    tenant = Tenant(id=uuid4(), name="Test Tenant", slug="test-tenant", status=TenantStatus.ACTIVE)
    user = User(
        id=uuid4(),
        tenant_id=tenant.id,
        email="admin@example.test",
        display_name="Test Admin",
        password_hash=hash_password("correct-password"),
        status=UserStatus.ACTIVE,
    )
    return tenant, user


@pytest.fixture
def test_client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("AUTH_JWT_SECRET", "route-test-signing-secret-not-for-production")
    get_settings.cache_clear()
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()
    get_settings.cache_clear()


def _override_session(session: FakeAuthSession) -> None:
    async def override() -> Any:
        yield session

    app.dependency_overrides[get_db_session] = override


def _session_for_identity(tenant: Tenant, user: User) -> FakeAuthSession:
    return FakeAuthSession(
        login_users=[user],
        users_by_id={user.id: user},
        tenants_by_id={tenant.id: tenant},
        role_codes=["admin", "employee"],
    )


def test_login_me_and_logout_cookie_flow(
    test_client: TestClient, active_identity: tuple[Tenant, User]
) -> None:
    tenant, user = active_identity
    _override_session(_session_for_identity(tenant, user))

    login_response = test_client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": "correct-password"},
    )

    assert login_response.status_code == 200
    assert login_response.json() == {
        "user": {"id": str(user.id), "email": user.email, "display_name": user.display_name},
        "tenant": {"id": str(tenant.id), "name": tenant.name, "slug": tenant.slug},
        "roles": ["admin", "employee"],
    }
    set_cookie = login_response.headers["set-cookie"]
    assert "HttpOnly" in set_cookie
    assert "knowledgeos_access_token=" in set_cookie
    assert "eyJ" not in str(login_response.json())

    me_response = test_client.get("/api/v1/auth/me")
    assert me_response.status_code == 200
    assert me_response.json()["roles"] == ["admin", "employee"]

    logout_response = test_client.post("/api/v1/auth/logout")
    assert logout_response.status_code == 204
    assert "Max-Age=0" in logout_response.headers["set-cookie"]


def test_unauthenticated_request_is_rejected(test_client: TestClient) -> None:
    response = test_client.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}


def test_missing_signing_secret_fails_closed_as_service_unavailable(
    test_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = get_settings()
    test_client.cookies.set(settings.auth_cookie_name, "stale-token-from-previous-config")
    monkeypatch.delenv("AUTH_JWT_SECRET", raising=False)
    get_settings.cache_clear()

    response = test_client.get("/api/v1/auth/me")

    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication is unavailable"}


def test_login_failures_and_inactive_user_do_not_reveal_identity_state(
    test_client: TestClient, active_identity: tuple[Tenant, User]
) -> None:
    tenant, user = active_identity
    _override_session(_session_for_identity(tenant, user))

    invalid_password = test_client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": "wrong-password"},
    )

    inactive_user = User(
        id=user.id,
        tenant_id=tenant.id,
        email=user.email,
        display_name=user.display_name,
        password_hash=user.password_hash,
        status=UserStatus.DISABLED,
    )
    _override_session(_session_for_identity(tenant, inactive_user))
    inactive_login = test_client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": "correct-password"},
    )

    assert invalid_password.status_code == inactive_login.status_code == 401
    assert (
        invalid_password.json() == inactive_login.json() == {"detail": "Invalid email or password"}
    )


def test_inactive_user_and_tenant_mismatched_token_are_rejected(
    test_client: TestClient, active_identity: tuple[Tenant, User]
) -> None:
    tenant, user = active_identity
    settings = get_settings()

    inactive_user = User(
        id=user.id,
        tenant_id=tenant.id,
        email=user.email,
        display_name=user.display_name,
        password_hash=user.password_hash,
        status=UserStatus.DISABLED,
    )
    _override_session(_session_for_identity(tenant, inactive_user))
    inactive_token = create_access_token(user_id=user.id, tenant_id=tenant.id, settings=settings)
    test_client.cookies.set(settings.auth_cookie_name, inactive_token)
    inactive_response = test_client.get("/api/v1/auth/me")

    assert inactive_response.status_code == 401
    assert inactive_response.json() == {"detail": "Authentication required"}

    _override_session(_session_for_identity(tenant, user))
    mismatched_token = create_access_token(user_id=user.id, tenant_id=uuid4(), settings=settings)
    test_client.cookies.set(settings.auth_cookie_name, mismatched_token)
    mismatch_response = test_client.get("/api/v1/auth/me")

    assert mismatch_response.status_code == 401
    assert mismatch_response.json() == {"detail": "Authentication required"}


def test_invalid_token_is_rejected_by_authenticated_endpoint(test_client: TestClient) -> None:
    settings = get_settings()
    expired_settings = settings.model_copy(update={"auth_access_token_ttl_minutes": 1})
    token = create_access_token(user_id=uuid4(), tenant_id=uuid4(), settings=expired_settings)
    test_client.cookies.set(settings.auth_cookie_name, token)

    # A token with an unrelated signature is rejected before any database lookup.
    test_client.cookies.set(settings.auth_cookie_name, token + "tampered")
    response = test_client.get("/api/v1/auth/me")

    assert response.status_code == 401
    assert response.json() == {"detail": "Authentication required"}
