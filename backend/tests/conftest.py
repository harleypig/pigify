"""Suite-wide pytest fixtures."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from app.api import rate_limit


@pytest.fixture(autouse=True)
def _reset_rate_limits() -> Iterator[None]:
    """Start every test with empty rate-limit windows.

    The limiter's counts live in process memory, so without this a test
    that hits a limited route would spend budget a later test needs.
    """
    rate_limit.reset()
    yield
    rate_limit.reset()
