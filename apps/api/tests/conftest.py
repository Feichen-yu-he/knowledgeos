import os
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.engine import make_url
from sqlalchemy.pool import NullPool

from core.config import Settings, get_settings

PRODUCTION_INGESTION_STREAM_NAME = "knowledgeos:ingestion:v1"
TEST_RUN_ID = uuid4().hex
TEST_INGESTION_STREAM_NAME = f"knowledgeos:test:{TEST_RUN_ID}"
TEST_INFRASTRUCTURE_ENVIRONMENT_VARIABLES = (
    "TEST_DATABASE_URL",
    "TEST_REDIS_URL",
    "TEST_OBJECT_STORAGE_BUCKET",
    "TEST_QDRANT_COLLECTION_NAME",
)


def pytest_addoption(parser) -> None:
    """Add the isolated-integration gate that rejects incomplete test runs."""
    parser.addoption(
        "--fail-on-skipped",
        action="store_true",
        default=False,
        help="return a failing exit code when any API test is skipped",
    )


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session) -> None:
    """Fail configured integration runs that did not execute every collected test."""
    if not session.config.getoption("fail_on_skipped"):
        return
    terminal_reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    skipped_reports = terminal_reporter.stats.get("skipped", ())
    if skipped_reports:
        terminal_reporter.write_sep(
            "=",
            f"integration test run rejected {len(skipped_reports)} skipped test(s)",
        )
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def _configure_isolated_test_environment() -> tuple[str, ...]:
    """Route pytest away from development infrastructure before application imports."""
    missing = tuple(
        name for name in TEST_INFRASTRUCTURE_ENVIRONMENT_VARIABLES if not os.environ.get(name)
    )
    os.environ["APP_ENV"] = "test"
    os.environ["INGESTION_STREAM_NAME"] = TEST_INGESTION_STREAM_NAME
    if missing:
        # Entirely unconfigured developer runs may skip; partially configured runs fail in the
        # integration fixture rather than silently writing to development resources.
        os.environ["DATABASE_URL"] = "postgresql+asyncpg://invalid:invalid@127.0.0.1:1/test"
        os.environ["REDIS_URL"] = "redis://127.0.0.1:1/15"
        os.environ["OBJECT_STORAGE_BUCKET"] = f"knowledgeos-test-{TEST_RUN_ID}"
        os.environ["QDRANT_COLLECTION_NAME"] = f"knowledgeos-test-{TEST_RUN_ID}"
        return missing

    development_settings = Settings()
    development_resources = {
        "TEST_DATABASE_URL": development_settings.database_url,
        "TEST_REDIS_URL": development_settings.redis_url,
        "TEST_OBJECT_STORAGE_BUCKET": development_settings.object_storage_bucket,
        "TEST_QDRANT_COLLECTION_NAME": os.environ.get(
            "QDRANT_COLLECTION_NAME", "knowledgeos-bge-m3-v1"
        ),
    }
    reused_resources = [
        name
        for name, development_value in development_resources.items()
        if os.environ[name] == development_value
    ]
    if reused_resources:
        names = ", ".join(reused_resources)
        raise pytest.UsageError(f"test resources must differ from development resources: {names}")

    os.environ["DATABASE_URL"] = os.environ["TEST_DATABASE_URL"]
    os.environ["REDIS_URL"] = os.environ["TEST_REDIS_URL"]
    os.environ["OBJECT_STORAGE_BUCKET"] = os.environ["TEST_OBJECT_STORAGE_BUCKET"]
    os.environ["QDRANT_COLLECTION_NAME"] = os.environ["TEST_QDRANT_COLLECTION_NAME"]
    return ()


MISSING_TEST_INFRASTRUCTURE = _configure_isolated_test_environment()


@pytest.fixture(scope="session")
def isolated_infrastructure() -> None:
    """Require explicit, non-development backing resources for integration tests."""
    if MISSING_TEST_INFRASTRUCTURE:
        missing = ", ".join(MISSING_TEST_INFRASTRUCTURE)
        if len(MISSING_TEST_INFRASTRUCTURE) == len(TEST_INFRASTRUCTURE_ENVIRONMENT_VARIABLES):
            pytest.skip(f"isolated test infrastructure is not configured: {missing}")
        pytest.fail(f"isolated test infrastructure is incomplete: {missing}", pytrace=False)
    settings = get_settings()
    assert settings.ingestion_stream_name == TEST_INGESTION_STREAM_NAME
    assert settings.ingestion_stream_name != PRODUCTION_INGESTION_STREAM_NAME


@pytest.fixture(scope="session")
def isolated_database_url(isolated_infrastructure: None) -> str:
    """Expose the isolated PostgreSQL URL only after a real connectivity probe passes."""
    database_engine = sa.create_engine(
        make_url(os.environ["TEST_DATABASE_URL"]).set(drivername="postgresql+psycopg"),
        poolclass=NullPool,
        connect_args={"connect_timeout": 2},
    )
    try:
        with database_engine.connect() as connection:
            connection.exec_driver_sql("SELECT 1")
    except (sa.exc.SQLAlchemyError, ValueError):
        pytest.fail("PostgreSQL is unavailable", pytrace=False)
    finally:
        database_engine.dispose()
    return os.environ["TEST_DATABASE_URL"]


@pytest.fixture(scope="session")
def isolated_object_storage_settings(isolated_infrastructure: None) -> Settings:
    """Expose MinIO settings whose bucket has passed the shared development-reuse guard."""
    settings = get_settings()
    assert settings.object_storage_bucket == os.environ["TEST_OBJECT_STORAGE_BUCKET"]
    return settings


@pytest.fixture(autouse=True)
def authentication_test_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Supply an ephemeral signing secret for isolated tests only."""
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-only-signing-secret-not-for-production")
    monkeypatch.setenv("AUTH_ACCESS_TOKEN_TTL_MINUTES", "30")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
