"""Safety checks for pytest's isolated infrastructure configuration."""

from __future__ import annotations

import pytest

from core.config import get_settings
from modules.identity.development_seed import ensure_development_or_test_environment


def test_pytest_stream_is_unique_and_never_the_development_stream() -> None:
    stream_name = get_settings().ingestion_stream_name

    assert stream_name.startswith("knowledgeos:test:")
    assert stream_name != "knowledgeos:ingestion:v1"


def test_development_identity_seeder_rejects_production() -> None:
    with pytest.raises(RuntimeError, match="restricted"):
        ensure_development_or_test_environment("production")
